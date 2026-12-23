package com.jbrain.boxlink

import java.io.IOException
import java.io.InputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.KeyPairGenerator
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.Base64
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class TunnelTest {
    private val pair = KeyPairGenerator.getInstance("EC").run {
        initialize(ECGenParameterSpec("secp384r1"))
        generateKeyPair()
    }
    private val phone = Tunnel.Phone(pair.public) { data ->
        Signature.getInstance("SHA384withECDSA").run {
            initSign(pair.private)
            update(data)
            sign()
        }
    }
    private val server = ServerSocket(0, 5, InetAddress.getLoopbackAddress())
    private val nonce = ByteArray(32) { it.toByte() }

    /** The request, and every message the gateway was sent, for the tests to look at. */
    private val request = CompletableFuture<String>()
    private val goodbye = CompletableFuture<Int>()

    @After fun stop() = server.close()

    private fun tunnel() = Tunnel("https://box.example", phone, "test") { host, port ->
        assertEquals("box.example" to 443, host to port)
        Socket(InetAddress.getLoopbackAddress(), server.localPort)
    }

    private fun InputStream.frame(): Pair<Int, ByteArray> {
        val kind = read() and 0x0f
        val second = read()
        assertTrue("a client masks", second and 0x80 != 0)
        var size = second and 0x7f
        if (size == 126) size = (read() shl 8) or read()
        val mask = readNBytes(4)
        val data = readNBytes(size)
        return kind to ByteArray(size) { (data[it].toInt() xor mask[it and 3].toInt()).toByte() }
    }

    private fun Socket.say(kind: Int, data: ByteArray) {
        val size = data.size
        val head = when {
            size < 126 -> byteArrayOf((0x80 or kind).toByte(), size.toByte())
            size < 0x10000 -> byteArrayOf((0x80 or kind).toByte(), 126, (size shr 8).toByte(), size.toByte())
            else -> byteArrayOf((0x80 or kind).toByte(), 127, 0, 0, 0, 0, 0, (size shr 16).toByte(), (size shr 8).toByte(), size.toByte())
        }
        getOutputStream().write(head + data)
    }

    private fun InputStream.request(): String {
        val head = StringBuilder()
        while (!head.endsWith("\r\n\r\n")) head.append(read().toChar())
        return head.toString()
    }

    private fun header(head: String, name: String): ByteArray =
        Base64.getUrlDecoder().decode(head.lines().first { it.startsWith("x-jbrain-tunnel-$name: ") }.substringAfter(": "))

    /** The box's half, up to the open pipe, and then [after]. */
    private fun gateway(upgrade: String = "101 Switching Protocols", nonces: String = "200 OK", after: (Socket, InputStream) -> Unit = { _, _ -> }) = thread(isDaemon = true) {
        server.accept().use { s ->
            val input = s.getInputStream()
            val asked = input.request()
            assertTrue(asked, asked.startsWith("GET /api/owner-tunnel/nonce HTTP/1.1\r\nHost: box.example\r\n"))
            // In pieces, as Cloudflare sends it.
            val body = if (nonces != "200 OK") "no".repeat(5_000) else
                JSONObject().put("nonce", Base64.getUrlEncoder().withoutPadding().encodeToString(nonce)).toString()
            s.getOutputStream().write(
                "HTTP/1.1 $nonces\r\nTransfer-Encoding: chunked\r\n\r\n${body.length.toString(16)}\r\n$body\r\n0\r\n\r\n".toByteArray(),
            )
            if (nonces != "200 OK") return@use
            val head = input.request()
            request.complete(head)
            assertArrayEquals(pair.public.encoded, header(head, "key"))
            assertArrayEquals(nonce, header(head, "nonce"))
            val good = Signature.getInstance("SHA384withECDSA").run {
                initVerify(pair.public)
                update("jbrain-tunnel hello\u0000".toByteArray() + nonce)
                verify(header(head, "sig"))
            }
            if (!good) return@use
            s.getOutputStream().write("HTTP/1.1 $upgrade\r\nUpgrade: websocket\r\n\r\n".toByteArray())
            if (upgrade.startsWith("101")) after(s, input)
        }
    }

    private fun echo(s: Socket, input: InputStream) {
        while (true) {
            val (kind, data) = input.frame()
            if (kind == 8) {
                goodbye.complete(data.size)
                return
            }
            if (kind == 2) s.say(2, data)
        }
    }

    @Test
    fun `carries a large upload whole and says goodbye`() {
        gateway(after = ::echo)
        val sent = ByteArray(3_000_000) { (it * 31).toByte() }
        tunnel().dial().socket.use { s ->
            s.soTimeout = 20_000
            thread(isDaemon = true) { s.getOutputStream().write(sent) }
            assertArrayEquals(sent, s.getInputStream().readNBytes(sent.size))
        }
        assertEquals(0, goodbye.get(5, TimeUnit.SECONDS))
        val head = request.get()
        assertTrue(head, head.startsWith("GET /api/owner-tunnel HTTP/1.1\r\nHost: box.example\r\n"))
    }

    @Test
    fun `takes the box's larger pieces, answers its pings, and ends when it does`() {
        val pong = CompletableFuture<String>()
        gateway { s, input ->
            s.say(9, "still there".toByteArray())
            s.say(2, ByteArray(65536) { 7 })
            pong.complete(input.frame().let { (kind, data) -> "$kind ${data.decodeToString()}" })
            s.say(8, ByteArray(0))
        }
        tunnel().dial().socket.use { s ->
            s.soTimeout = 5_000
            assertArrayEquals(ByteArray(65536) { 7 }, s.getInputStream().readNBytes(65536))
            assertEquals("10 still there", pong.get(5, TimeUnit.SECONDS))
            assertEquals(-1, s.getInputStream().read())
        }
    }

    @Test
    fun `a phone the box won't have, or a box with no tunnel, is an error and not a dead line`() {
        for (way in listOf<() -> Unit>({ gateway("403 Forbidden") }, { gateway(nonces = "403 Forbidden") })) {
            way()
            assertThrows(Tunnel.Refused::class.java) { tunnel().dial() }
        }
        for (way in listOf<() -> Unit>({ gateway("502 Bad Gateway") }, { gateway(nonces = "404 Not Found") })) {
            way()
            assertFalse(assertThrows(IOException::class.java) { tunnel().dial() } is Tunnel.Refused)
        }
    }

    @Test
    fun `nonsense from the far end ends the pipe`() {
        // A size no frame of the box's has.
        gateway { s, _ -> s.getOutputStream().write(byteArrayOf(0x82.toByte(), 127, 0x7f, 0, 0, 0, 0, 0, 0, 0)) }
        val pipe = tunnel().dial()
        pipe.socket.soTimeout = 5_000
        assertEquals(-1, pipe.socket.getInputStream().read())
        assertFalse(pipe.open)
    }

    @Test
    fun `only a bare https address is the box's public one`() {
        for (good in listOf("https://box.example", "https://box.example:8443")) assertEquals(good, Tunnel.origin(good))
        for (bad in listOf("", "http://box.example", "https://", "https://a@box.example", "https://box.example/x", "https://box.example?x", "box.example", "https://box .example")) {
            assertNull(bad, Tunnel.origin(bad))
        }
    }

    @Test
    fun `a typed address may be a bare name or a link to the web app`() {
        for (text in listOf("box.example", " Box.Example ", "https://box.example/", "https://box.example/chat?x=1#y")) {
            assertEquals(text, "https://box.example", Tunnel.typed(text))
        }
        assertEquals("https://box.example:8443", Tunnel.typed("box.example:8443"))
        for (bad in listOf("", "box", "http://box.example", "https://me@box.example", "two words.example", "box.example:99999")) {
            assertNull(bad, Tunnel.typed(bad))
        }
    }
}
