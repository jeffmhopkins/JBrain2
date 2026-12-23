package com.jbrain.app.alarms

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import java.time.Instant

/** The system's call at an alarm's time (armed by [Alarms.arm]): an alarm goes to [RingService],
 * a timer to its pop-up. */
class RingReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ACTION) return
        val id = intent.getStringExtra(EXTRA_ID) ?: return
        val at = intent.getLongExtra(EXTRA_AT, System.currentTimeMillis())
        val alarms = Alarms.of(context)
        val alarm = alarms.book.get(id)
        if (alarm != null && !alarm.rings) return alarms.timerDone(alarm, Instant.ofEpochMilli(at))
        RingService.ring(context, id, at)
    }

    companion object {
        const val ACTION = "com.jbrain.app.RING"
        const val EXTRA_ID = "id"
        const val EXTRA_AT = "at"
    }
}
