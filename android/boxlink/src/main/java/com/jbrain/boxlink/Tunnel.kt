package com.jbrain.boxlink

import java.io.BufferedInputStream
import java.io.Closeable
import java.io.IOException
import java.io.OutputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.net.URI
import java.security.PublicKey
import java.security.SecureRandom
import java.util.Base64
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.ThreadLocalRandom
import java.util.concurrent.atomic.AtomicLong
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory
import org.json.JSONException
import org.json.JSONObject

/** One connection through the tunnel. [socket] really is a socket, on this phone, because Android's TLS
 * wants one of the system's own to wrap; [ends] are what is behind it. */
class Pipe(val socket: Socket, private val ends: List<Closeable>) {
    private val last = AtomicLong(System.nanoTime())
    @Volatile var open = true
        private set

    fun moved() = last.set(System.nanoTime())

    fun quietMs(): Long = (System.nanoTime() - last.get()) / 1_000_000

    /** By closing alone: a goodbye written from here could wait on another thread's writing. */
    fun close() {
        open = false
        ends.forEach { runCatching { it.close() } }
    }
}

/** The way to the box from away: a WebSocket through its public address (Cloudflare) to the box's
 * gateway (`backend/src/jbrain/api/owner_tunnel.py`), which pipes it to the owner site. This
 * connection's own TLS ends at Cloudflare, so nothing here is trusted with anything: what goes
 * through is the caller's TLS, which ends at the box. */
