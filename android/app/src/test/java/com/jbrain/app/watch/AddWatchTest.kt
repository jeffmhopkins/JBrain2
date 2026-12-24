package com.jbrain.app.watch

import com.jbrain.app.watch.AddWatch.Bar
import com.jbrain.app.watch.AddWatch.Fix
import com.jbrain.app.watch.AddWatch.Mode
import com.jbrain.app.watch.AddWatch.Step
import com.jbrain.app.watch.AddWatch.Walk
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AddWatchTest {
    private fun Walk.through(n: Int) = (1..n).fold(this) { w, _ -> w.passed() }

    @Test
    fun `adding a watch goes step by step to done`() {
        val steps = generateSequence(Walk()) { if (it.done) null else it.passed() }.toList()
        assertEquals(Step.entries + Step.HELLO, steps.map { it.step })
        assertTrue(steps.last().done)
        assertEquals(listOf(Step.WIRELESS, Step.PAIR, Step.INSTALL), Mode.UPDATE.steps)
    }

    @Test
    fun `a failed step shows its fix and keeps its place until it passes`() {
        val pair = Walk().through(2).working()
        assertTrue(pair.busy)
        val failed = pair.failed(Fix.PAIR_FAILED)
        assertEquals(Step.PAIR, failed.step)
        assertEquals(Fix.PAIR_FAILED, failed.fix)
        assertFalse(failed.busy)
        val again = failed.working()
        assertNull(again.fix)
        assertEquals(Step.INSTALL, again.passed().step)
        assertNull(again.passed().fix)
    }

    @Test
    fun `back shows the step before without undoing it, and stops at the first`() {
        val w = Walk().through(3).failed(Fix.WATCH_UNREACHABLE)
        assertEquals(Step.PAIR, w.back().step)
        assertNull(w.back().fix)
        assertEquals(Walk(), Walk().back())
        val done = Walk().through(Step.entries.size)
        assertTrue(done.done)
        assertEquals(Step.HELLO, done.back().step)
        assertFalse(done.back().done)
    }

    @Test
    fun `a watch that still knows this phone skips the pairing`() {
        assertEquals(Step.INSTALL, Walk().through(1).alreadyPaired("10.0.0.7").step)
        val update = Walk().toUpdate()
        assertEquals(Step.INSTALL, update.alreadyPaired("10.0.0.7").step)
        assertEquals("10.0.0.7", update.alreadyPaired("10.0.0.7").host)
        assertEquals(Step.PAIR, update.passed().step)
    }

    @Test
    fun `the watch that paired is the one kept, through an update and a restart, not a new one`() {
        val paired = Walk().through(2).paired("192.168.1.20")
        assertEquals(Step.INSTALL, paired.step)
        assertEquals("192.168.1.20", paired.host)
        assertEquals("192.168.1.20", paired.toUpdate().host)
        assertEquals("192.168.1.20", AddWatch.restore(AddWatch.save(paired)).host)
        assertEquals("192.168.1.20", paired.startOver().host)
        assertNull(AddWatch.restore(AddWatch.save(paired) + ("host" to "a b/c")).host)
    }

    @Test
    fun `an install that failed says why in the words that fit`() {
        assertEquals(Fix.OTHER_SIGNER, AddWatch.installFix(java.io.IOException("Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: x]")))
        assertEquals(Fix.OLD_APP, AddWatch.installFix(Exception("Install failed: Failure [INSTALL_FAILED_CONFLICTING_PROVIDER: Scanning Failed.: ]")))
        assertEquals(Fix.INSTALL_FAILED, AddWatch.installFix(java.io.IOException("Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]")))
        // The link worked; the watch has another build. Not "the watch didn't answer".
        assertEquals(Fix.INSTALL_FAILED, AddWatch.installFix(AddWatch.WrongVersion("the watch has version 3, not 4")))
        assertEquals(Fix.NOT_PAIRED, AddWatch.installFix(java.io.IOException("auth failed")))
        assertEquals(Fix.WATCH_UNREACHABLE, AddWatch.installFix(java.net.SocketTimeoutException("timed out")))
        assertEquals(Fix.WATCH_UNREACHABLE, AddWatch.installFix(java.net.ConnectException("refused")))
        assertEquals(Fix.INSTALL_FAILED, AddWatch.installFix(IllegalStateException("odd")))
    }

    @Test
    fun `the install says whether the watch can update itself, and the update keeps it`() {
        val w = Walk().through(3).installed(canUpdateItself = false)
        assertEquals(Step.JOIN, w.step)
        assertEquals(false, w.selfUpdate)
        val joined = w.joined("4b1c-id")
        assertEquals(Step.WORDS, joined.step)
        val update = joined.through(2).toUpdate()
        assertEquals(Mode.UPDATE, update.mode)
        assertEquals(0, update.at)
        assertEquals(false, update.selfUpdate)
        assertEquals("4b1c-id", update.watchId)
        assertTrue(update.through(3).done)
        assertEquals(Walk(host = update.host), update.startOver())
    }

    @Test
    fun `the bar shows done, this one and to come`() {
        assertEquals(listOf(Bar.DONE, Bar.DONE, Bar.NOW) + List(4) { Bar.TO_DO }, Walk().through(2).bar())
        assertEquals(List(7) { Bar.DONE }, Walk().through(7).bar())
    }

    @Test
    fun `it is kept and comes back where it stopped, with a welcome`() {
        val w = Walk().through(3).installed(true).joined("0f6e8a2c-1d2b-4c3e-9f00-1234567890ab")
        val back = AddWatch.restore(AddWatch.save(w.working().failed(Fix.CONFIRM_FAILED)))
        assertEquals(Step.WORDS, back.step)
        assertEquals("0f6e8a2c-1d2b-4c3e-9f00-1234567890ab", back.watchId)
        assertEquals(true, back.selfUpdate)
        assertNull(back.fix)
        assertFalse(back.busy)
        assertTrue(back.welcomeBack)
        assertFalse(back.passed().welcomeBack)
        assertEquals("Welcome back. Steps 1–5 are still done.", AddWatch.welcome(back.at))
        assertEquals("Welcome back. Step 1 is still done.", AddWatch.welcome(1))
        assertFalse(AddWatch.restore(AddWatch.save(Walk())).welcomeBack)
        val done = AddWatch.restore(AddWatch.save(w.through(2)))
        assertTrue(done.done)
        assertFalse(done.welcomeBack)
    }

    @Test
    fun `the words and the hello go back to joining without the watch that joined`() {
        val noWatch = AddWatch.save(Walk().through(5)) - "watch"
        assertEquals(Step.JOIN, AddWatch.restore(noWatch).step)
        val odd = AddWatch.save(Walk().through(5).copy(watchId = "x")) + ("watch" to "'; rm")
        assertEquals(Step.JOIN, AddWatch.restore(odd).step)
    }

    @Test
    fun `a record that does not read starts afresh`() {
        listOf(
            emptyMap(),
            mapOf("mode" to "SIDELOAD", "at" to "1"),
            mapOf("mode" to "ADD", "at" to "9"),
            mapOf("mode" to "UPDATE", "at" to "-1"),
            mapOf("mode" to "ADD", "at" to "x"),
        ).forEach { assertEquals(it.toString(), Walk(), AddWatch.restore(it)) }
        assertNull(AddWatch.restore(mapOf("mode" to "ADD", "at" to "1", "self_update" to "yes")).selfUpdate)
    }

    private class Clock {
        var ms = 0L
        val asks = mutableListOf<Long>()
    }

    private fun Clock.hello(heardAt: Long?, asked: () -> Boolean = { true }) = AddWatch.waitForHello(
        AddWatch.HELLO_MS, AddWatch.HELLO_POLL_MS, { ms }, { ms += it }, asked,
    ) { asks += ms; heardAt != null && ms >= heardAt }

    @Test
    fun `say hello waits out the box's once-a-minute stamp before it gives up`() {
        val late = Clock()
        assertTrue(late.hello(heardAt = 61_000))
        assertTrue(late.ms in 61_000..64_000)

        val never = Clock()
        assertFalse(never.hello(heardAt = null))
        assertTrue(never.ms >= 90_000 && never.ms < 90_000 + AddWatch.HELLO_POLL_MS)

        val now = Clock()
        assertTrue(now.hello(heardAt = 0))
        assertEquals(listOf(0L), now.asks)
    }

    @Test
    fun `say hello stops asking once the owner leaves the step`() {
        val left = Clock()
        assertFalse(left.hello(heardAt = null) { left.ms < 6_000 })
        assertEquals(listOf(0L, 3_000L, 6_000L), left.asks)
    }

    @Test
    fun `add a watch never reopens the last update's done screen`() {
        // Owner, 2026-12-24: Update the watch put the app on an unpaired watch, and Open showed
        // "The watch is up to date" again with no way to pair it.
        val updated = Walk(Mode.UPDATE, host = "192.168.1.20", selfUpdate = true).through(3)
        val saved = AddWatch.restore(AddWatch.save(updated))
        val opened = AddWatch.opened(saved, update = false)
        assertEquals(Mode.ADD, opened.mode)
        assertEquals(Step.DEVELOPER, opened.step)
        assertFalse(opened.done)
        assertEquals("192.168.1.20", opened.host)
        assertEquals(true, opened.selfUpdate)

        val enrolled = Walk().through(4).joined("4b1c-id").through(2)
        val again = AddWatch.opened(enrolled, update = false)
        assertFalse(again.done)
        assertEquals("4b1c-id", again.watchId)
        assertFalse(AddWatch.opened(AddWatch.opened(enrolled.toUpdate().through(3), false), true).through(3).unpaired)

        val midAdd = Walk().through(4)
        assertEquals(midAdd, AddWatch.opened(midAdd, update = false))
        assertEquals(Mode.UPDATE, AddWatch.opened(midAdd, update = true).mode)
    }

    @Test
    fun `an update on a watch never paired with the box goes on to pair it`() {
        val updated = Walk(Mode.UPDATE, host = "192.168.1.20", selfUpdate = true).through(2).installed(true)
        assertTrue(updated.unpaired)
        val pair = updated.toPair()
        assertEquals(Mode.ADD, pair.mode)
        assertEquals(Step.JOIN, pair.step)
        assertEquals("192.168.1.20", pair.host)
        assertTrue(pair.joined("4b1c-id").through(2).done)

        val paired = Walk().through(4).joined("4b1c-id").through(2).toUpdate().through(3)
        assertFalse(paired.unpaired)
        assertFalse(Walk(Mode.UPDATE).through(2).unpaired)
    }

    @Test
    fun `a join that wipes the watch and fails leaves it unpaired`() {
        val enrolled = Walk().through(4).joined("0f6e8a2c-1d2b").through(2)
        val again = AddWatch.opened(AddWatch.restore(AddWatch.save(enrolled)), update = false)
        assertEquals("0f6e8a2c-1d2b", again.watchId)
        val failedJoin = again.through(4).working().wiped().failed(Fix.NOT_JOINED)
        assertNull(failedJoin.watchId)
        assertTrue(failedJoin.toUpdate().through(3).unpaired)
        val noCode = again.through(4).working().failed(Fix.NO_CODE)
        assertEquals("0f6e8a2c-1d2b", noCode.watchId)
        assertFalse(noCode.toUpdate().through(3).unpaired)
    }

    @Test
    fun `a refused hand-over says why in one line`() {
        val said = "Error while accessing provider:com.jbrain.watch.handover\njava.lang.SecurityException: only from the phone's debugging link\n\tat x"
        assertEquals("java.lang.SecurityException: only from the phone's debugging link", WatchHandOver.why(said, 0))
        assertEquals("exit 1", WatchHandOver.why("  ", 1))
        assertEquals(4096L, WatchLink.size("4096\n"))
        assertNull(WatchLink.size("stat: No such file"))
    }

    @Test
    fun `adding another keeps the address this phone paired with`() {
        val paired = Walk().through(2).paired("192.168.1.20")
        val again = paired.through(4).startOver()
        assertEquals(Step.DEVELOPER, again.step)
        assertEquals("192.168.1.20", again.host)
        assertNull(again.watchId)
    }
}
