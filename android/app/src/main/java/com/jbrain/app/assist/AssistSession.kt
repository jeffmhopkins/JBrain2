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
    // This hold asked Android for the screen again, and was hidden before the answer came.
    private var askedAgain = false
    private var hiddenSince = false
    private val giveUp = Runnable {
        AssistShot.miss("late")
        open()
    }
    private val trail get() = com.jbrain.app.Trail.of(context)

    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        val again = args?.getBoolean(AGAIN) == true
        // Closed while it asked: the answer to the ask doesn't bring back what the owner dismissed.
        if (again && hiddenSince) return hide()
        if (!again) AssistShot.clear()
        askedAgain = again
        hiddenSince = false
        waiting = true
        val offered = showFlags and SHOW_WITH_SCREENSHOT != 0
        trail.note("assist.show", "screenshot" to offered, "flags" to showFlags, "again" to again)
        if (!offered) {
            // The Pixel's power button opens the session with only its source flag, so Android never
            // takes the screen, though "Use screen and app data" is on. A show the session asks for
            // itself carries what it asks: once per hold, ask again for the screen. The owner's
            // switch still decides; with it off the screen stays the phone's.
            if (!again) {
                val more = Bundle(args ?: Bundle()).apply { putBoolean(AGAIN, true) }
                // Should the second show never come, the sheet still opens.
                main.removeCallbacks(giveUp)
                main.postDelayed(giveUp, WAIT_MS * 2)
                return show(more, showFlags or SHOW_WITH_ASSIST or SHOW_WITH_SCREENSHOT)
            }
            // The switch is off, or this is the lock screen: none is coming.
            AssistShot.miss("off")
            return open()
        }
        main.removeCallbacks(giveUp)
        main.postDelayed(giveUp, WAIT_MS)
    }

    override fun onHandleScreenshot(screenshot: Bitmap?) {
        // Only that one came, never what it shows.
        trail.note("assist.shot", "got" to (screenshot != null), "late" to !waiting)
        if (!waiting) return
        // Asked again, Android answers an off switch with no picture rather than no flag.
        if (screenshot != null) AssistShot.hold(screenshot) else AssistShot.miss(if (askedAgain) "off" else "none")
        open()
    }

    override fun onHide() {
        main.removeCallbacks(giveUp)
        if (waiting) hiddenSince = true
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

        // Marks the show the session asked for itself.
        const val AGAIN = "jbrain.assist.again"
    }
}