class Tunnel(
    private val origin: String,
    private val phone: Phone,
    private val agent: String,
    private val connect: (host: String, port: Int) -> Socket = { host, port -> secure(host, port) },
) {
    /** This phone's key, to show the gateway that it is one the owner let in. */
    class Phone(val public: PublicKey, val sign: (ByteArray) -> ByteArray)

    /** The box, or something in front of it, won't have this phone. */
    class Refused : IOException("turned away")

    /** A pipe whose other end is the box's owner site. */
    fun dial(): Pipe {
        val uri = URI(origin)
        var line: Socket? = null
        try {
            line = connect(uri.host, if (uri.port == -1) 443 else uri.port)
            line.soTimeout = GREET_MS
            val input = BufferedInputStream(line.getInputStream(), 64 * 1024)
            val ws = greet(line, input, uri.rawAuthority)
            line.soTimeout = QUIET_MS
            val (caller, ours) = pair()
            return Pipe(caller, listOf(ours, line)).also { carry(ws, ours, it) }
        } catch (e: Exception) {
            runCatching { line?.close() }
            throw e as? IOException ?: IOException(e)
        }
    }

    /** Asks for a nonce and signs it into the upgrade: the box opens nothing for a stranger. */
    private fun greet(line: Socket, input: BufferedInputStream, host: String): WebSocket {
        val about = "Host: $host\r\nUser-Agent: $agent\r\n"
        val output = line.getOutputStream()
        output.write("GET $PATH/nonce HTTP/1.1\r\n${about}Accept: application/json\r\n\r\n".toByteArray())
        output.flush()
        val answer = Http.read(input, MAX_ANSWER)
        if (answer.status == 403) throw Refused()
        if (answer.status != 200) throw IOException("no tunnel there: ${answer.status}")
        val nonce = try {
            JSONObject(answer.body).getString("nonce")
        } catch (e: JSONException) {
            throw IOException(e)
        }
        val signed = "x-jbrain-tunnel-nonce: $nonce\r\n" +
            "x-jbrain-tunnel-key: ${encode(phone.public.encoded)}\r\n" +
            "x-jbrain-tunnel-sig: ${encode(phone.sign(LABEL + Base64.getUrlDecoder().decode(nonce)))}\r\n"
        return WebSocket.open(input, output, PATH, about + signed)
    }

    private fun carry(ws: WebSocket, ours: Socket, pipe: Pipe) {
        workers.execute {
            try {
                val buffer = ByteArray(CHUNK)
                val from = ours.getInputStream()
                while (true) {
                    val n = from.read(buffer)
                    if (n < 0) break
                    ws.send(WebSocket.BINARY, buffer, n)
                    pipe.moved()
                }
                ws.send(WebSocket.CLOSE, ByteArray(0))
            } catch (_: IOException) {
                // Either end hanging up is how it ends.
            } finally {
                pipe.close()
            }
        }
        workers.execute {
            try {
                val to = ours.getOutputStream()
                while (true) {
                    to.write(ws.read() ?: break)
                    pipe.moved()
                }
            } catch (_: IOException) {
            } finally {
                pipe.close()
            }
        }
    }

    companion object {
        private const val PATH = "/api/owner-tunnel"
        private const val LOOPBACK = "127.0.0.1"
        private val LABEL = "jbrain-tunnel hello\u0000".toByteArray()
        private const val CONNECT_MS = 8_000
        private const val GREET_MS = 10_000

        /** Silence this long is answered with a ping, and as much again means the line is dead.
         * Under the 100 seconds after which Cloudflare drops a silent one. */
        private const val QUIET_MS = 45_000
        private const val CHUNK = 32 * 1024
        // Room for a page of Cloudflare's own saying no.
        private const val MAX_ANSWER = 256 * 1024
        private val workers: ExecutorService =
            Executors.newCachedThreadPool { Thread(it, "tunnel").apply { isDaemon = true } }

        private fun encode(data: ByteArray) = Base64.getUrlEncoder().withoutPadding().encodeToString(data)

        /** The box's public address if [text] is one: https, a host, nothing after it. */
        fun origin(text: String): String? {
            val uri = runCatching { URI(text) }.getOrNull() ?: return null
            val plain = uri.scheme == "https" && uri.host != null && uri.rawUserInfo == null &&
                uri.rawPath.isNullOrEmpty() && uri.rawQuery == null && uri.rawFragment == null &&
                (uri.port == -1 || uri.port in 1..65535)
            return text.takeIf { plain }
        }

        /** The same from what a person types or pastes: a bare name, or a whole link to the web app. */
        fun typed(text: String): String? {
            val link = text.trim().let { if ("://" in it) it else "https://$it" }
            val uri = runCatching { URI(link) }.getOrNull() ?: return null
            val host = uri.host?.lowercase()?.takeIf { '.' in it } ?: return null
            return origin("https://$host" + if (uri.port == -1) "" else ":${uri.port}")
                .takeIf { uri.scheme.equals("https", true) && uri.rawUserInfo == null }
        }

        /** The line to Cloudflare, over [lan]: a watch binds it to the network it chose. */
        fun secure(host: String, port: Int, lan: Lan = Lan.DEFAULT): Socket {
            val raw = lan.socket()
            try {
                val at = lan.resolve(host).firstOrNull() ?: throw IOException("no address for $host")
                raw.connect(InetSocketAddress(at, port), CONNECT_MS)
                raw.tcpNoDelay = true
                raw.soTimeout = GREET_MS
                val factory = SSLSocketFactory.getDefault() as SSLSocketFactory
                return (factory.createSocket(raw, host, port, true) as SSLSocket).apply {
                    sslParameters = sslParameters.apply { endpointIdentificationAlgorithm = "HTTPS" }
                    startHandshake()
                }
            } catch (e: IOException) {
                raw.close()
                throw e
            }
        }

        /** Two ends of one connection inside this phone. Any app can reach a loopback port, so the
         * far end is taken only from our own near one. */
        private fun pair(): Pair<Socket, Socket> =
            ServerSocket(0, 8, InetAddress.getByName(LOOPBACK)).use { server ->
                val near = Socket()
                try {
                    near.connect(server.localSocketAddress, GREET_MS)
                    server.soTimeout = GREET_MS
                    while (true) {
                        val far = server.accept()
                        if (far.remoteSocketAddress == near.localSocketAddress) {
                            near.tcpNoDelay = true
                            far.tcpNoDelay = true
                            return near to far
                        }
                        far.close()
                    }
                    @Suppress("UNREACHABLE_CODE")
                    error("unreachable")
                } catch (e: IOException) {
                    near.close()
                    throw e
                }
            }
    }
}

