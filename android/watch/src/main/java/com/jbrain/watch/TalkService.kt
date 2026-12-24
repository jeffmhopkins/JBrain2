package com.jbrain.watch

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.KeyguardManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.IBinder
import android.os.PowerManager

/** The talk, run as a while-in-use foreground service for the mic and the speaker: Wear OS 7 lets an
 * app use them in the background only from a service it started while open, so a wrist lowered
 * mid-talk keeps going. Started only from [MainActivity] on screen. A talk goes on only on the
 * owner's wrist: it ends when the watch locks, and when the off-body sensor (where the watch has
 * one) says it came off, before Wear OS's own wrist lock has caught up. */
class TalkService : Service(), SensorEventListener {
    private var talk: Talk?
        get() = live
        set(value) {
            live = value
        }
    @Volatile private var awake: PowerManager.WakeLock? = null
    private val sensors by lazy { getSystemService(SensorManager::class.java) }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == STOP) {
            talk?.stop()
            stopSelfResult(startId)
            return START_NOT_STICKY
        }
        // Every start asked for with startForegroundService must be answered so, a second tap's too.
        startForeground(
            NOTE_ID,
            note(),
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE or ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK,
        )
        if (talk != null) return START_NOT_STICKY
        // Only auto listen going again counts toward its rest; the owner opening or tapping starts over.
        if (intent?.getBooleanExtra(AGAIN, false) != true) idleInARow = 0
        letGo()
        // A talk ends itself on quiet; the cap is the box's longest talk, should that ever fail.
        awake = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jbrain:talk")
            .apply { acquire(TALK_MAX_MS) }
        val keyguard = getSystemService(KeyguardManager::class.java)
        val settings = WatchSettings(this)
        // The tile's two buttons name the mode for this talk; anything else follows the setting.
        val mode = intent?.getStringExtra(MODE)?.let(WatchSettings.Mode::of) ?: settings.mode
        val next = Talk(
            WatchBox.of(this),
            getSystemService(android.media.AudioManager::class.java),
            mode,
            settings.voice,
            settings.mic,
            keyguard::isDeviceLocked,
            TalkTuning.current(this),
        ) { why, _, heardAny, endMode ->
            talk = null
            idleInARow = if (heardAny) 0 else idleInARow + 1
            Talks.save(Talks.file(this))
            letGo()
            stopForeground(STOP_FOREGROUND_REMOVE)
            // Only this start's stop: a next talk already asked for keeps the service it needs.
            stopSelfResult(startId)
            // Last, once this talk has let go of everything, so a talk the screen starts again is
            // not torn down by this one's end.
            lastEnd = Ended(why, heardAny, idleInARow, endMode)
        }
        // Before start: a talk that cannot begin ends inside start, and that end must find it here.
        talk = next
        seenWorn = false
        sensors?.getDefaultSensor(Sensor.TYPE_LOW_LATENCY_OFFBODY_DETECT, true)?.let {
            sensors.registerListener(this, it, SensorManager.SENSOR_DELAY_NORMAL)
        }
        next.start()
        return START_NOT_STICKY
    }

    override fun onSensorChanged(event: SensorEvent) {
        if (event.sensor.type != Sensor.TYPE_LOW_LATENCY_OFFBODY_DETECT) return
        if (event.values.firstOrNull() != OFF_BODY) seenWorn = true
        else if (Talking.offWristEnds(seenWorn)) talk?.stop("off wrist")
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit

    override fun onDestroy() {
        talk?.stop("gone")
        letGo()
        super.onDestroy()
    }

    private fun letGo() {
        awake?.takeIf { it.isHeld }?.release()
        awake = null
        sensors?.unregisterListener(this)
    }

    private fun note(): Notification {
        val system = getSystemService(NotificationManager::class.java)
        system.createNotificationChannel(NotificationChannel(CHANNEL, "Talking to JBrain", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.jbrain_logo)
            .setContentTitle("Talking to JBrain")
            .setContentText("Tap to see it")
            .setContentIntent(open)
            .setOngoing(true)
            .setCategory(Notification.CATEGORY_CALL)
            .build()
    }

    companion object {
        private const val STOP = "com.jbrain.watch.STOP"
        private const val CHANNEL = "talk"
        private const val NOTE_ID = 1
        private const val TALK_MAX_MS = 20 * 60_000L

        /** The off-body sensor's reading for a watch off the wrist (1.0 is on it). */
        private const val OFF_BODY = 0f

        val talking: Boolean get() = Talks.ui.value.phase != TalkUi.Phase.IDLE

        private const val MODE = "mode"
        private const val AGAIN = "again"

        @Volatile private var live: Talk? = null

        /** Talks in a row, up to now, that ended having heard nothing. */
        @Volatile private var idleInARow = 0

        @Volatile private var seenWorn = false

        /** How the last talk ended, for the open screen's auto listen to decide whether to go again. */
        data class Ended(val why: String, val heardAny: Boolean, val idleInARow: Int, val mode: WatchSettings.Mode)

        /** Set by the talk screen while it is open; called off the main thread. */
        @Volatile var onEnded: ((Ended) -> Unit)? = null

        private var lastEnd: Ended? = null
            set(value) {
                field = value
                value?.let { onEnded?.invoke(it) }
            }

        /** The talk screen's switch, for the talk going on now (the setting holds it for the next). */
        fun switchTo(mode: WatchSettings.Mode) {
            live?.switchTo(mode)
        }

        /** A tap while JBrain thinks or speaks: that reply is cut and the mic is the owner's again. */
        fun interrupt(): Boolean = live?.interrupt() ?: false

        /** Tap to talk's second tap or lifted finger: what was recorded goes to the box. */
        fun send(): Boolean = live?.send() ?: false

        fun start(context: Context, mode: WatchSettings.Mode? = null, again: Boolean = false) =
            context.startForegroundService(
                Intent(context, TalkService::class.java).apply {
                    mode?.let { putExtra(MODE, it.name) }
                    if (again) putExtra(AGAIN, true)
                },
            )

        fun stop(context: Context) {
            if (talking) context.startService(Intent(context, TalkService::class.java).setAction(STOP))
        }
    }
}
