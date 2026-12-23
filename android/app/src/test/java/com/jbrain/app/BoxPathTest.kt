package com.jbrain.app

import com.jbrain.app.notify.BoxLink
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CompletableFuture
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
    private val nameKnown = CountDownLatch(1)
    /** Holds a tunnel in the middle of being dialed. */
    private val dialing = CountDownLatch(1)
    @Volatile private var slowTunnel = false
    @Volatile private var proof = Proof.BOX
    @Volatile private var internet = true
    @Volatile private var wifi = true
    @Volatile private var time = 0L

    @After
    fun stop() {
        nameKnown.countDown()
        dialing.countDown()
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
                if (slowTunnel) dialing.await(10, TimeUnit.SECONDS)
                Socket(loop, gateway.localPort).let { Pipe(it, listOf(it)) }
            })
        },
        lan = { lan.takeIf { wifi } },
        proof = {
            searches.incrementAndGet()
            proof
        },
        headStartMs = headStart,
        againMs = 1_000,
        quietMs = 100,
        now = { time },
    )

    /** Waits for a pipe to be ended from this side. */
    private fun Socket.ends(): Boolean {
        val until = System.nanoTime() + 5_000_000_000
        while (!isClosed && System.nanoTime() < until) Thread.sleep(10)
        return isClosed
    }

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
        proof = Proof.STRANGER
        val path = path()
        repeat(3) { assertEquals("away", path.goes()) }
        assertEquals(1, searches.get())
    }

    @Test
    fun `a box slow to turn up is not waited for, and then what is open moves home`() {
        val path = path(name = "slow", headStart = 50)
        val early = path.dial()
        assertEquals(gateway.localPort, early.port)
        assertFalse(early.isClosed)
        nameKnown.countDown()
        assertTrue(early.ends())
        assertEquals("home", path.goes())
    }

    @Test
    fun `a tunnel still being dialed when the box turns up moves home too`() {
        slowTunnel = true
        val path = path(name = "slow", headStart = 50)
        val early = CompletableFuture.supplyAsync { path.dial() }
        while (tunnels.get() == 0) Thread.sleep(5)
        nameKnown.countDown()
        while (searches.get() == 0) Thread.sleep(5)
        assertEquals("home", path.goes())
        dialing.countDown()
        assertTrue(early.get(5, TimeUnit.SECONDS).ends())
    }

    @Test
    fun `coming home moves what was opened on the way, with nobody dialing`() {
        wifi = false
        val path = path()
        val road = path.dial()
        wifi = true
        path.reset()
        assertTrue(road.ends())
    }

    @Test
    fun `a pipe that is busy is left to finish, and one away from home is left alone`() {
        wifi = false
        val path = path()
        val pipe = Socket(loop, gateway.localPort).let { Pipe(it, listOf(it)) }
        val busy = BoxPath(HomePath({ "box" }, box.localPort), { { pipe } }, { lan.takeIf { wifi } }, { Proof.BOX }, quietMs = 1_000)
        val road = path.dial()
        busy.dial()
        path.reset()
        wifi = true
        busy.reset()
        repeat(30) {
            pipe.moved()
            Thread.sleep(20)
        }
        assertTrue(pipe.open)
        assertFalse(road.isClosed)
        assertTrue(pipe.socket.ends())
    }

    @Test
    fun `a page that keeps asking moves home in one of its pauses`() {
        val pipe = Socket(loop, gateway.localPort).let { Pipe(it, listOf(it)) }
        wifi = false
        val path = BoxPath(HomePath({ "box" }, box.localPort), { { pipe } }, { lan.takeIf { wifi } }, { Proof.BOX }, quietMs = 600)
        path.dial()
        wifi = true
        path.reset()
        val began = System.nanoTime()
        while (pipe.open && System.nanoTime() - began < 10_000_000_000) {
            pipe.moved()
            Thread.sleep(300)
        }
        assertFalse(pipe.open)
    }

    @Test
    fun `the box is found past a machine that only might be it`() {
        val asked = AtomicInteger()
        val two = Lan({ listOf(loop, InetAddress.getByName("127.0.0.2")) }, ::Socket)
        ServerSocket(0, 5, InetAddress.getByName("0.0.0.0")).use { both ->
            val found = HomePath({ "box" }, both.localPort).search(two, Runnable::run) {
                if (asked.incrementAndGet() == 1) Proof.MAYBE else Proof.BOX
            }
            assertEquals("127.0.0.2", found?.at?.hostAddress)
        }
    }

    @Test
    fun `a box that was off is found again after a while, without keeping anyone waiting`() {
        proof = Proof.STRANGER
        val path = path()
        assertEquals("away", path.goes())
        proof = Proof.BOX
        time = 500
        val road = path.dial()
        assertEquals(gateway.localPort, road.port)
        time = 2_000
        // Whichever this one takes, it is what sets the box looked for again.
        path.goes()
        assertTrue(road.ends())
        assertEquals("home", path.goes())
    }

    @Test
    fun `one that may be the box is taken for it until it hangs up on the page`() {
        proof = Proof.MAYBE
        val path = path()
        // Only the page tries it: the phone's own TLS has been turned away there already.
        assertEquals("away", path.goes())
        val road = path.dial(page = true)
        assertEquals(box.localPort, road.port)
        path.hungUp(road)
        time = 100_000
        fun page() = path.dial(page = true).use { if (it.port == box.localPort) "home" else "away" }
        assertEquals("away", page())
        path.reset()
        assertEquals("home", page())
        // One that proved itself is the box, whatever becomes of a connection.
        proof = Proof.BOX
        path.reset()
        path.dial().use(path::hungUp)
        assertEquals("home", path.goes())
    }

    @Test
    fun `another network is looked over anew`() {
        val path = path()
        assertEquals("home", path.goes())
        proof = Proof.STRANGER
        path.reset()
        assertEquals("away", path.goes())
    }

    @Test
    fun `with the internet down home is tried whatever it could prove`() {
        proof = Proof.STRANGER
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
        proof = Proof.STRANGER
        assertEquals("home", path(away = false).goes())
        assertEquals(0, searches.get())
    }

    @Test
    fun `a stranger proves nothing, and a box that wants newer TLS than the phone's might be one`() {
        val ca = Enrollment.certificate(JSONObject(javaClass.getResource("/enrollment.json")!!.readText()).getString("owner_ca"))
        fun says(reply: ByteArray): Proof {
            thread(isDaemon = true) {
                box.accept().use {
                    it.getInputStream().read(ByteArray(4096))
                    it.getOutputStream().write(reply)
                }
            }
            return Socket(loop, box.localPort).use { runCatching { BoxLink.Prover(ca)(it) }.getOrDefault(Proof.STRANGER) }
        }
        assertEquals(Proof.STRANGER, says("HTTP/1.1 400 Bad Request\r\n\r\n".toByteArray()))
        assertEquals(Proof.STRANGER, says(ByteArray(0)))
        // A TLS alert, handshake_failure: what the box says to a client without its key exchange.
        assertEquals(Proof.MAYBE, says(byteArrayOf(0x15, 3, 3, 0, 2, 2, 40)))
        // And certificate_unknown, which says nothing of the kind.
        assertEquals(Proof.STRANGER, says(byteArrayOf(0x15, 3, 3, 0, 2, 2, 46)))
    }
}
