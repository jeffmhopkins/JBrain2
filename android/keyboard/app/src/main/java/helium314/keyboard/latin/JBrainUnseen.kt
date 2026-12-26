// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.app.Activity
import android.app.Application
import android.os.Bundle
import android.view.View

/** The keyboard's own screens and boxes (its settings, the button editor, the Ask box) kept away
 * from the phone's autofill service and content capture, which would otherwise be handed their
 * text: what the owner types into them is theirs and their box's alone. The fields of the app being
 * typed into are that app's to decide. */
object JBrainUnseen : Application.ActivityLifecycleCallbacks {
    fun keep(view: View) {
        view.importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        view.importantForContentCapture = View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS
    }

    override fun onActivityCreated(activity: Activity, saved: Bundle?) = keep(activity.window.decorView)
    override fun onActivityStarted(activity: Activity) = Unit
    override fun onActivityResumed(activity: Activity) = Unit
    override fun onActivityPaused(activity: Activity) = Unit
    override fun onActivityStopped(activity: Activity) = Unit
    override fun onActivitySaveInstanceState(activity: Activity, out: Bundle) = Unit
    override fun onActivityDestroyed(activity: Activity) = Unit
}
