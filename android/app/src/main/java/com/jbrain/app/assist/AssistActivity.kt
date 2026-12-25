package com.jbrain.app.assist

import android.os.Build
import android.os.Bundle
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

    override fun finish() {
        super.finish()
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            @Suppress("DEPRECATION")
            overridePendingTransition(0, 0)
        }
    }
}
