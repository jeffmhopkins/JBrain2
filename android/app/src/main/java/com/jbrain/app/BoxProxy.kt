package com.jbrain.app

import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.Semaphore
import java.util.concurrent.atomic.AtomicLong

/** The proxy the WebView reaches the box through. It answers CONNECT to the box's private host and
 * nothing else, and pipes bytes to wherever [dial] finds the box: the WebView's TLS ends at the
 * box, so this only ever carries ciphertext.
 *
 * Any app on the phone can reach a loopback port, so it asks for a password made for this run. */
class BoxProxy(private val host: String, private val dial: () -> Socket) {
    private val server = ServerSocket(0, 50, InetAddress.getByName(ADDRESS))
    private val workers: ExecutorService = Executors.newCachedThreadPool { Thread(it).apply { isDaemon = true } }
    /** Connections that haven't given the password, oldest first. The page gives it at once, so when
     * there are too many the oldest is a stranger's, and that is the one hung up on. */
    private val unknown = ArrayDeque<Socket>()
    private val slots = Semaphore(MAX_CONNECTIONS)
    /** Each connection to the box, and when it last carried anything. */
    private val open = ConcurrentHashMap<Socket, AtomicLong>()
    val port: Int get() = server.localPort
    val user = "app"
    val password = secret()

    /** Also a secret: whoever asks for the password must know it, and only this proxy does. */
    val realm = secret()
    private val expected = "Basic " + Base64.getEncoder().encodeToString("$user:$password".toByteArray())

    fun start() {
        workers.execute {
            while (!server.isClosed) {
                val client = try {
                    server.accept()
                } catch (_: IOException) {
                    if (server.isClosed) break else continue
                }
                val oldest = synchronized(unknown) {
                    unknown.addLast(client)
                    if (unknown.size > MAX_UNKNOWN) unknown.removeFirst() else null
                }
                runCatching { oldest?.close() }
                workers.execute {
                    try {
                        client.use(::serve)
                    } catch (_: IOException) {
                        // One connection ended badly; the WebView opens another.
                    }
                }
            }
        }
    }

    fun stop() {
        server.close()
        workers.shutdownNow()
    }

    /** Ends every connection to the box, so that the page's next one is dialed anew. */
    fun hangUp() = open.keys.forEach { runCatching { it.close() } }

    /** Ends today's connections to the box each once it is quiet, for the page to dial anew over a
     * better road without losing what is under way. */
    fun moveOver(quietMs: Long = QUIET_MS) {
        val old = open.toMap()
        workers.execute {
            val until = System.nanoTime() + MOVE_MS * 1_000_000
            try {
                while (System.nanoTime() < until && old.keys.any(open::containsKey)) {
                    for ((box, last) in old) {
                        if (System.nanoTime() - last.get() > quietMs * 1_000_000) runCatching { box.close() }
                    }
                    Thread.sleep(quietMs / 4)
                }
            } catch (_: InterruptedException) {
                // The proxy is stopping.
            }
        }
    }

    private fun serve(client: Socket) {
        val out = client.getOutputStream()
        val head = try {
            readHead(client) ?: return
        } finally {
            synchronized(unknown) { unknown.remove(client) }
        }
        val line = head.first().split(" ")
        val auth = head.drop(1).firstOrNull { it.startsWith("Proxy-Authorization:", ignoreCase = true) }
            ?.substringAfter(':')?.trim().orEmpty()
        when {
            !MessageDigest.isEqual(auth.toByteArray(), expected.toByteArray()) ->
                return reply(out, "407 Proxy Authentication Required", "Proxy-Authenticate: Basic realm=\"$realm\"\r\n")
            line.size != 3 || line[0] != "CONNECT" -> return reply(out, "405 Method Not Allowed")
            !line[1].equals("$host:443", ignoreCase = true) -> return reply(out, "403 Forbidden")
            !slots.tryAcquire() -> return reply(out, "503 Service Unavailable")
        }
        try {
            carry(client, out)
        } finally {
            slots.release()
        }
    }

    private fun carry(client: Socket, out: OutputStream) {
        val box = try {
            dial()
        } catch (_: IOException) {
            return reply(out, "502 Bad Gateway")
        }
        val last = AtomicLong(System.nanoTime())
        open[box] = last
        try {
            relay(client, out, box, last)
        } finally {
            open -= box
        }
    }

    private fun relay(client: Socket, out: OutputStream, box: Socket, last: AtomicLong) {
        box.use {
            // Streams idle for as long as they like; the page's own keepalives notice a dead one.
            client.soTimeout = 0
            out.write("HTTP/1.1 200 Connection Established\r\n\r\n".toByteArray())
            val up = workers.submit {
                pipe(client.getInputStream(), box.getOutputStream(), last)
                runCatching { box.shutdownOutput() }
            }
            pipe(box.getInputStream(), out, last)
            runCatching { client.shutdownOutput() }
            // The box has hung up: closing both ends is what ends the other direction.
            runCatching { client.close() }
            runCatching { up.get() }
        }
    }

    private fun reply(out: OutputStream, status: String, extra: String = "") =
        out.write("HTTP/1.1 $status\r\n${extra}Content-Length: 0\r\nConnection: close\r\n\r\n".toByteArray())

    /** The request's lines up to the blank one. Byte by byte, so nothing after it is swallowed. */
    private fun readHead(client: Socket): List<String>? {
        val input = client.getInputStream()
        val deadline = System.nanoTime() + HEAD_TIMEOUT_MS * 1_000_000L
        val head = StringBuilder()
        while (!head.endsWith("\r\n\r\n")) {
            // For the whole of it, or a byte now and then would hold the place for hours.
            val left = (deadline - System.nanoTime()) / 1_000_000L
            if (left <= 0) return null
            client.soTimeout = left.toInt() + 1
            val b = input.read()
            if (b < 0 || head.length >= MAX_HEAD) return null
            head.append(b.toChar())
        }
        return head.trimEnd().split("\r\n")
    }

    private fun pipe(from: InputStream, to: OutputStream, last: AtomicLong) {
        try {
            val buffer = ByteArray(32 * 1024)
            while (true) {
                val n = from.read(buffer)
                if (n < 0) break
                to.write(buffer, 0, n)
                last.set(System.nanoTime())
            }
        } catch (_: IOException) {
            // Either side closing ends the pipe.
        }
    }

    companion object {
        /** Spelled out: Android's getLoopbackAddress() is `::1`, where the WebView isn't sent. */
        const val ADDRESS = "127.0.0.1"
        private const val MAX_HEAD = 8 * 1024
        private const val MAX_CONNECTIONS = 64
        private const val MAX_UNKNOWN = 128
        private const val HEAD_TIMEOUT_MS = 3_000
        private const val QUIET_MS = 4_000L
        private const val MOVE_MS = 5 * 60_000L

        private fun secret(): String =
            Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(24).also(SecureRandom()::nextBytes))
    }
}
