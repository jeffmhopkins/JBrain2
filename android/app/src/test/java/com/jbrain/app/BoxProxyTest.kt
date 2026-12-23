package com.jbrain.app

import com.jbrain.boxlink.HomePath
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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
    fun `hanging up ends what is open, and the next connection is dialed anew`() {
        ask("CONNECT box.test:443 HTTP/1.1").use { s ->
            assertEquals("HTTP/1.1 200 Connection Established", line(s))
            s.getOutputStream().write("a".toByteArray())
            assertEquals('a'.code, s.getInputStream().read())
            proxy.hangUp()
            assertEquals(-1, s.getInputStream().read())
        }
        ask("CONNECT box.test:443 HTTP/1.1").use { s -> assertTrue(line(s).startsWith("HTTP/1.1 200")) }
        assertEquals(2, dials)
    }

    @Test
    fun `a far end that hangs up on the handshake is told of, and one that answers is not`() {
        val told = java.util.concurrent.LinkedBlockingQueue<Int>()
        for (size in listOf(7, 2_000)) {
            ServerSocket(0, 5, InetAddress.getLoopbackAddress()).use { far ->
                val one = BoxProxy("box.test", { told.add(size) }) { Socket(far.inetAddress, far.localPort) }.apply { start() }
                val auth = Base64.getEncoder().encodeToString("${one.user}:${one.password}".toByteArray())
                thread(isDaemon = true) { far.accept().use { it.getOutputStream().write(ByteArray(size)) } }
                Socket(far.inetAddress, one.port).use { s ->
                    s.getOutputStream().write("CONNECT box.test:443 HTTP/1.1\r\nProxy-Authorization: Basic $auth\r\n\r\n".toByteArray())
                    line(s)
                    assertEquals(size, s.getInputStream().readAllBytes().size)
                }
                one.stop()
            }
        }
        assertEquals(7, told.poll(5, java.util.concurrent.TimeUnit.SECONDS))
        assertTrue(told.isEmpty())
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
        val home = HomePath({ "no-such-host.invalid" }, box.localPort, { null }, { saved }, { saved = it })
        home.dial().use { assertTrue(it.isConnected) }
        saved = null
        HomePath({ "localhost" }, box.localPort, { null }, { saved }, { saved = it }).dial().close()
        assertTrue(InetAddress.getByName(saved).isLoopbackAddress)
        assertThrows(IOException::class.java) { HomePath({ null }).dial() }
    }

    @Test
    fun `the box's IPv4 address goes before the name's IPv6 one and the last that worked`() {
        fun order(name: String, address: String?) =
            HomePath({ name }, address = { address }, last = { "10.0.0.9" }).candidates().map { it.hostAddress }
        assertEquals(listOf("192.168.1.10", "fd00:0:0:0:0:0:0:1", "10.0.0.9"), order("fd00::1", "192.168.1.10"))
        assertEquals(listOf("fd00:0:0:0:0:0:0:1", "10.0.0.9"), order("fd00::1", null))
        assertEquals(listOf("192.168.1.11", "192.168.1.10", "10.0.0.9"), order("192.168.1.11", "192.168.1.10"))
    }

    @Test
    fun `only a home network's IPv4 address is taken from the page`() {
        for (good in listOf("192.168.1.10", "10.0.0.2", "172.16.4.4")) assertTrue(good, HomePath.isHomeAddress(good))
        for (bad in listOf("", "8.8.8.8", "127.0.0.1", "box.example", "fd00::1", "192.168.1.999", "192.168.1.10:80")) {
            assertFalse(bad, HomePath.isHomeAddress(bad))
        }
    }
}
