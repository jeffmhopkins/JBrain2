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
    private val giveUp = Runnable {
        AssistShot.miss("late")
        open()
    }
    private val trail get() = com.jbrain.app.Trail.of(context)

    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        AssistShot.clear()
        waiting = true
        val offered = showFlags and SHOW_WITH_SCREENSHOT != 0
        trail.note("assist.show", "screenshot" to offered, "flags" to showFlags)
        // With the switch that shares the screen off, or on the lock screen, none is coming.
        if (!offered) {
            AssistShot.miss("off")
            return open()
        }
        main.postDelayed(giveUp, WAIT_MS)
    }

    override fun onHandleScreenshot(screenshot: Bitmap?) {
        // Only that one came, never what it shows.
        trail.note("assist.shot", "got" to (screenshot != null), "late" to !waiting)
        if (!waiting) return
        if (screenshot != null) AssistShot.hold(screenshot) else AssistShot.miss("none")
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
        trail.shipSoon()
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
