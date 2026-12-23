package com.jbrain.app.notify

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Listening starts again after a restart or an update, not on the owner's next open. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action in STARTS) NotifyService.start(context)
    }

    private companion object {
        val STARTS = setOf(Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED)
    }
}
