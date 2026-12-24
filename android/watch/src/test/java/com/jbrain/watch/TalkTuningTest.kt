package com.jbrain.watch

import com.jbrain.boxlink.Tuning
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TalkTuningTest {
    private fun tuned(values: String) = TalkTuning(Tuning.parse(200, "{\"values\":$values}")!!)

    @Test
    fun `with nothing from the box a talk is as built`() {
        val t = TalkTuning()
        assertEquals(Talking.QUIET_MS, t.quietMs)
        assertEquals(Endpointer.HOLD_FRAMES, t.holdFrames)
        WatchSettings.Mic.entries.forEach { assertEquals(it.levels, t.levels(it)) }
        assertTrue(Talking.isThanks("thanks jerv", t.thanks))
    }

    @Test
    fun `the box tunes the quiet, the words, the hold and the bars`() {
        val t = tuned("{\"talk.quiet_ms\":30000,\"talk.thanks\":[\"ta\"],\"talk.hold_frames\":50,\"mic.high.begin\":1.4,\"mic.high.gain\":4}")
        assertEquals(30_000L, t.quietMs)
        assertTrue(Talking.isThanks("ta", t.thanks))
        assertFalse(Talking.isThanks("thanks", t.thanks))
        assertEquals(50, t.holdFrames)
        assertEquals(1.4, t.levels(WatchSettings.Mic.HIGH).begin, 0.0)
        assertEquals(4, t.levels(WatchSettings.Mic.HIGH).gain)
        assertEquals(WatchSettings.Mic.LOW.levels, t.levels(WatchSettings.Mic.LOW))
    }

    @Test
    fun `a value that would break a talk is not taken`() {
        val t = tuned("{\"talk.quiet_ms\":10,\"mic.low.begin\":0.5,\"talk.hold_frames\":100,\"talk.hold_max_frames\":20}")
        assertEquals(Talking.QUIET_MS, t.quietMs)
        assertEquals(WatchSettings.Mic.LOW.begin, t.levels(WatchSettings.Mic.LOW).begin, 0.0)
        // The longest hold never falls under the plain one.
        assertEquals(100, t.holdMaxFrames)
        // Keeping in speech harder than beginning it would cut the owner off: not taken.
        val odd = tuned("{\"mic.medium.begin\":1.5,\"mic.medium.keep\":2.5,\"mic.medium.min_keep\":400}")
        assertEquals(WatchSettings.Mic.MEDIUM.levels, odd.levels(WatchSettings.Mic.MEDIUM))
    }

    @Test
    fun `an end word is taken as a talk hears it`() {
        val t = tuned("{\"talk.thanks\":[\"That's all!\"]}")
        assertTrue(Talking.isThanks("that's all", t.thanks))
    }

    @Test
    fun `the quiet that ends a talk is the tuned one`() {
        assertFalse(Talking.quietTooLong(0, 25_000, 30_000))
        assertTrue(Talking.quietTooLong(0, 25_000))
    }
}
