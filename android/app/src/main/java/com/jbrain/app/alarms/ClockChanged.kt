package com.jbrain.app.alarms

import android.app.AlarmManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** What the system forgets or gets wrong on its own: every armed alarm after a restart or an
 * update, and their instants after the clock or the time zone moves. Re-armed from the phone's
 * own book, so a morning alarm stands even with the box out of reach. */
class ClockChanged : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action !in REARM) return
        val alarms = Alarms.of(context)
        val done = goAsync()
        // Arming is local and quick; the box can wait for the sync queue, off this broadcast's
        // few seconds. Before the first unlock the box's key is out of reach: arm only.
        Thread {
            try {
                runCatching { alarms.arm() }
            } finally {
                done.finish()
            }
            if (intent.action != Intent.ACTION_LOCKED_BOOT_COMPLETED) alarms.syncSoon()
        }.start()
    }

    private companion object {
        val REARM = setOf(
            Intent.ACTION_LOCKED_BOOT_COMPLETED,
            Intent.ACTION_BOOT_COMPLETED,
            Intent.ACTION_MY_PACKAGE_REPLACED,
            Intent.ACTION_TIME_CHANGED,
            Intent.ACTION_TIMEZONE_CHANGED,
            AlarmManager.ACTION_SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED,
        )
    }
}
