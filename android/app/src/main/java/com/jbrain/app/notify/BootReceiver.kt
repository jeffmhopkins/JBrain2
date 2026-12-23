package com.jbrain.app.notify

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.jbrain.app.LocationService

/** The app's one boot receiver: listening and location tracking start again after a restart
 * or an update, not on the owner's next open. One failing must not keep the other down. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action !in STARTS) return
        runCatching { NotifyService.start(context) }
        runCatching { LocationService.start(context, fromForeground = false) }
    }

    private companion object {
        val STARTS = setOf(Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED)
    }
}
