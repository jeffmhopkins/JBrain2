package com.jbrain.watch

import android.content.Intent
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AssistTest {
    @Test
    fun `holding the button starts a talk once JBrain is the assistant`() {
        for (action in Assist.ACTIONS) assertTrue(action, Assist.talkNow(action, fromHistory = false, isAssistant = true))
    }

    @Test
    fun `while Gemini is the assistant an open only shows the screen`() {
        // Another app reaching the exported way in, with JBrain not picked.
        assertFalse(Assist.talkNow(Intent.ACTION_ASSIST, fromHistory = false, isAssistant = false))
    }

    @Test
    fun `Recents replaying an old press is not a new one`() {
        assertFalse(Assist.talkNow(Intent.ACTION_ASSIST, fromHistory = true, isAssistant = true))
    }

    @Test
    fun `any other action only shows the screen`() {
        assertFalse(Assist.talkNow(null, fromHistory = false, isAssistant = true))
        assertFalse(Assist.talkNow(Intent.ACTION_MAIN, fromHistory = false, isAssistant = true))
    }
}
