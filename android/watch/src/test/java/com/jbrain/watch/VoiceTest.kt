package com.jbrain.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceTest {
    @Test
    fun `a cut fades down to silence in even steps`() {
        val gains = Voice.fade()
        assertEquals(Voice.FADE_STEPS, gains.size)
        assertEquals(0f, gains.last())
        assertTrue(gains.first() < 1f)
        assertTrue(gains.zipWithNext().all { (a, b) -> b < a })
    }

    @Test
    fun `the fade is too short to make a cut feel slow`() {
        assertTrue(Voice.FADE_MS in 10L..50L)
    }
}
