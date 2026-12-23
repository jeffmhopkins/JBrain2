package com.jbrain.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TalkingTest {
    @Test
    fun `twenty seconds of quiet ends a talk`() {
        assertFalse(Talking.quietTooLong(1_000, 20_999))
        assertTrue(Talking.quietTooLong(1_000, 21_000))
    }

    @Test
    fun `the Add network screen is offered only when Wi-Fi never came`() {
        assertFalse(Talking.offerAddNetwork(0, 14_999, wifiUp = false))
        assertTrue(Talking.offerAddNetwork(0, 15_000, wifiUp = false))
        assertFalse(Talking.offerAddNetwork(0, 60_000, wifiUp = true))
    }

    @Test
    fun `thanks on its own ends the talk, a question with thanks does not`() {
        listOf("Thanks.", "thank you jerv", "Thanks so much!", "OK, that's all", "Cheers", "That's all, thanks.")
            .forEach { assertTrue(it, Talking.isThanks(it)) }
        listOf("Thanks, and what about tomorrow?", "thank you for nothing, what time is it", "", "what's the time")
            .forEach { assertFalse(it, Talking.isThanks(it)) }
    }

    @Test
    fun `the captions keep up with the voice, a whole word at a time`() {
        val text = "It is ten in the morning."
        assertEquals("", Talking.shown(text, 0))
        assertEquals("It is ten", Talking.shown(text, 300))
        assertEquals(text, Talking.shown(text, 1000))
        assertEquals(500, Talking.spokenSoFar(0, 1000, 100, 50))
        assertEquals(700, Talking.spokenSoFar(400, 1000, 100, 50))
        assertEquals(1000, Talking.spokenSoFar(400, 1000, 100, 500))
        assertEquals(1000, Talking.spokenSoFar(400, 1000, 0, 0))
    }

    @Test
    fun `the road is named for the screen`() {
        assertEquals(Talking.Road.HOME, Talking.Road.of("home", overWifi = true))
        assertEquals(Talking.Road.TUNNEL, Talking.Road.of("tunnel", overWifi = true))
        assertEquals(Talking.Road.PHONE, Talking.Road.of("tunnel", overWifi = false))
        assertEquals("Via phone", Talking.Road.PHONE.label)
    }

    @Test
    fun `the hand-off is the step jerv light passes to full jerv with`() {
        assertTrue(Talking.isHandOff("pass_to_jerv · Lisbon trip"))
        assertTrue(Talking.isHandOff("pass_to_jerv"))
        assertFalse(Talking.isHandOff("web_search · pass_to_jerv"))
    }
}
