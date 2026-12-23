package com.jbrain.app.notify

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class OnScreenTest {
    @Test
    fun onlyTheAnswersGoQuietWhileTheAppShows() {
        assertTrue(OnScreen.quiet(Channels.REPLIES, showing = true))
        assertFalse(OnScreen.quiet(Channels.REPLIES, showing = false))
        for (loud in listOf(Channels.REMINDERS, Channels.NEEDS_YOU, Channels.CAMERA, Channels.HEALTH)) {
            assertFalse(loud, OnScreen.quiet(loud, showing = true))
        }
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
