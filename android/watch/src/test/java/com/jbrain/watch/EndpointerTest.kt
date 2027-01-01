package com.jbrain.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.sin
import kotlin.random.Random

class EndpointerTest {
    private val random = Random(7)

    private fun hiss(level: Int = 60) = ShortArray(Endpointer.FRAME) { (random.nextInt(-level, level)).toShort() }

    private fun voice(amplitude: Double = 6000.0) =
        ShortArray(Endpointer.FRAME) { (amplitude * sin(2 * PI * 220 * it / Endpointer.RATE)).toInt().toShort() }

    private fun Endpointer.run(frames: List<ShortArray>) = frames.map(::feed)

    @Test
    fun `speech in a quiet room begins, carries its first sound, and ends after the pause`() {
        val ep = Endpointer()
        val quiet = ep.run(List(50) { hiss() })
        assertTrue(quiet.all { it is Endpointer.Out.Quiet })
        val talk = ep.run(List(50) { voice() })
        val began = talk.filterIsInstance<Endpointer.Out.Began>().single()
        // The frames that tipped it, and the quiet just before, so the first syllable is kept.
        assertTrue(began.held.size > 3)
        assertTrue(talk.drop(3).all { it is Endpointer.Out.Speech })
        val after = ep.run(List(60) { hiss() })
        val ended = after.indexOfFirst { it is Endpointer.Out.Ended }
        assertEquals(Endpointer.HOLD_FRAMES, ended)
        assertEquals(Endpointer.Out.Ended(short = false), after[ended])
        assertTrue(after.drop(ended + 1).all { it is Endpointer.Out.Quiet })
    }

    @Test
    fun `a knock is speech too short to send`() {
        val ep = Endpointer()
        ep.run(List(50) { hiss() })
        ep.run(List(4) { voice() })
        val ended = ep.run(List(45) { hiss() }).filterIsInstance<Endpointer.Out.Ended>().single()
        assertTrue(ended.short)
    }

    @Test
    fun `a steady noise is learned as the room, not taken for speech`() {
        val ep = Endpointer()
        // A fan: louder than hiss, steady. After a while it is the room.
        ep.run(List(400) { hiss(900) })
        assertTrue(ep.run(List(100) { hiss(900) }).all { it is Endpointer.Out.Quiet })
        assertTrue(ep.run(List(10) { voice(9000.0) }).any { it is Endpointer.Out.Began })
    }

    @Test
    fun `a minute of speech is cut before the box would refuse it`() {
        val ep = Endpointer(maxFrames = 100)
        ep.run(List(20) { hiss() })
        val out = ep.run(List(150) { voice() })
        assertEquals(1, out.count { it is Endpointer.Out.Ended })
        assertFalse((out.first { it is Endpointer.Out.Ended } as Endpointer.Out.Ended).short)
    }

    @Test
    fun `the meter follows the voice`() {
        val ep = Endpointer()
        ep.run(List(30) { hiss() })
        assertTrue(ep.level < 0.1f)
        ep.feed(voice())
        assertTrue(ep.level > 0.5f)
    }

    @Test
    fun `a sentence said softly, at arm's length, is heard whole`() {
        val ep = Endpointer()
        ep.run(List(50) { hiss() })
        // About 250 RMS, dipping to 140 between syllables: under the old single bar of 400, never heard.
        val sentence = List(60) { if (it % 4 == 3) voice(200.0) else voice(350.0) }
        val out = ep.run(sentence + List(45) { hiss() })
        assertEquals(1, out.count { it is Endpointer.Out.Began })
        // The soft dips stay inside it: one utterance, long enough to send.
        assertEquals(listOf(Endpointer.Out.Ended(short = false)), out.filterIsInstance<Endpointer.Out.Ended>())
    }

    @Test
    fun `the report counts what began and what was dropped`() {
        val ep = Endpointer()
        ep.run(List(50) { hiss() })
        ep.run(List(4) { voice() } + List(45) { hiss() })
        ep.run(List(30) { voice() } + List(45) { hiss() })
        assertEquals(2, ep.began)
        assertEquals(1, ep.shorts)
        assertTrue(ep.peak > 3000 && ep.voicedMean > 3000)
        assertTrue(ep.roomLevel < 100 && ep.beginBar >= 150)
    }

