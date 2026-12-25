package com.jbrain.app.notify

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import com.jbrain.app.MainActivity
import com.jbrain.app.R

/** The box's notification channels (docs/archive/OWNER_NOTIFICATIONS_PLAN.md), each one the
 * owner can quiet on its own in the phone's settings, plus the quiet one the listening
 * service has to show. */
object Channels {
    const val NEEDS_YOU = "needs_you"
    const val CAMERA = "camera"
    const val REPLIES = "replies"
    const val REMINDERS = "reminders"
    const val RESULTS = "results"
    const val HEALTH = "health"
    const val LINK = "link"
    // The phone's alarm and timer channels, gone with them (2026-12): an installed app still has
    // them in its settings until they are deleted.
    private val GONE = listOf("alarms", "ringing", "timers", "timer_done")

    /** The ones a notification from the box may name; anything else lands in [RESULTS]. */
    val FROM_BOX = setOf(NEEDS_YOU, CAMERA, REPLIES, REMINDERS, RESULTS, HEALTH)

    const val ACTION_OPEN = "com.jbrain.app.OPEN"
    const val EXTRA_OPEN = "open"

    // Each notification from the box sits under its tag with this id; the link note has its own.
    private const val NOTE_ID = 100

    fun create(context: Context) {
        val all = listOf(
            Triple(NEEDS_YOU, R.string.channel_needs_you, NotificationManager.IMPORTANCE_HIGH),
            Triple(CAMERA, R.string.channel_camera, NotificationManager.IMPORTANCE_HIGH),
            Triple(REPLIES, R.string.channel_replies, NotificationManager.IMPORTANCE_HIGH),
            Triple(REMINDERS, R.string.channel_reminders, NotificationManager.IMPORTANCE_HIGH),
            Triple(RESULTS, R.string.channel_results, NotificationManager.IMPORTANCE_DEFAULT),
            Triple(HEALTH, R.string.channel_health, NotificationManager.IMPORTANCE_LOW),
            Triple(LINK, R.string.channel_link, NotificationManager.IMPORTANCE_MIN),
        )
        val manager = context.getSystemService(NotificationManager::class.java)
        GONE.forEach { runCatching { manager.deleteNotificationChannel(it) } }
        manager.createNotificationChannels(
            all.map { (id, name, importance) -> NotificationChannel(id, context.getString(name), importance) },
        )
    }

    /** What a tap opens: the app, told where to go once its page is up. */
    fun tap(context: Context, open: String, request: Int, key: String = open): PendingIntent {
        val intent = Intent(context, Opened::class.java)
            .setAction(ACTION_OPEN)
            // Each note its own PendingIntent, whatever its request code collides with.
            .setIdentifier("note:$key")
        if (open.isNotEmpty()) intent.putExtra(EXTRA_OPEN, open)
        return PendingIntent.getActivity(
            context,
            request,
            intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
    }

    fun enabled(context: Context) = context.getSystemService(NotificationManager::class.java).areNotificationsEnabled()

    /** Shows [note]; false when the phone shows nothing at all right now. A note the open app
     * keeps quiet ([OnScreen]) counts as shown, so the box marks it seen. */
    fun post(context: Context, note: Note): Boolean {
        if (OnScreen.quiet(note.channel)) return true
        if (!enabled(context)) return false
        val title = note.title.ifEmpty { context.getString(R.string.app_name) }
        val builder = Notification.Builder(context, note.channel)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setAutoCancel(true)
            // Android reads a file name like SERVICES.md as a web address (.md is a country's
            // domain) and adds an "Open link" button to Chrome. A tap opens the chat instead.
            .setAllowSystemGeneratedContextualActions(false)
            .setContentIntent(tap(context, note.open, note.tag.hashCode(), note.tag))
            .setLocalOnly(note.local)
        // A firewalled chat's replayed note comes without its words; say only that there is one.
        val body = note.body.ifEmpty { if (note.private) context.getString(R.string.private_body) else "" }
        if (body.isNotEmpty()) builder.setContentText(body).setStyle(Notification.BigTextStyle().bigText(body))
        if (note.channel == REPLIES) builder.setCategory(Notification.CATEGORY_MESSAGE)
        if (note.private) {
            // SECRET, not PRIVATE: PRIVATE still shows the words on a lock screen set to show
            // everything, which is the default. The stand-in shows instead wherever it can.
            builder.setVisibility(Notification.VISIBILITY_SECRET).setPublicVersion(
                Notification.Builder(context, note.channel)
                    .setSmallIcon(R.drawable.ic_notification)
                    .setContentTitle(context.getString(R.string.private_title))
                    .setContentText(context.getString(R.string.private_body))
                    .build(),
            )
        }
        context.getSystemService(NotificationManager::class.java).notify(note.tag, NOTE_ID, builder.build())
        return true
    }

    fun clear(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.activeNotifications.filter { it.id == NOTE_ID }.forEach { manager.cancel(it.tag, it.id) }
    }

    /** Every note this app has up, for a phone that no longer belongs to the box. */
    fun clearAll(context: Context) {
        context.getSystemService(NotificationManager::class.java).cancelAll()
    }

    fun link(context: Context): Notification =
        Notification.Builder(context, LINK)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(context.getString(R.string.link_title))
            .setContentText(context.getString(R.string.link_body))
            .setContentIntent(tap(context, "", 0, "link"))
            .setOngoing(true)
            .build()
}

/** startForeground as a special-use service, which is a type from 34 on; before, there is none. */
fun android.app.Service.foreground(id: Int, note: Notification) {
    if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
        startForeground(id, note, android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
    } else {
        startForeground(id, note)
    }
}
