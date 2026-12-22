package com.jbrain.app

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.Base64
import kotlin.concurrent.thread

class BoxProxyTest {
    /** A box that greets, then says back what it hears. */
    private val box = ServerSocket(0, 5, InetAddress.getLoopbackAddress())
    private var dials = 0
    private var reachable = true
    private val proxy = BoxProxy("box.test") {
        dials += 1
        if (!reachable) throw IOException("away")
        Socket(InetAddress.getLoopbackAddress(), box.localPort)
    }.apply { start() }

    init {
        thread(isDaemon = true) {
            while (!box.isClosed) {
                val s = runCatching { box.accept() }.getOrNull() ?: break
                thread(isDaemon = true) { s.use { it.getInputStream().copyTo(it.getOutputStream()) } }
            }
        }
    }

    @After
    fun stop() {
        proxy.stop()
        box.close()
    }

    private fun ask(head: String, password: String? = proxy.password): Socket {
        val auth = password?.let {
            "Proxy-Authorization: Basic ${Base64.getEncoder().encodeToString("${proxy.user}:$it".toByteArray())}\r\n"
        }.orEmpty()
        return Socket(InetAddress.getLoopbackAddress(), proxy.port).apply {
            soTimeout = 5_000
            getOutputStream().write("$head\r\n$auth\r\n".toByteArray())
        }
    }

    private fun line(s: Socket): String {
        val out = StringBuilder()
        while (!out.endsWith("\r\n\r\n")) out.append(s.getInputStream().read().also { check(it >= 0) }.toChar())
        return out.lines().first()
    }

    @Test
    fun `carries bytes both ways once let in, and hangs up with the page`() {
        ask("CONNECT box.test:443 HTTP/1.1").use { s ->
            assertEquals("HTTP/1.1 200 Connection Established", line(s))
            s.getOutputStream().write("hello".toByteArray())
            assertEquals("hello", s.getInputStream().readNBytes(5).decodeToString())
            s.shutdownOutput()
            assertEquals(-1, s.getInputStream().read())
        }
    }

    @Test
    fun `another app on the phone gets nowhere`() {
        for (password in listOf(null, "", "guess")) {
            ask("CONNECT box.test:443 HTTP/1.1", password).use { s ->
                assertTrue(line(s).startsWith("HTTP/1.1 407"))
            }
        }
        assertEquals(0, dials)
    }

    @Test
    fun `strangers holding connections open don't keep the page out, and are hung up on`() {
        val slow = List(150) { Socket(InetAddress.getLoopbackAddress(), proxy.port).apply { soTimeout = 8_000 } }
        val started = System.nanoTime()
        ask("CONNECT box.test:443 HTTP/1.1").use { s -> assertEquals("HTTP/1.1 200 Connection Established", line(s)) }
        // A byte now and then doesn't buy more time.
        val drip = slow.first()
        thread(isDaemon = true) { runCatching { repeat(20) { drip.getOutputStream().write(65); Thread.sleep(300) } } }
        assertEquals(-1, runCatching { drip.getInputStream().read() }.getOrDefault(-1))
        assertTrue((System.nanoTime() - started) / 1e9 < 5)
        slow.forEach(Socket::close)
    }

    @Test
    fun `listens where the WebView is sent`() {
        Socket(InetAddress.getByName("127.0.0.1"), proxy.port).close()
    }

    @Test
    fun `only the box's host and port, and only CONNECT`() {
        for (target in listOf("other.test:443", "box.test:80", "box.test:8443", "127.0.0.1:443")) {
            ask("CONNECT $target HTTP/1.1").use { s -> assertTrue(line(s).startsWith("HTTP/1.1 403")) }
        }
        ask("GET http://box.test/ HTTP/1.1").use { s -> assertTrue(line(s).startsWith("HTTP/1.1 405")) }
        assertEquals(0, dials)
    }

    @Test
    fun `a box that is away is said, not waited on`() {
        reachable = false
        ask("CONNECT box.test:443 HTTP/1.1").use { s -> assertTrue(line(s).startsWith("HTTP/1.1 502")) }
    }

    @Test
    fun `the home path falls back to the last address and remembers what worked`() {
        var saved: String? = "127.0.0.1"
        val home = HomePath({ "no-such-host.invalid" }, box.localPort, { saved }, { saved = it })
        home.dial().use { assertTrue(it.isConnected) }
        saved = null
        HomePath({ "localhost" }, box.localPort, { saved }, { saved = it }).dial().close()
        assertTrue(InetAddress.getByName(saved).isLoopbackAddress)
        assertThrows(IOException::class.java) { HomePath({ null }).dial() }
    }
}
