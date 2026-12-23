package com.jbrain.app.alarms

import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import com.jbrain.app.R
import com.jbrain.app.notify.Channels
import com.jbrain.app.notify.Tapped
import java.text.DateFormat
import java.time.Instant
import java.util.Date

/** A finished timer: one pop-up with the phone's notification sound, no ring screen and nothing
 * to stop. A tap opens the chat that set it, or the Alarms screen for one set there. */
object TimerDone {
    private const val NOTE_ID = 403

    fun post(context: Context, timer: Alarm, at: Instant) {
        Channels.create(context)
        val done = context.getString(R.string.timer_done_at, DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(at.toEpochMilli())))
        val open = timer.sessionId?.let { "chat:$it" } ?: Tapped.ALARMS
        context.getSystemService(NotificationManager::class.java).notify(
            "done:${timer.id}",
            NOTE_ID,
            Notification.Builder(context, Channels.TIMER_DONE)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(timer.label.ifEmpty { context.getString(R.string.times_up) })
                .setContentText(if (timer.label.isEmpty()) done else context.getString(R.string.times_up) + " · " + done)
                .setWhen(at.toEpochMilli())
                .setShowWhen(true)
                .setCategory(Notification.CATEGORY_REMINDER)
                .setAutoCancel(true)
                .setContentIntent(Channels.tap(context, if (Tapped.allowed(open)) open else Tapped.ALARMS, 0, "done:${timer.id}"))
                .build(),
        )
    }
}
