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
        assertEquals(39, ended)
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
        assertTrue(ep.peak > 4000 && ep.voicedMean > 4000)
        assertTrue(ep.roomLevel < 100 && ep.beginBar >= 180)
    }

    @Test
    fun `a room that gets louder mid-sentence ends it, rather than holding it for a minute`() {
        val ep = Endpointer()
        ep.run(List(50) { hiss() })
        ep.run(List(20) { voice() })
        // A fan between the two bars: never silence, never a syllable.
        val fan = ep.run(List(150) { voice(250.0) })
        assertEquals(1, fan.count { it is Endpointer.Out.Ended })
    }
}
