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
}
