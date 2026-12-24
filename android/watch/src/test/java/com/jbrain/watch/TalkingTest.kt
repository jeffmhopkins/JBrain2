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

    @Test
    fun `auto listen goes again after quiet while the screen is open, and rests after idle talks`() {
        assertTrue(Talking.listenAgain("quiet", heardAny = true, idleInARow = 9, onScreen = true))
        assertTrue(Talking.listenAgain("quiet", heardAny = false, idleInARow = 2, onScreen = true))
        assertFalse(Talking.listenAgain("quiet", heardAny = false, idleInARow = Talking.RELISTENS_IDLE, onScreen = true))
        assertFalse(Talking.listenAgain("quiet", heardAny = true, idleInARow = 0, onScreen = false))
        assertFalse(Talking.listenAgain("tap", heardAny = true, idleInARow = 0, onScreen = true))
        assertFalse(Talking.listenAgain("off wrist", heardAny = true, idleInARow = 0, onScreen = true))
    }

    @Test
    fun `a watch never seen worn in the talk is not taken off it`() {
        assertFalse(Talking.offWristEnds(seenWorn = false))
        assertTrue(Talking.offWristEnds(seenWorn = true))
    }

    @Test
    fun `a muted voice is lifted half way and any chosen level kept`() {
        assertEquals(8, Talking.audibleVolume(0, 15))
        assertEquals(null, Talking.audibleVolume(3, 15))
        assertEquals(null, Talking.audibleVolume(0, 0))
    }

    // The owner, 2026-12-24: back on the watch face "it still shows a little microphone and it still talks".
    @Test
    fun `a talk does not go on behind the watch face`() {
        val phases = TalkUi.Phase.entries
        // Left by hand, by any way out: everything stops, in every state.
        phases.filter { it != TalkUi.Phase.IDLE }.forEach { assertEquals(Talking.Leave.STOP, Talking.leave(it, screenOn = true)) }
        // A wrist dropped: the mic closes, an answer on its way is heard out and the mic stays shut.
        assertEquals(Talking.Leave.STOP, Talking.leave(TalkUi.Phase.LISTENING, screenOn = false))
        assertEquals(Talking.Leave.STOP, Talking.leave(TalkUi.Phase.OFFLINE, screenOn = false))
        assertEquals(Talking.Leave.AFTER_ANSWER, Talking.leave(TalkUi.Phase.THINKING, screenOn = false))
        assertEquals(Talking.Leave.AFTER_ANSWER, Talking.leave(TalkUi.Phase.SPEAKING, screenOn = false))
        assertEquals(Talking.Leave.NOTHING, Talking.leave(TalkUi.Phase.IDLE, screenOn = true))
        assertEquals(Talking.Leave.NOTHING, Talking.leave(TalkUi.Phase.IDLE, screenOn = false))
    }
}
