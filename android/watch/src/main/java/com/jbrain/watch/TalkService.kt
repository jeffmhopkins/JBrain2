package com.jbrain.watch

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import android.os.PowerManager

/** The talk, run as a while-in-use foreground service for the mic and the speaker: Wear OS 7 lets an
 * app use them in the background only from a service it started while open, so a wrist lowered
 * mid-talk keeps going. Started only from [MainActivity] on screen. */
class TalkService : Service() {
    private var talk: Talk? = null
    private var awake: PowerManager.WakeLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == STOP) {
            talk?.stop() ?: stopSelf()
            return START_NOT_STICKY
        }
        // Every start asked for with startForegroundService must be answered so, a second tap's too.
        startForeground(
            NOTE_ID,
            note(),
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE or ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK,
        )
        if (talk != null) return START_NOT_STICKY
        // A talk ends itself on quiet; the cap is the box's longest talk, should that ever fail.
        awake = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "jbrain:talk")
            .apply { acquire(TALK_MAX_MS) }
        talk = Talk(WatchBox.of(this)) { _ ->
            talk = null
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
        }.also(Talk::start)
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        talk?.stop("gone")
        awake?.takeIf { it.isHeld }?.release()
        super.onDestroy()
    }

    private fun note(): Notification {
        val system = getSystemService(NotificationManager::class.java)
        system.createNotificationChannel(NotificationChannel(CHANNEL, "Talking to jerv", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.jbrain_logo)
            .setContentTitle("Talking to jerv")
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

        val talking: Boolean get() = Talks.ui.value.phase != TalkUi.Phase.IDLE

        fun start(context: Context) = context.startForegroundService(Intent(context, TalkService::class.java))

        fun stop(context: Context) {
            if (talking) context.startService(Intent(context, TalkService::class.java).setAction(STOP))
        }
    }
}
