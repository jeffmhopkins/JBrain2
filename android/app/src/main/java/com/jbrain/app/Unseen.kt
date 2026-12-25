package com.jbrain.app

import android.app.Activity
import android.app.Application
import android.os.Bundle
import android.view.View

/** Keeps every screen of this app away from the phone's autofill service (Google's, as set up) and
 * its content capture (Android System Intelligence), which are otherwise handed the screen's
 * fields, their text included: the box's pages are notes, chats and health, and the owner's rule is
 * that none of it goes to anyone but their own box. Set on each window's root, so the WebView and
 * every native field under it are left out too. No screen here needs autofill: the app signs in by
 * its paired device key, never a typed password; the only password fields are Wi-Fi ones (a sensor's,
 * GrowBot's), which a password manager doesn't fill. */
object Unseen : Application.ActivityLifecycleCallbacks {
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
