package com.jbrain.app

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Picks tracking up again after a restart or an update of the app, which both end the service. */
class LocationBoot : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action in setOf(Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED)) {
            LocationService.start(context, fromForeground = false)
        }
    }
}
