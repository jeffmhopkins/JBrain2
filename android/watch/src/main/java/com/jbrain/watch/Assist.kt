package com.jbrain.watch

import android.content.Intent

/** Whether an open of [AssistActivity] starts a talk: only the assistant action, and only while the
 * owner has picked JBrain as the watch's digital assistant, so an app on the watch cannot open the
 * mic that way while Gemini is still the pick. Once JBrain is, the role says what the owner chose,
 * not who sent the open: an app already in the foreground can open the talk as the button would,
 * as it can open Gemini listening. It shows, on screen and in the mic notification, and what is heard
 * goes only to the owner's box. The way to tell a real press is a VoiceInteractionService, which only
 * the system binds. Pure, so JVM-unit-tested. */
object Assist {
    fun talkNow(action: String?, isAssistant: Boolean): Boolean = isAssistant && action == Intent.ACTION_ASSIST
}
