package com.jbrain.app.alarms

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** The system's call at an alarm's time (armed by [Alarms.arm]): hands it to [RingService]. */
class RingReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION) return
        val id = intent.getStringExtra(EXTRA_ID) ?: return
        RingService.ring(context, id, intent.getLongExtra(EXTRA_AT, System.currentTimeMillis()))
    }

    companion object {
        const val ACTION = "com.jbrain.app.RING"
        const val EXTRA_ID = "id"
        const val EXTRA_AT = "at"
    }
}
