package com.jbrain.app.notify

import android.app.Service
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.os.IBinder
import android.os.SystemClock
import androidx.core.content.edit
import com.jbrain.app.App
import com.jbrain.app.alarms.Alarms

/** Keeps the phone listening to the box while the app is closed. The box is self-hosted and
 * has no push service to wake the phone, so a held connection is the only way a reply or an
 * alert arrives the moment it happens; hence a foreground service, and its quiet note. */
class NotifyService : Service() {
    private lateinit var listener: Listener
    private lateinit var connectivity: ConnectivityManager
    private val lock = Object()
    @Volatile private var running = true
    @Volatile private var kicked = false

    /** The box answered on the latest line, however that line then ended. */
    @Volatile private var heard = false
    private var worker: Thread? = null

    private val network = object : ConnectivityManager.NetworkCallback() {
        // A new network may be the home one: try now, not at the end of a long wait.
        override fun onAvailable(network: Network) = wake()

        // A line on a network that is gone would otherwise hang on until its read timeout.
        override fun onLost(network: Network) = listener.stop()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        Channels.create(this)
        foreground(LINK_NOTE, Channels.link(this))
        val app = application as App
        if (!paired(app)) {
            stopSelf()
            return
        }
        val alarms = Alarms.of(this)
        listener = Listener(
            BoxLink({ app.path.dial() }, app::identity, app.ownerCa),
            PrefsMark(this, app.pairing.keyAlias.orEmpty()),
            post = { Channels.post(this, it) },
            session = app.box,
            signal = { if (it.kind == Alarms.SIGNAL) alarms.syncSoon() },
            connected = {
                heard = true
                alarms.syncSoon()
            },
        )
        connectivity = getSystemService(ConnectivityManager::class.java)
        connectivity.registerDefaultNetworkCallback(network)
        worker = Thread(::loop, "notify").apply {
            isDaemon = true
            start()
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // A restart after the process was killed brings no intent, and maybe no pairing.
        if (!paired(application as App)) stopSelf()
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        if (::listener.isInitialized) {
            runCatching { connectivity.unregisterNetworkCallback(network) }
            listener.close()
        }
        wake()
        super.onDestroy()
    }

    private fun loop() {
        val backoff = Backoff()
        var refusals = 0
        while (running) {
            val began = SystemClock.elapsedRealtime()
            heard = false
            try {
                // With notifications off nothing could be shown, so nothing is fetched to be acked unseen.
                if (Channels.enabled(this)) {
                    listener.once()
                    refusals = 0
                }
            } catch (e: BoxSession.Refused) {
                backoff.refused()
                // Removed, or no longer let in: the app's next sign-in starts listening again.
                if (++refusals >= MAX_REFUSALS || !paired(application as App)) {
                    stopSelf()
                    return
                }
            } catch (_: Exception) {
                // Cut off, as one in the tunnel is when the phone comes home.
            }
            if (!running) return
            if (heard) refusals = 0
            // A box that answers and then hangs up at once is not a line that held.
            if (heard && SystemClock.elapsedRealtime() - began > HELD_MS) backoff.reset()
            synchronized(lock) {
                if (running && !kicked) lock.wait(backoff.next())
                kicked = false
            }
        }
    }

    private fun wake() = synchronized(lock) {
        kicked = true
        lock.notifyAll()
    }

    private fun paired(app: App) = app.pairing.confirmed && app.pairing.certificate != null

    /** Where this phone got to, for its current pairing only: a new pairing is a new box. */
    private class PrefsMark(context: Context, private val key: String) : Listener.Mark {
        private val prefs = context.getSharedPreferences("notify", Context.MODE_PRIVATE)

        override var seq: Long
            get() = if (prefs.getString("key", null) == key) prefs.getLong("seq", 0) else 0
            set(value) = prefs.edit {
                putString("key", key)
                putLong("seq", value)
            }
    }

    companion object {
        private const val LINK_NOTE = 2
        private const val HELD_MS = 30_000L
        private const val MAX_REFUSALS = 3

        /** Starts listening if this phone is paired and let in; a no-op when it already is. */
        fun start(context: Context) {
            val app = context.applicationContext as App
            if (!app.pairing.confirmed || app.pairing.certificate == null) return
            runCatching { context.startForegroundService(Intent(context, NotifyService::class.java)) }
        }

        /** Stops listening and takes the box's notes off the phone: an unpaired phone keeps none. */
        fun stop(context: Context) {
            context.stopService(Intent(context, NotifyService::class.java))
            Channels.clear(context)
        }
    }
}
