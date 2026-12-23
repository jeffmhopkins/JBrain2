package com.jbrain.app.alarms

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.jbrain.app.R
import com.jbrain.app.notify.Channels
import java.time.Instant

/** A running timer as a quiet note counting down, with Cancel, the way the Clock app shows one. */
object Timers {
    private const val NOTE_ID = 300
    private const val CANCEL = "com.jbrain.app.TIMER_CANCEL"

    fun show(context: Context, timers: List<Alarm>, now: Instant = Instant.now()) {
        val manager = context.getSystemService(NotificationManager::class.java)
        // An ended one counts down no more; its ring, or its miss, says the rest.
        val running = timers.filter { it.fireAt != null && it.fireAt > now }
        val keep = running.map { "timer:${it.id}" }.toSet()
        manager.activeNotifications.filter { it.id == NOTE_ID && it.tag !in keep }.forEach { manager.cancel(it.tag, it.id) }
        for (timer in running) {
            val end = timer.fireAt ?: continue
            val cancel = PendingIntent.getBroadcast(
                context,
                0,
                Intent(context, Cancel::class.java).setAction(CANCEL).setIdentifier("cancel:${timer.id}")
                    .putExtra(RingReceiver.EXTRA_ID, timer.id),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            val note = Notification.Builder(context, Channels.TIMERS)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(timer.label.ifEmpty { context.getString(R.string.timer) })
                .setWhen(end.toEpochMilli())
                .setUsesChronometer(true)
                .setChronometerCountDown(true)
                .setShowWhen(true)
                .setOngoing(true)
                .setCategory(Notification.CATEGORY_STOPWATCH)
                .setContentIntent(Channels.tap(context, "screen:alarms", 0, "alarms"))
                .addAction(Notification.Action.Builder(null, context.getString(R.string.cancel), cancel).build())
                .build()
            manager.notify("timer:${timer.id}", NOTE_ID, note)
        }
    }

    /** Cancel asks the box, which syncs back; offline, the timer still rings. */
    class Cancel : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != CANCEL) return
            val id = intent.getStringExtra(RingReceiver.EXTRA_ID) ?: return
            Alarms.of(context).cancelTimer(id)
        }
    }
}