    @Test
    fun `a room that gets louder mid-sentence ends it, rather than holding it for a minute`() {
        val ep = Endpointer()
        ep.run(List(50) { hiss() })
        ep.run(List(20) { voice() })
        // A fan between the two bars: never silence, never a syllable.
        val fan = ep.run(List(150) { voice(180.0) })
        assertEquals(1, fan.count { it is Endpointer.Out.Ended })
    }

    /** A mic like the watch's own: about [room] RMS with nobody speaking. */
    private fun room(room: Int = 155) = hiss((room * 1.73).toInt())

    private fun over(room: ShortArray, voice: ShortArray) = ShortArray(Endpointer.FRAME) { (room[it] + voice[it]).toShort() }

    // Version 181 on the owner's wrist, 2026-12-24: the room read 150 to 160, the bar to begin sat at
    // 500, and his voice at arm's length (200 to 500) never began anything.
    @Test
    fun `a voice at arm's length over the watch's own noisy mic is heard`() {
        val ep = Endpointer()
        ep.run(List(100) { room() })
        assertTrue(ep.roomLevel in 100.0..200.0)
        // About 420 RMS, the mean of what the box logged when it did hear him.
        val out = ep.run(List(60) { over(room(), voice(600.0)) } + List(60) { room() })
        assertEquals(1, out.count { it is Endpointer.Out.Began })
        assertEquals(listOf(Endpointer.Out.Ended(short = false)), out.filterIsInstance<Endpointer.Out.Ended>())
    }

    @Test
    fun `the noisy mic alone never begins anything`() {
        val ep = Endpointer()
        assertTrue(ep.run(List(1500) { room() }).all { it is Endpointer.Out.Quiet })
    }

    // What made the bar climb over him: a voice under the bar was learned as the room within a second.
    @Test
    fun `a voice too soft to begin does not teach the room to be louder`() {
        val ep = Endpointer()
        ep.run(List(100) { room() })
        val before = ep.beginBar
        ep.run(List(150) { over(room(), voice(250.0)) })
        assertTrue(ep.beginBar < before * 1.7)
        assertTrue(ep.run(List(20) { over(room(), voice(900.0)) }).any { it is Endpointer.Out.Began })
    }

    @Test
    fun `the first sound of a voice is known at once, before anything has begun`() {
        val ep = Endpointer()
        ep.run(List(50) { room() })
        assertFalse(ep.voiceNow)
        assertTrue(ep.feed(over(room(), voice(700.0))) is Endpointer.Out.Quiet)
        assertTrue(ep.voiceNow)
        ep.feed(room())
        assertFalse(ep.voiceNow)
    }

    // GrowBot's adaptive hold: cut off mid-thought once, the next pause is waited through.
    @Test
    fun `speech again right after a pause ended it makes the next pause longer, and a clean turn eases it`() {
        val ep = Endpointer()
        ep.run(List(50) { hiss() })
        ep.run(List(30) { voice() } + List(Endpointer.HOLD_FRAMES + 1) { hiss() })
        assertEquals(Endpointer.HOLD_FRAMES, ep.holdFrames)
        ep.run(List(20) { hiss() } + List(30) { voice() })
        assertEquals(Endpointer.HOLD_FRAMES + 35, ep.holdFrames)
        // The same pause that ended the first no longer ends this.
        assertTrue(ep.run(List(Endpointer.HOLD_FRAMES + 10) { hiss() }).none { it is Endpointer.Out.Ended })
        assertEquals(1, ep.run(List(40) { hiss() }).count { it is Endpointer.Out.Ended })
        ep.run(List(300) { hiss() } + List(30) { voice() })
        assertEquals(Endpointer.HOLD_FRAMES + 18, ep.holdFrames)
    }

    @Test
    fun `after jerv has spoken, what is said next is not a quick restart`() {
        val ep = Endpointer()
        ep.run(List(50) { hiss() })
        ep.run(List(30) { voice() } + List(Endpointer.HOLD_FRAMES + 1) { hiss() })
        ep.reset()
        ep.run(List(5) { hiss() } + List(30) { voice() })
        assertEquals(Endpointer.HOLD_FRAMES, ep.holdFrames)
    }

