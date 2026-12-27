package com.jbrain.app.dictate

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class RescueTest {
    private fun frame(level: Float) = FloatArray(Ear.FRAME) { if (it % 2 == 0) level else -level }

    private fun bytes(n: Int) = ByteArray(Ear.FRAME * 2) { n.toByte() }

    private val nowhere = object : Ear.Live {
        override fun began() = Unit
        override fun audio(pcm: ByteArray) = Unit
        override fun ended(kept: Boolean) = Unit
    }

    @Test
    fun speechTheGateKeptNothingOfIsSentWhole() {
        val rescue = Rescue()
        repeat(40) { rescue.frame(bytes(it), frame(0.05f)) }
        assertEquals(800, rescue.loudMs)
        assertTrue(rescue.needed)
        assertEquals(40 * Ear.FRAME * 2, rescue.pcm().size)
    }

    @Test
    fun aKeptPhraseNeedsNoRescue() {
        val rescue = Rescue()
        val live = rescue.counting(nowhere)
        repeat(40) { rescue.frame(bytes(it), frame(0.05f)) }
        live.began()
        live.ended(false)
        assertTrue(rescue.needed)
        live.began()
        live.ended(true)
        assertEquals(2, rescue.begun)
        assertEquals(1, rescue.kept)
        assertFalse(rescue.needed)
    }

    @Test
    fun aQuietRoomIsNotSpeech() {
        val rescue = Rescue()
        repeat(200) { rescue.frame(bytes(it), frame(0.002f)) }
        assertEquals(0, rescue.loudMs)
        assertFalse(rescue.needed)
    }

    @Test
    fun silenceBeforeTheFirstSoundIsLeftOut() {
        val rescue = Rescue()
        repeat(100) { rescue.frame(bytes(1), frame(0f)) }
        repeat(40) { rescue.frame(bytes(2), frame(0.05f)) }
        val pcm = rescue.pcm()
        val lead = (Ear.PREROLL_MS / 20).toInt()
        assertEquals((lead + 40) * Ear.FRAME * 2, pcm.size)
        assertEquals(1.toByte(), pcm[0])
        assertEquals(2.toByte(), pcm[lead * Ear.FRAME * 2])
    }

    @Test
    fun theCapIsOneBoxPhrase() {
        assertEquals(Ear.MAX_PHRASE_MS * 32, Rescue.MAX_BYTES.toLong())
    }

    @Test
    fun aLongListeningKeepsOnlyTheCap() {
        val rescue = Rescue(maxBytes = Ear.FRAME * 2 * 3)
        repeat(10) { rescue.frame(bytes(it), frame(0.05f)) }
        val pcm = rescue.pcm()
        assertEquals(Ear.FRAME * 2 * 3, pcm.size)
        assertArrayEquals(bytes(2), pcm.copyOfRange(Ear.FRAME * 4, Ear.FRAME * 6))
    }
}
