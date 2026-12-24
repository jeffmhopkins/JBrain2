package com.jbrain.watch

import android.app.Activity
import android.app.role.RoleManager
import android.content.Intent
import android.os.Bundle

/** The watch's digital assistant: holding the side button lands here, and the talk screen opens
 * listening, as a tap on the tile or complication does, whichever way Keep listening is set. A
 * trampoline with no screen of its own, so [MainActivity] stays the one screen and keeps its rules:
 * a locked watch asks to be unlocked first, and the mic closes once JBrain leaves the screen. */
class AssistActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val fromHistory = intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0
        val isAssistant = getSystemService(RoleManager::class.java)?.isRoleHeld(RoleManager.ROLE_ASSISTANT) == true
        val open = Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        if (Assist.talkNow(intent.action, fromHistory, isAssistant)) {
            open.setAction(Launch.ACTION).putExtra(Launch.EXTRA, WatchBox.of(this).launchToken)
        }
        startActivity(open)
        finish()
    }
}
