package com.jbrain.watch

import android.content.Intent
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AssistTest {
    @Test
    fun `holding the button starts a talk once JBrain is the assistant`() {
        assertTrue(Assist.talkNow(Intent.ACTION_ASSIST, isAssistant = true))
    }

    @Test
    fun `while Gemini is the assistant an open only shows the screen`() {
        // Another app reaching the exported way in, with JBrain not picked.
        assertFalse(Assist.talkNow(Intent.ACTION_ASSIST, isAssistant = false))
    }

    @Test
    fun `any other action only shows the screen`() {
        assertFalse(Assist.talkNow(null, isAssistant = true))
        assertFalse(Assist.talkNow(Intent.ACTION_MAIN, isAssistant = true))
        assertFalse(Assist.talkNow(Intent.ACTION_VOICE_COMMAND, isAssistant = true))
    }
}
