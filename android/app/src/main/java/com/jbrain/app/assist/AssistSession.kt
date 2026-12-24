package com.jbrain.app.assist

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.service.voice.VoiceInteractionSession

/** One hold of the power button (or the corner swipe): takes the screen Android hands over, then
 * gives way to [AssistActivity], which is the app's own WebView and so can reach the box. The
 * session's own window draws nothing. */
class AssistSession(context: Context) : VoiceInteractionSession(context) {
    private val main = Handler(Looper.getMainLooper())
    private var waiting = false
    private val giveUp = Runnable { open() }

    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        AssistShot.clear()
        waiting = true
        // Without the owner's "Use screenshot" setting, or on the lock screen, none is coming.
        if (showFlags and SHOW_WITH_SCREENSHOT == 0) return open()
        main.postDelayed(giveUp, WAIT_MS)
    }

    override fun onHandleScreenshot(screenshot: Bitmap?) {
        if (!waiting) return
        screenshot?.let(AssistShot::hold)
        open()
    }

    override fun onHide() {
        main.removeCallbacks(giveUp)
        waiting = false
        super.onHide()
    }

    private fun open() {
        if (!waiting) return
        waiting = false
        main.removeCallbacks(giveUp)
        // A second hold while a sheet is up replaces it rather than stacking another under it.
        startAssistantActivity(
            Intent(context, AssistActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK),
        )
        hide()
    }

    private companion object {
        // Usually a few hundred ms; past this the sheet opens without the screen rather than lag.
        const val WAIT_MS = 1_200L
    }
}