/** The client's half of RFC 6455, as much as the tunnel needs: whole messages out, a stream of
 * messages in. */
internal class WebSocket private constructor(private val input: BufferedInputStream, private val output: OutputStream) {
    /** The next message's bytes (or the next piece of one), or null once the box has closed. */
    fun read(): ByteArray? {
        while (true) {
            val head = first() ?: return null
            val second = byte()
            var size = (second and 0x7f).toLong()
            if (size == 126L) size = number(2) else if (size == 127L) size = number(8)
            if (second and 0x80 != 0 || size !in 0..MAX_FRAME) throw IOException("not a frame")
            val data = input.readNBytes(size.toInt())
            if (data.size < size) throw IOException("cut short")
            when (head and 0x0f) {
                CONTINUED, TEXT, BINARY -> return data
                CLOSE -> return null
                PING -> send(PONG, data)
            }
        }
    }

    /** The first byte of a frame, where the line may well be quiet: one ping, then it is dead. */
    private fun first(): Int? {
        val b = try {
            input.read()
        } catch (_: SocketTimeoutException) {
            send(PING, ByteArray(0))
            input.read()
        }
        return b.takeIf { it >= 0 }
    }

    private fun byte(): Int = input.read().also { if (it < 0) throw IOException("cut short") }

    private fun number(bytes: Int): Long = (0 until bytes).fold(0L) { n, _ -> (n shl 8) or byte().toLong() }

    @Synchronized
    fun send(kind: Int, data: ByteArray, size: Int = data.size) {
        val head = when {
            size < 126 -> byteArrayOf((0x80 or kind).toByte(), (0x80 or size).toByte())
            size < 0x10000 ->
                byteArrayOf((0x80 or kind).toByte(), (0x80 or 126).toByte(), (size shr 8).toByte(), size.toByte())
            else -> throw IOException("too large a piece")
        }
        // The mask keeps a browser's script from spelling out another protocol to a proxy. What goes
        // through here is TLS already, but the box refuses a client without one.
        val mask = ByteArray(4).also(ThreadLocalRandom.current()::nextBytes)
        val start = head.size + mask.size
        val frame = ByteArray(start + size)
        head.copyInto(frame)
        mask.copyInto(frame, head.size)
        for (i in 0 until size) frame[start + i] = (data[i].toInt() xor mask[i and 3].toInt()).toByte()
        output.write(frame)
        output.flush()
    }

    companion object {
        private const val CONTINUED = 0
        private const val TEXT = 1
        const val BINARY = 2
        const val CLOSE = 8
        private const val PING = 9
        private const val PONG = 10
        private const val MAX_FRAME = 1L shl 20

        /** Asks for the switch to WebSocket, with [headers] of the caller's own. */
        fun open(input: BufferedInputStream, output: OutputStream, path: String, headers: String): WebSocket {
            val key = Base64.getEncoder().encodeToString(ByteArray(16).also(SecureRandom()::nextBytes))
            output.write(
                (
                    "GET $path HTTP/1.1\r\n${headers}Upgrade: websocket\r\nConnection: Upgrade\r\n" +
                        "Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: $key\r\n\r\n"
                    ).toByteArray(),
            )
            output.flush()
            val status = Http.line(input).split(" ").getOrNull(1)
            if (status == "403") throw Tunnel.Refused()
            if (status != "101") throw IOException("no tunnel there: $status")
            while (Http.line(input).isNotEmpty()) Unit
            return WebSocket(input, output)
        }
    }
}
