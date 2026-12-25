package com.jbrain.app.assist

import android.service.voice.VoiceInteractionService
import java.lang.ref.WeakReference

/** What makes the app eligible as the phone's digital assistant (Settings → Apps → Default apps);
 * the work is in [AssistSession]. It is also where the sheet asks for the screen from: the
 * snipsearch project got its screenshot on Android 17 through the service's own [showSession]. */
class AssistService : VoiceInteractionService() {
    override fun onReady() {
        super.onReady()
        running = WeakReference(this)
    }

    override fun onShutdown() {
        if (running?.get() === this) running = null
        super.onShutdown()
    }

    companion object {
        @Volatile var running: WeakReference<AssistService>? = null
            private set
    }
}