    // In a talk every answered turn goes through reset: the longer hold must not stay for good.
    @Test
    fun `a hold grown by a cut-off thought eases again once turns are answered`() {
        val ep = Endpointer()
        ep.run(List(50) { hiss() })
        ep.run(List(30) { voice() } + List(Endpointer.HOLD_FRAMES + 1) { hiss() })
        ep.run(List(10) { hiss() } + List(30) { voice() } + List(Endpointer.HOLD_MAX_FRAMES) { hiss() })
        assertEquals(Endpointer.HOLD_FRAMES + 35, ep.holdFrames)
        ep.reset()
        assertEquals(Endpointer.HOLD_FRAMES + 18, ep.holdFrames)
        ep.run(List(30) { voice() } + List(Endpointer.HOLD_MAX_FRAMES) { hiss() })
        ep.reset()
        ep.run(List(30) { voice() } + List(Endpointer.HOLD_MAX_FRAMES) { hiss() })
        ep.reset()
        assertEquals(Endpointer.HOLD_FRAMES, ep.holdFrames)
    }

    // 2027-01-01: a fan or the AC made the watch go in and out unless he cupped it; the bars, a
    // fixed multiple of the room, sat right at his voice at arm's length.
    @Test
    fun `a voice at arm's length over a fan is heard whole, and the fan alone never begins`() {
        val fan = { room(320) }
        val ep = Endpointer()
        assertTrue(ep.run(List(1500) { fan() }).all { it is Endpointer.Out.Quiet })
        // His arm's-length voice (~420 RMS) over the fan: about 1.6 times the room, under Medium's
        // full multiple of 2.
        // Three seconds of syllables with the short dips between them that speech has.
        val said = List(150) { if (it % 13 < 10) over(fan(), voice(600.0)) else fan() }
        val out = ep.run(said + List(80) { fan() })
        assertEquals(1, out.count { it is Endpointer.Out.Began })
        assertEquals(listOf(Endpointer.Out.Ended(short = false)), out.filterIsInstance<Endpointer.Out.Ended>())
        assertTrue(out.indexOfFirst { it is Endpointer.Out.Ended } >= 150)
    }

    @Test
    fun `the bars over a loud room ease, and never tighten past the mic setting's own`() {
        fun bar(mic: WatchSettings.Mic): Double {
            val ep = Endpointer(mic = mic.levels)
            ep.run(List(300) { room(320) })
            return ep.beginBar / ep.roomLevel
        }
        // Low stays the strictest; Medium and High meet at the least over a room this loud.
        assertTrue(bar(WatchSettings.Mic.LOW) > bar(WatchSettings.Mic.MEDIUM) + 0.3)
        assertTrue(bar(WatchSettings.Mic.MEDIUM) >= bar(WatchSettings.Mic.HIGH) - 1e-9)
        WatchSettings.Mic.entries.forEach { assertTrue("$it", bar(it) <= it.begin + 1e-9) }
        // A bar already under the least (a tuned one) is left where it was.
        val tuned = WatchSettings.Levels(1.2, 1.1, 100.0, 80.0, 2)
        val ep = Endpointer(mic = tuned)
        ep.run(List(300) { room(320) })
        assertEquals(1.2, ep.beginBar / ep.roomLevel, 1e-9)
    }

    // The owner's Low, Medium and High: Low is the watch up to version 181, which wanted the wrist
    // at his face; each step up hears him from further off, and none begins on the room alone.
    @Test
    fun `each mic setting hears a softer voice than the one below, and none hears the room`() {
        fun hears(mic: WatchSettings.Mic, amplitude: Double): Boolean {
            val ep = Endpointer(mic = mic.levels)
            ep.run(List(100) { room() })
            return ep.run(List(40) { over(room(), voice(amplitude)) }).any { it is Endpointer.Out.Began }
        }
        assertFalse(hears(WatchSettings.Mic.LOW, 600.0))
        assertTrue(hears(WatchSettings.Mic.MEDIUM, 600.0))
        assertFalse(hears(WatchSettings.Mic.MEDIUM, 380.0))
        assertTrue(hears(WatchSettings.Mic.HIGH, 380.0))
        assertTrue(hears(WatchSettings.Mic.LOW, 1200.0))
        WatchSettings.Mic.entries.forEach { mic ->
            assertTrue(Endpointer(mic = mic.levels).run(List(1500) { room() }).all { it is Endpointer.Out.Quiet })
        }
    }

    @Test
    fun `the mic setting steps like the volume and stops at its ends`() {
        assertEquals(WatchSettings.Mic.MEDIUM, WatchSettings.Mic.of(null))
        assertEquals(WatchSettings.Mic.HIGH, WatchSettings.Mic.MEDIUM.step(up = true))
        assertEquals(WatchSettings.Mic.HIGH, WatchSettings.Mic.HIGH.step(up = true))
        assertEquals(WatchSettings.Mic.LOW, WatchSettings.Mic.LOW.step(up = false))
    }
}
