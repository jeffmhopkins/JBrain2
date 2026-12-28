package com.jbrain.app.notify

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class OnScreenTest {
    private fun note(channel: String, open: String = "") =
        Note("k", channel, "t", "b", open, "", private = false, signal = false, seq = 1, local = false, id = "")

    private val chat = "chat:00000000-0000-0000-0000-000000000001"
    private val other = "chat:00000000-0000-0000-0000-000000000002"

    @Test
    fun answersGoQuietWhileTheAppShowsAnyChatOrNone() {
        assertTrue(OnScreen.quiet(note(Channels.REPLIES, chat), showing = true, viewing = null))
        assertTrue(OnScreen.quiet(note(Channels.REPLIES, chat), showing = true, viewing = other))
        assertFalse(OnScreen.quiet(note(Channels.REPLIES, chat), showing = false, viewing = chat))
    }

    @Test
    fun aQuestionGoesQuietOnlyInItsOwnChatOnScreen() {
        val asked = note(Channels.NEEDS_YOU, chat)
        assertTrue(OnScreen.quiet(asked, showing = true, viewing = chat))
        assertFalse(OnScreen.quiet(asked, showing = true, viewing = other))
        assertFalse(OnScreen.quiet(asked, showing = true, viewing = null))
        assertFalse(OnScreen.quiet(asked, showing = false, viewing = chat))
        // A Needs you that opens no chat has no chat to be seen in.
        assertFalse(OnScreen.quiet(note(Channels.NEEDS_YOU), showing = true, viewing = null))
    }

    @Test
    fun everythingElseStillPopsUp() {
        for (loud in listOf(Channels.REMINDERS, Channels.CAMERA, Channels.HEALTH, Channels.RESULTS)) {
            assertFalse(loud, OnScreen.quiet(note(loud, chat), showing = true, viewing = chat))
        }
    }

    @Test
    fun theChatLeftOpenIsNotOnScreenUnderThePowerButtonsSheet() {
        OnScreen.viewing = chat
        OnScreen.resumed(sheet = true)
        assertTrue(OnScreen.showing)
        assertEquals(null, OnScreen.onChat)
        OnScreen.paused(sheet = true)
        OnScreen.resumed()
        assertEquals(chat, OnScreen.onChat)
        OnScreen.paused()
        assertEquals(null, OnScreen.onChat)
        OnScreen.viewing = null
    }

    @Test
    fun aPauseWithoutAResumeNeverGoesBelowHidden() {
        OnScreen.paused()
        assertFalse(OnScreen.showing)
        OnScreen.resumed()
        assertTrue(OnScreen.showing)
        OnScreen.paused()
        assertFalse(OnScreen.showing)
    }
}
