package com.jbrain.app.assist

import android.animation.ValueAnimator
import android.os.Build
import android.os.Bundle
import androidx.lifecycle.Lifecycle
import com.jbrain.app.MainActivity

/** The sheet the power button opens over another app: [MainActivity]'s sign-in and page, showing
 * the web app's `/assist` on a see-through window.
 *
 * It comes and goes with no window animation: Android's slide moved the whole window, and with
 * it the screenshot laid exactly over the app under the glass, so the phone's screen seemed to
 * slide away. The page moves only the box. */
class AssistActivity : MainActivity() {
    override val assistant = true

    override fun onCreate(savedInstanceState: Bundle?) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            overrideActivityTransition(OVERRIDE_TRANSITION_OPEN, 0, 0)
            overrideActivityTransition(OVERRIDE_TRANSITION_CLOSE, 0, 0)
        }
        super.onCreate(savedInstanceState)
    }

    private var leaving = false

    override fun finish() {
        // Android still slid the window away on a back gesture (owner, build 305): closing the
        // sheet's task is a task transition, which the activity's own overrides don't reach. So
        // the window fades out first (owner: "fade-out upon dismissal") and goes once a frame
        // has drawn it empty; whatever animation runs then moves nothing. A stopped sheet draws
        // no frames, so it simply goes.
        // A second dismissal mid-fade waits for it; finishing now would slide what still shows.
        if (leaving) {
            if (!lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) finishNow()
            return
        }
        if (!isFinishing && lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) {
            leaving = true
            val view = window.decorView
            // The system's animator scale applies, so "Remove animations" makes this instant.
            view.animate()
                .alpha(0f)
                .setDuration(FADE_MS)
                .withEndAction { view.postOnAnimation { view.post { finishNow() } } }
            // Should no frame come, the sheet must still close.
            // Scaled like the fade, so a slowed animation scale isn't cut short.
            val fade = (FADE_MS * ValueAnimator.getDurationScale()).toLong()
            view.postDelayed({ finishNow() }, fade + LEAVE_BACKSTOP_MS)
            return
        }
        finishNow()
    }

    private fun finishNow() {
        if (isFinishing) return
        super.finish()
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            @Suppress("DEPRECATION")
            overridePendingTransition(0, 0)
        }
    }

    private companion object {
        const val FADE_MS = 180L
        const val LEAVE_BACKSTOP_MS = 150L
    }
}
