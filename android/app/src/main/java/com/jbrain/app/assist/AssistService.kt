package com.jbrain.app.assist

import android.service.voice.VoiceInteractionService

/** What makes the app eligible as the phone's digital assistant (Settings → Apps → Default apps);
 * the work is in [AssistSession]. Held while it runs, so a session can ask for the screen again
 * through it (see [AssistSession.onShow]). */
class AssistService : VoiceInteractionService() {
    override fun onReady() {
        super.onReady()
        current = this
    }

    override fun onShutdown() {
        if (current === this) current = null
        super.onShutdown()
    }

    companion object {
        @Volatile var current: AssistService? = null
            private set
    }
}
