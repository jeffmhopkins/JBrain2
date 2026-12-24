package com.jbrain.watch

import android.content.Intent

/** Whether a press of the watch's assistant button starts a talk. The way in is exported, as the
 * system's assistant picker requires, so any app could open it too: only while the owner has picked
 * JBrain as the watch's digital assistant is an open taken as the button, and Recents replaying an
 * old one is not a press either. Anything else opens the screen as the launcher does, mic shut
 * ([Launch]). Pure, so JVM-unit-tested. */
object Assist {
    /** The actions the system's assistant button is known to send: the hold of the side button sends
     * the first, and Wear OS builds have sent the other two for the same gesture. */
    val ACTIONS = setOf(Intent.ACTION_ASSIST, Intent.ACTION_VOICE_COMMAND, "android.intent.action.VOICE_ASSIST")

    fun talkNow(action: String?, fromHistory: Boolean, isAssistant: Boolean): Boolean =
        isAssistant && !fromHistory && action in ACTIONS
}
