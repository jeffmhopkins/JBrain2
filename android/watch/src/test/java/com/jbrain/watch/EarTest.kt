package com.jbrain.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class EarTest {
    private val frame = shortArrayOf(1)
    private fun drain(u: Utterance): Int {
        val read = u.reader()
        return generateSequence { read() }.count()
    }

    @Test
    fun `the end of what was said mutes the mic until that turn is over`() {
        val ear = Ear()
        val said = ear.began(listOf(frame))
        ear.speech(frame)
        assertTrue(ear.ended(short = false))
        assertTrue(ear.muted)
        assertTrue(ear.turnOver(said))
        assertFalse(ear.muted)
        assertTrue(ear.takeFresh())
        assertFalse(ear.takeFresh())
    }

    @Test
    fun `a cough's turn ending late never unmutes or resets the real question`() {
        val ear = Ear()
        val cough = ear.began(listOf(frame))
        assertFalse(ear.ended(short = true))
        assertTrue(cough.isDropped)
        val question = ear.began(listOf(frame))
        // The cough's turn was still dialing; its end must leave the question alone.
        assertFalse(ear.turnOver(cough))
        assertFalse(ear.takeFresh())
        ear.speech(frame)
        assertTrue(ear.ended(short = false))
        assertFalse(question.isDropped)
        assertTrue(ear.muted)
        assertFalse(ear.turnOver(cough))
        assertTrue(ear.muted)
        assertTrue(ear.turnOver(question))
        assertFalse(ear.muted)
    }

    @Test
    fun `the question is finished, so its turn reads it all and stops waiting`() {
        val ear = Ear()
        ear.began(listOf(frame))
        ear.ended(short = true)
        val question = ear.began(listOf(frame, frame))
        ear.speech(frame)
        ear.ended(short = false)
        org.junit.Assert.assertEquals(3, drain(question))
    }

    @Test
    fun `a turn already over when the speech ends leaves the mic open`() {
        val ear = Ear()
        val said = ear.began(listOf(frame))
        assertFalse(ear.turnOver(said))
        assertFalse(ear.ended(short = false))
        assertFalse(ear.muted)
    }

    @Test
    fun `new speech drops one still open, so no turn waits on it`() {
        val ear = Ear()
        val first = ear.began(listOf(frame))
        val second = ear.began(listOf(frame))
        assertTrue(first.isDropped)
        assertFalse(second.isDropped)
    }

    @Test
    fun `starting afresh drops speech half held`() {
        val ear = Ear()
        val said = ear.began(listOf(frame))
        ear.ended(short = false)
        ear.turnOver(said)
        // Only reachable if a frame slipped through; the reset must not strand it.
        val half = ear.began(listOf(frame))
        assertTrue(ear.takeFresh())
        assertTrue(half.isDropped)
        ear.speech(frame)
        assertFalse(ear.ended(short = false))
    }

    @Test
    fun `the talk's end drops what is being said and what is being answered`() {
        val ear = Ear()
        val answered = ear.began(listOf(frame))
        ear.ended(short = false)
        ear.close()
        assertTrue(answered.isDropped)
        val after = Ear().apply { close() }.began(listOf(frame))
        assertTrue(after.isDropped)
        assertNull(after.reader()())
    }

    @Test
    fun `speech still open when the talk ends stops its reader`() {
        val ear = Ear()
        val open = ear.began(listOf(frame))
        val read = open.reader()
        read()
        ear.close()
        assertNull(read())
    }

    @Test
    fun `more said before the answer gives the mic back and asks the whole of it`() {
        val ear = Ear()
        val first = ear.began(listOf(ShortArray(2) { 1 }))
        ear.speech(ShortArray(2) { 2 })
        assertTrue(ear.ended(short = false))
        val (was, next) = ear.more(listOf(ShortArray(2) { 3 }))!!
        assertTrue(was === first)
        assertFalse(ear.muted)
        assertTrue(ear.hearing)
        assertEquals(3, ear.heardFrames)
        // The turn it replaced ends without touching the mic.
        assertFalse(ear.turnOver(first))
        assertTrue(ear.hearing)
        assertTrue(ear.ended(short = false))
        val read = next.reader()
        assertEquals(listOf<Byte>(1, 2, 3), List(3) { read()!![0] })
        assertNull(read())
        assertTrue(ear.turnOver(next))
    }

    @Test
    fun `there is nothing to add to with no turn holding the mic`() {
        assertNull(Ear().more(emptyList()))
    }
}
