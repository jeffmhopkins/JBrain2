package com.jbrain.app

import com.jbrain.app.notify.BoxLink
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class BoxPathTest {
    private val loop = InetAddress.getLoopbackAddress()
    private val box = ServerSocket(0, 50, loop)
    private val gateway = ServerSocket(0, 50, loop)
    private val tunnels = AtomicInteger()
    private val searches = AtomicInteger()
    private val found = CountDownLatch(1)
    private val nameKnown = CountDownLatch(1)
    @Volatile private var isBox = true
    @Volatile private var internet = true
    @Volatile private var wifi = true
    @Volatile private var time = 0L

    @After
    fun stop() {
        nameKnown.countDown()
        box.close()
        gateway.close()
    }

    /** The home network, whose names take as long to look up as the test likes. */
    private val lan = Lan({ host ->
        if (host == "slow") nameKnown.await(10, TimeUnit.SECONDS)
        listOf(loop)
    }, ::Socket)

    private fun path(name: String = "box", away: Boolean = true, headStart: Long = 5_000) = BoxPath(
        home = HomePath({ name }, box.localPort),
        away = {
            if (!away) null else ({
                tunnels.incrementAndGet()
                if (!internet) throw IOException("no internet")
                Socket(loop, gateway.localPort)
            })
        },
        lan = { lan.takeIf { wifi } },
        proves = {
            searches.incrementAndGet()
            isBox
        },
        found = found::countDown,
        headStartMs = headStart,
        againMs = 1_000,
        now = { time },
    )

    private fun BoxPath.goes(): String = dial().use { if (it.port == box.localPort) "home" else "away" }

    @Test
    fun `at home it goes straight there, having made sure once`() {
        val path = path()
        repeat(3) { assertEquals("home", path.goes()) }
        assertEquals(0, tunnels.get())
        assertEquals(1, searches.get())
    }

    @Test
    fun `on mobile data it goes through the tunnel without a look round`() {
        wifi = false
        assertEquals("away", path().goes())
        assertEquals(0, searches.get())
    }

    @Test
    fun `another machine at the box's address is passed over, and not asked again at once`() {
        isBox = false
        val path = path()
        repeat(3) { assertEquals("away", path.goes()) }
        assertEquals(1, searches.get())
    }

    @Test
    fun `a box slow to turn up is not waited for, and then brings the page home`() {
        val path = path(name = "slow", headStart = 50)
        assertEquals("away", path.goes())
        nameKnown.countDown()
        assertTrue(found.await(5, TimeUnit.SECONDS))
        assertEquals("home", path.goes())
    }

    @Test
    fun `a box that was off is found again after a while, without keeping anyone waiting`() {
        isBox = false
        val path = path()
        assertEquals("away", path.goes())
        isBox = true
        time = 500
        assertEquals("away", path.goes())
        time = 2_000
        // Whichever this one takes, it is what sets the box looked for again.
        path.goes()
        assertTrue(found.await(5, TimeUnit.SECONDS))
        assertEquals("home", path.goes())
    }

    @Test
    fun `another network is looked over anew`() {
        val path = path()
        assertEquals("home", path.goes())
        isBox = false
        path.reset()
        assertEquals("away", path.goes())
    }

    @Test
    fun `with the internet down home is tried whatever it could prove`() {
        isBox = false
        internet = false
        assertEquals("home", path().goes())
        box.close()
        assertThrows(IOException::class.java) { path().dial() }
    }

    @Test
    fun `a box gone from home is reached through the tunnel`() {
        val path = path()
        assertEquals("home", path.goes())
        box.close()
        assertEquals("away", path.goes())
    }

    @Test
    fun `before the box has given its public address there is only home`() {
        isBox = false
        assertEquals("home", path(away = false).goes())
        assertEquals(0, searches.get())
    }

    @Test
    fun `a stranger proves nothing, and a box that wants newer TLS than the phone's passes`() {
        val ca = Enrollment.certificate(JSONObject(javaClass.getResource("/enrollment.json")!!.readText()).getString("owner_ca"))
        fun says(reply: ByteArray): Boolean {
            thread(isDaemon = true) {
                box.accept().use {
                    it.getInputStream().read(ByteArray(4096))
                    it.getOutputStream().write(reply)
                }
            }
            return Socket(loop, box.localPort).use { runCatching { BoxLink.Proof(ca)(it) }.getOrDefault(false) }
        }
        assertFalse(says("HTTP/1.1 400 Bad Request\r\n\r\n".toByteArray()))
        assertFalse(says(ByteArray(0)))
        // A TLS alert, handshake_failure: what the box says to a client without its key exchange.
        assertTrue(says(byteArrayOf(0x15, 3, 3, 0, 2, 2, 40)))
        // And certificate_unknown, which says nothing of the kind.
        assertFalse(says(byteArrayOf(0x15, 3, 3, 0, 2, 2, 46)))
    }
}
