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
import com.jbrain.app.AutoUpdate
import com.jbrain.boxlink.BoxTls
import com.jbrain.app.Trail
import kotlin.concurrent.thread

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
    private val trail by lazy { Trail.of(this) }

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
        trail.note(
            "notify.created",
            "paired" to paired(app),
            "notes_on" to Channels.enabled(this),
            "pq_tls" to BoxTls.bundled,
            "tls_missing" to BoxTls.missing,
        )
        if (!paired(app)) {
            trail.note("notify.stop", "why" to "not_paired")
            stopSelf()
            return
        }
        listener = Listener(
            BoxLink({ app.path.dial().also { trail.note("notify.dial", "road" to app.path.road(it)) } }, app::identity, app.ownerCa),
            PrefsMark(this, app.pairing.keyAlias.orEmpty()),
            post = { Channels.post(this, it) },
            session = app.box,
            connected = {
                heard = true
                // The box answered: the moment the trail kept while the line was down can go.
                trail.shipSoon()
                // A box back from Ops → Update has its new build signed: the first answer after is the cue.
                AutoUpdate.check(this, "stream")
                // So is it for the numbers the box tunes this app by, kept for the next location run.
                thread(name = "tuning") { app.tuning.refreshIfDue(System.currentTimeMillis()) { m, p -> app.box.call(m, p) } }
            },
            log = { event, fields -> trail.note(event, *fields.toList().toTypedArray()) },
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
        val paired = paired(application as App)
        trail.note("notify.command", "restarted" to (intent == null), "paired" to paired)
        if (!paired) {
            trail.note("notify.stop", "why" to "not_paired")
            stopSelf()
        }
        return START_STICKY
    }

    override fun onDestroy() {
        trail.note("notify.destroyed")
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
                } else {
                    trail.note("notify.notes_off")
                }
            } catch (e: BoxSession.Refused) {
                backoff.refused()
                trail.note("notify.refused", "status" to e.status, "refusals" to refusals + 1)
                // Removed, or no longer let in: the app's next sign-in starts listening again.
                if (++refusals >= MAX_REFUSALS || !paired(application as App)) {
                    trail.note("notify.stop", "why" to if (refusals >= MAX_REFUSALS) "refused" else "not_paired")
                    stopSelf()
                    return
                }
            } catch (e: Exception) {
                // Cut off, as one in the tunnel is when the phone comes home.
                trail.failed("notify.cut", e, "heard" to heard, "after_ms" to SystemClock.elapsedRealtime() - began)
            }
            if (!running) return
            if (heard) refusals = 0
            // A box that answers and then hangs up at once is not a line that held.
            if (heard && SystemClock.elapsedRealtime() - began > HELD_MS) backoff.reset()
            synchronized(lock) {
                if (running && !kicked) {
                    // Only a wait that happens grows the backoff: a kick must not push it up.
                    val wait = backoff.next()
                    trail.note("notify.wait", "ms" to wait)
                    lock.wait(wait)
                }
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

        /** Starts listening if this phone is paired and let in; a no-op when it already is. [why]
         * is who asked, for the trail. */
        fun start(context: Context, why: String) {
            val app = context.applicationContext as App
            val trail = Trail.of(context)
            if (!app.pairing.confirmed || app.pairing.certificate == null) {
                trail.note("notify.start", "why" to why, "skipped" to "not_paired")
                return
            }
            runCatching { context.startForegroundService(Intent(context, NotifyService::class.java)) }
                .onSuccess { trail.note("notify.start", "why" to why) }
                .onFailure { trail.failed("notify.start", it, "why" to why) }
        }

        /** Stops listening and takes the box's notes off the phone: an unpaired phone keeps none. */
        fun stop(context: Context) {
            Trail.of(context).note("notify.stop", "why" to "unpaired")
            context.stopService(Intent(context, NotifyService::class.java))
            Channels.clear(context)
        }
    }
}
