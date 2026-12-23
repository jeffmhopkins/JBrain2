package com.jbrain.app.alarms

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.VibrationEffect
import android.os.VibratorManager
import com.jbrain.app.R
import com.jbrain.app.Trail
import com.jbrain.app.notify.Channels
import com.jbrain.app.notify.foreground
import java.text.DateFormat
import java.time.Duration
import java.time.Instant
import java.util.Date

/** Rings one alarm at a time: sound at alarm volume, vibration, and the full-screen
 * [RingActivity] over the lock screen. Left alone it goes quiet after [RING_FOR] and becomes a
 * missed-alarm note (owner, 2026-12-22: 10 minutes). Another alarm due meanwhile waits its turn. */
class RingService : Service() {
    /** What is ringing now, for [RingActivity] to show and to know when it is over. */
    data class Ringing(val id: String, val at: Long, val since: Long)

    private val main = Handler(Looper.getMainLooper())
    private val queue = ArrayDeque<Pair<String, Long>>()
    private var player: MediaPlayer? = null
    private var wake: PowerManager.WakeLock? = null
    private val quiet = Runnable { end(Alarms.MISSED) }
    private var rise: Runnable? = null

    /** A fresh note per ring: the system shows a full-screen intent only when a note is new. */
    private var noteId = RING_NOTE

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        // Rung straight from a restart, before the notification service ever ran.
        Channels.create(this)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            RING -> {
                // Promised to the system by startForegroundService, whatever turns out to be due.
                foreground()
                Waking.release()
                val id = intent.getStringExtra(RingReceiver.EXTRA_ID)
                val at = intent.getLongExtra(RingReceiver.EXTRA_AT, System.currentTimeMillis())
                if (id != null && current?.id != id && queue.none { it.first == id }) queue.addLast(id to at)
                queued = queue.map { it.first }.toSet()
                if (current == null) next() else foreground()
            }
            STOP -> end(Alarms.STOPPED)
            SNOOZE -> end(Alarms.SNOOZED)
            STOP_SNOOZED -> intent.getStringExtra(RingReceiver.EXTRA_ID)?.let(::stopSnoozed)
        }
        if (current == null && queue.isEmpty()) finish()
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        silence()
        current = null
        queued = emptySet()
        Waking.release()
        super.onDestroy()
    }

    private fun next() {
        val alarms = Alarms.of(this)
        while (queue.isNotEmpty()) {
            val (id, at) = queue.removeFirst()
            queued = queue.map { it.first }.toSet()
            // Switched off or deleted since it was armed, or this ring already rang: stale.
            val alarm = alarms.book.get(id)?.takeIf { it.enabled } ?: continue
            if (alarms.book.done(id, Instant.ofEpochMilli(at))) continue
            current = Ringing(id, at, System.currentTimeMillis())
            val last = noteId
            noteId = if (noteId >= RING_NOTE + 99) RING_NOTE + 1 else noteId + 1
            foreground()
            notes().cancel(last)
            ringNoted(alarm, at)
            play(alarm)
            alarms.rang(id, Instant.ofEpochMilli(at))
            main.postDelayed(quiet, RING_FOR.toMillis())
            return
        }
        current = null
    }

    /** Whether the ring could show itself: a note the system dropped, or no leave to cover the
     * lock screen, rings unseen. */
    private fun ringNoted(alarm: Alarm, at: Long) = runCatching {
        val notes = notes()
        Trail.of(this).note(
            "ring.start",
            "late_ms" to System.currentTimeMillis() - at,
            "timer" to alarm.timer,
            "posted" to notes.activeNotifications.any { it.id == noteId },
            "notes_on" to notes.areNotificationsEnabled(),
            "full_screen" to if (Build.VERSION.SDK_INT >= 34) notes.canUseFullScreenIntent() else true,
        )
    }

    private fun foreground() {
        val ringing = current ?: return foreground(noteId, quietNote())
        val alarm = Alarms.of(this).book.get(ringing.id)
        val show = PendingIntent.getActivity(
            this,
            0,
            Intent(this, RingActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_USER_ACTION),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val note = Notification.Builder(this, Channels.RINGING)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(alarm?.label?.ifEmpty { null } ?: getString(if (alarm?.timer == true) R.string.times_up else R.string.alarm))
            .setContentText(DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(ringing.at)))
            .setCategory(Notification.CATEGORY_ALARM)
            .setOngoing(true)
            .setFullScreenIntent(show, true)
            .setContentIntent(show)
            // The screen's slide is the safe way to stop; with the phone in hand, the note's buttons do.
            .addAction(Notification.Action.Builder(null, getString(R.string.snooze), self(SNOOZE)).build())
            .addAction(Notification.Action.Builder(null, getString(R.string.stop), self(STOP)).build())
            .build()
        foreground(noteId, note)
    }

    // Shown only for the moment before the ring starts, or when it turns out nothing is due: on
    // the quiet channel, so a stale call makes no sound and no pop-up.
    private fun quietNote() = Notification.Builder(this, Channels.LINK)
        .setSmallIcon(R.drawable.ic_notification)
        .setContentTitle(getString(R.string.alarm))
        .build()

    private fun play(alarm: Alarm) {
        wake = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jbrain:ring")
            .apply { acquire(RING_FOR.toMillis() + 60_000) }
        // The chosen sound can be gone, or unreadable before the first unlock: fall back down the
        // list, and if none plays the vibration and the screen still ring.
        val sounds = listOfNotNull(
            runCatching { RingtoneManager.getActualDefaultRingtoneUri(this, RingtoneManager.TYPE_ALARM) }.getOrNull(),
            RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM),
            RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE),
            RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION),
        ).distinct()
        player = sounds.firstNotNullOfOrNull { uri ->
            val one = MediaPlayer()
            runCatching {
                one.setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ALARM)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build(),
                )
                one.setDataSource(this@RingService, uri)
                one.isLooping = true
                one.prepare()
                one.start()
                one
            }.getOrElse {
                one.release()
                null
            }
        }
        if (alarm.sound == "rise") riseFrom(0.1f)
        runCatching {
            getSystemService(VibratorManager::class.java).defaultVibrator.vibrate(
                VibrationEffect.createWaveform(longArrayOf(0, 600, 800), 0),
                android.os.VibrationAttributes.createForUsage(android.os.VibrationAttributes.USAGE_ALARM),
            )
        }
    }

    /** "Rise" starts soft and reaches full volume over half a minute. */
    private fun riseFrom(volume: Float) {
        player?.setVolume(volume, volume)
        if (volume >= 1f) return
        rise = Runnable { riseFrom(minOf(1f, volume + 0.1f)) }.also { main.postDelayed(it, 3_000) }
    }

    private fun silence() {
        main.removeCallbacks(quiet)
        rise?.let(main::removeCallbacks)
        player?.runCatching { stop(); release() }
        player = null
        runCatching { getSystemService(VibratorManager::class.java).defaultVibrator.cancel() }
        wake?.takeIf { it.isHeld }?.release()
        wake = null
    }

    private fun end(event: String) {
        val ringing = current ?: return
        silence()
        current = null
        val alarms = Alarms.of(this)
        val alarm = alarms.book.get(ringing.id)
        alarms.ended(ringing.id, Instant.ofEpochMilli(ringing.at), event)
        when (event) {
            Alarms.MISSED -> alarm?.let { missedNote(this, it, Instant.ofEpochMilli(ringing.since), Instant.now()) }
            Alarms.SNOOZED -> alarm?.let { snoozed(it) }
        }
        next()
        if (current == null) finish()
    }

    /** "Stop it" on the snooze note: ends only a snooze that still stands, so a late tap can't
     * cancel the alarm's next real morning. The note goes either way. */
    private fun stopSnoozed(id: String) {
        notes().cancel("snoozed:$id", SNOOZE_NOTE)
        val alarms = Alarms.of(this)
        val until = alarms.book.snoozedUntil(id)?.takeIf { it > Instant.now() } ?: return
        alarms.ended(id, until, Alarms.STOPPED)
    }

    private fun snoozed(alarm: Alarm) {
        val until = Alarms.of(this).book.snoozedUntil(alarm.id) ?: return
        val stop = PendingIntent.getService(
            this,
            0,
            Intent(this, RingService::class.java).setAction(STOP_SNOOZED).setIdentifier("snoozed:${alarm.id}")
                .putExtra(RingReceiver.EXTRA_ID, alarm.id),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        notes().notify(
            "snoozed:${alarm.id}",
            SNOOZE_NOTE,
            Notification.Builder(this, Channels.TIMERS)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(getString(R.string.snoozed_title, alarm.label.ifEmpty { getString(R.string.alarm) }))
                .setWhen(until.toEpochMilli())
                .setUsesChronometer(true)
                .setChronometerCountDown(true)
                .setShowWhen(true)
                .setTimeoutAfter(Duration.between(Instant.now(), until).toMillis())
                .setContentIntent(Channels.tap(this, "screen:alarms", 0, "alarms"))
                .addAction(Notification.Action.Builder(null, getString(R.string.stop_it), stop).build())
                .build(),
        )
    }

    private fun finish() {
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun self(action: String) = PendingIntent.getService(
        this,
        0,
        Intent(this, RingService::class.java).setAction(action),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun notes() = getSystemService(NotificationManager::class.java)

    companion object {
        const val RING = "com.jbrain.app.RING_NOW"
        const val STOP = "com.jbrain.app.RING_STOP"
        const val SNOOZE = "com.jbrain.app.RING_SNOOZE"
        const val STOP_SNOOZED = "com.jbrain.app.RING_STOP_SNOOZED"
        val RING_FOR: Duration = Duration.ofMinutes(10)
        private const val RING_NOTE = 500
        private const val MISSED_NOTE = 401
        private const val SNOOZE_NOTE = 402

        @Volatile var current: Ringing? = null
            private set

        @Volatile private var queued: Set<String> = emptySet()

        /** Ringing now, or waiting behind the one that is. */
        fun busy(id: String) = current?.id == id || id in queued

        /** Holds the CPU from the system's alarm call to the service's start: the call keeps it
         * awake only while the receiver runs, and in Doze the start could wait for the next wake. */
        private object Waking {
            private var lock: PowerManager.WakeLock? = null

            @Synchronized fun hold(context: Context) {
                val held = lock ?: context.getSystemService(PowerManager::class.java)
                    .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jbrain:ring-start")
                    .apply { setReferenceCounted(false) }
                    .also { lock = it }
                held.acquire(30_000)
            }

            @Synchronized fun release() {
                lock?.takeIf { it.isHeld }?.release()
            }
        }

        fun ring(context: Context, id: String, at: Long) {
            Waking.hold(context)
            context.startForegroundService(
                Intent(context, RingService::class.java).setAction(RING)
                    .putExtra(RingReceiver.EXTRA_ID, id).putExtra(RingReceiver.EXTRA_AT, at),
            )
        }

        /** The note a ring left unanswered: from [from] until [until], or, unrung because the
         * phone was off, the time it was due. */
        fun missedNote(context: Context, alarm: Alarm, from: Instant, until: Instant?) {
            Channels.create(context)
            val clock = DateFormat.getTimeInstance(DateFormat.SHORT)
            val text = if (until == null) {
                context.getString(R.string.missed_off_body, clock.format(Date(from.toEpochMilli())))
            } else {
                context.getString(R.string.missed_body, clock.format(Date(from.toEpochMilli())), clock.format(Date(until.toEpochMilli())))
            }
            context.getSystemService(NotificationManager::class.java).notify(
                "missed:${alarm.id}",
                MISSED_NOTE,
                Notification.Builder(context, Channels.ALARMS)
                    .setSmallIcon(R.drawable.ic_notification)
                    .setContentTitle(
                        context.getString(
                            R.string.missed_title,
                            alarm.label.ifEmpty { context.getString(if (alarm.timer) R.string.timer else R.string.alarm) },
                        ),
                    )
                    .setContentText(text)
                    .setStyle(Notification.BigTextStyle().bigText(text))
                    .setAutoCancel(true)
                    .setContentIntent(Channels.tap(context, "screen:alarms", 0, "alarms"))
                    .build(),
            )
        }

        fun send(context: Context, action: String) {
            context.startService(Intent(context, RingService::class.java).setAction(action))
        }
    }
}
