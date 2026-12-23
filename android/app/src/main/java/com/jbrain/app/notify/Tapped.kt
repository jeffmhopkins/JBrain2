package com.jbrain.app.notify

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.PowerManager
import android.provider.Settings
import androidx.core.content.edit

/** The app's side of a notification: where a tap was meant to go, and what signing in starts. */
object Tapped {
    // The box's tap-target grammar (backend notify/channels.py `_OPEN`); anything else is dropped
    // rather than handed to the page.
    private val TARGET = Regex(
        "chat:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}" +
            "|task:[A-Za-z0-9-]{1,64}" +
            "|camera:[0-9a-f]{12}(:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?" +
            "|screen:(cameras|growbot|jmolt|ops)",
    )

    @Volatile private var held: String? = null

    /** Set only from inside the app ([Opened]), never from an intent's extra. */
    fun hold(target: String?) {
        held = target?.takeIf(::allowed)
    }

    /** The target a tap left, once. */
    fun take(): String? = held.also { held = null }

    fun allowed(target: String) = TARGET.matches(target)

    /** Once the box has let this phone in: listen for its notifications, and ask once to be
     * spared battery saving, which would otherwise cut the line while the phone sleeps. */
    fun signedIn(activity: Activity) {
        NotifyService.start(activity, "signed_in")
        askBatteryOnce(activity)
    }

    @SuppressLint("BatteryLife") // the one way a self-hosted server's alerts reach a sleeping phone
    /** Whether it asked. */
    private fun askBatteryOnce(activity: Activity): Boolean {
        val prefs = activity.getSharedPreferences("notify", Context.MODE_PRIVATE)
        if (prefs.getBoolean("asked_battery", false)) return false
        val power = activity.getSystemService(PowerManager::class.java)
        if (power.isIgnoringBatteryOptimizations(activity.packageName)) return false
        prefs.edit { putBoolean("asked_battery", true) }
        return runCatching {
            activity.startActivity(
                Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${activity.packageName}")),
            )
        }.isSuccess
    }
}
