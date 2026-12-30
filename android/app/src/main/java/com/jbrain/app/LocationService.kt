package com.jbrain.app

import com.jbrain.boxlink.OwnerSite
import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.hardware.Sensor
import android.hardware.SensorManager
import android.hardware.TriggerEvent
import android.hardware.TriggerEventListener
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.location.LocationRequest
import android.os.BatteryManager
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import androidx.core.content.edit
import java.io.File
import java.text.DateFormat
import java.util.Date
import java.util.concurrent.Executors

/** Records where the phone is and hands it to the box: the owner's location source. It runs as a
 * foreground service, so its notification is always there to say so and to pause it. It records only
 * while the owner's switch is on; a pause or an off stops the receiver, not just the upload, so a
 * paused phone keeps nothing. Away from home the fixes wait in the queue until the box answers. */
class LocationService : Service() {
    private val main = Handler(Looper.getMainLooper())
    // The box's numbers as they were when the service began (LocationTuning): one service run
    // keeps one set, so a change mid-trip can't reset the motion state under it.
    private val tuned by lazy { LocationTuning((application as App).tuning.current) }
    private val policy by lazy { tuned.policy() }
    private lateinit var places: LocationManager
    private lateinit var sensors: SensorManager
    private var motionSensor: Sensor? = null
    private var watchingMotion = false
    private lateinit var state: PrefsTrackState
    private lateinit var site: OwnerSite
    private var listening: RequestParams? = null
    private var nextFlushAtMs = 0L
    private var backoffMs = 0L
    // The last round left fixes waiting on the box, so a network coming back is worth a try at once
    // rather than at the end of a backoff that may have grown to the heartbeat.
    private var behind = false
    private var lastNetwork: Network? = null
    private var lastValidated = false
    private lateinit var connectivity: ConnectivityManager
    private val network = object : ConnectivityManager.NetworkCallback() {
        // Signal back on the same mobile network is no new network, only one that works again. The
        // callback also comes for every change in signal strength: only a new network, or one
        // that has just begun to work, is news, or a box that is down is asked on every bar.
        override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
            val validated = caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
            main.post { networkChanged(network, validated) }
        }
    }
    // Set once the service is in the foreground, and cleared for good when it goes: work still
    // queued, a late fix or a timer must then do nothing.
    @Volatile private var running = false
    private val listener = LocationListener(::onLocation)
    private val tick = Runnable { flushNow() }
    private val wake = Runnable { apply() }
    private val moved = object : TriggerEventListener() {
        override fun onTrigger(event: TriggerEvent?) {
            onMoved()
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        val app = application as App
        backoffMs = tuned.retryMs
        places = getSystemService(LocationManager::class.java)
        sensors = getSystemService(SensorManager::class.java)
        motionSensor = motionSensor(sensors)
        state = PrefsTrackState(this)
        site = app.ownerSite
        val trail = Trail.of(applicationContext)
        val file = File(filesDir, QUEUE)
        work.execute {
            // A full disk must cost fixes, not the app: thrown here it would take the process down.
            try {
                if (queue == null) queue = FileFixQueue(file) { trail.note("location.dropped", "oldest" to it) }
            } catch (e: java.io.IOException) {
                trail.note("location.queue_failed", "at" to "open", "error" to e.javaClass.simpleName)
            }
        }
        connectivity = getSystemService(ConnectivityManager::class.java)
        runCatching { connectivity.registerDefaultNetworkCallback(network) }
        channel(this)
        try {
            startForeground(NOTE, note(), ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION)
            running = true
        } catch (_: RuntimeException) {
            // Leave was taken back since [start] checked it: nothing to run.
            stopSelf()
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (!running) return START_NOT_STICKY
        val now = System.currentTimeMillis()
        when (intent?.action) {
            PAUSE -> change(Sharing(Sharing.PAUSED, now + PAUSE_MS))
            RESUME -> change(Sharing(Sharing.ON))
            TILES -> restartTiles = true
        }
        apply()
        flushNow()
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        stopListening()
        TileScan.stop(this)
        runCatching { connectivity.unregisterNetworkCallback(network) }
        main.removeCallbacksAndMessages(null)
        super.onDestroy()
    }

    /** The owner's own change, from the notification: it holds here at once, and reaches the box
     * when the box can next be reached. */
    private fun change(to: Sharing) {
        // Pending first: an upload answering in between then leaves the switch alone.
        state.pending = to
        state.sharing = to
    }

    /** Follows the switch: listen while it is on, wake when a pause runs out, stop when it is off. */
    private fun apply() {
        if (!running) return
        main.removeCallbacks(wake)
        val now = System.currentTimeMillis()
        val sharing = state.sharing
        if (!allowed(this)) {
            tiles(false)
            return stopSelf()
        }
        if (sharing.state == Sharing.OFF && state.pending == null) {
            // The box must say it is on again; the app checks when it is next opened.
            stopListening()
            tiles(false)
            return stopSelf()
        }
        if (sharing.recording(now)) {
            if (listening == null) listen(policy.params())
            tiles(true)
        } else {
            stopListening()
            tiles(false)
            sharing.untilMs?.let { main.postDelayed(wake, (it - now).coerceAtLeast(0) + 1_000) }
        }
        notifications().notify(NOTE, note())
    }

    private fun listen(params: RequestParams) {
        stopListening()
        if (!running) return
        val provider = if (places.hasProvider(LocationManager.FUSED_PROVIDER)) {
            LocationManager.FUSED_PROVIDER
        } else {
            LocationManager.GPS_PROVIDER
        }
        val quality = if (params == policy.movingParams) {
            LocationRequest.QUALITY_HIGH_ACCURACY
        } else {
            LocationRequest.QUALITY_BALANCED_POWER_ACCURACY
        }
        val request = LocationRequest.Builder(params.intervalMs)
            .setMinUpdateDistanceMeters(params.displacementM)
            .setQuality(quality)
            .build()
        try {
            places.requestLocationUpdates(provider, request, mainExecutor, listener)
            listening = params
            if (params == policy.stationaryParams) watchMotion() else unwatchMotion()
        } catch (_: SecurityException) {
            stopSelf()
        } catch (_: IllegalArgumentException) {
            // No such provider on this phone; nothing to listen to.
            stopSelf()
        }
    }

    /** The Tile scan follows the switch, as the fixes do. A leave to scan given from the page
     * while this runs starts it again ([restartTiles]). */
    private var scanningTiles = false
    private var restartTiles = false

    private fun tiles(on: Boolean) {
        val want = on && TileScan.permitted(this) && TileScan.wanted(this)
        if (want == scanningTiles && !restartTiles) return
        restartTiles = false
        // A scan that didn't start (Bluetooth off) is tried again at the next apply.
        scanningTiles = if (want) TileScan.start(this) else false.also { TileScan.stop(this) }
    }

    private fun stopListening() {
        unwatchMotion()
        if (listening != null) places.removeUpdates(listener)
        listening = null
    }

    /** While still, the provider is asked for a fix only each heartbeat, so the motion sensor is
     * what notices the phone set off ([motionSensor]). A phone without one wakes at the first fix that is clearly
     * elsewhere, which from the rough still-time fixes can take a heartbeat or two. */
    private fun watchMotion() {
        val sensor = motionSensor ?: return
        if (watchingMotion) return
        watchingMotion = sensors.requestTriggerSensor(moved, sensor)
    }

    private fun unwatchMotion() {
        val sensor = motionSensor ?: return
        if (!watchingMotion) return
        sensors.cancelTriggerSensor(moved, sensor)
        watchingMotion = false
    }

    private fun onMoved() {
        // One-shot: it has disarmed itself. It runs on the main looper, like everything here.
        watchingMotion = false
        if (!running || listening == null || !state.sharing.recording(System.currentTimeMillis())) return
        Trail.of(this).note("location.moving", "why" to "motion", "sensor" to motionSensor?.type)
        listen(policy.onMotion())
    }

    private fun onLocation(fix: Location) {
        if (!running) return
        val now = System.currentTimeMillis()
        if (!state.sharing.recording(now)) return stopListening()
        val accuracy = if (fix.hasAccuracy()) fix.accuracy.toInt() else null
        val wanted = policy.onFix(fix.latitude, fix.longitude, fix.time, (accuracy ?: 0).toDouble())
        val still = listening == policy.stationaryParams
        if (wanted != listening) listen(wanted)
        if (!FixGate.accept(accuracy, tuned.maxAccuracyM)) {
            // Only while still, where one fix comes each heartbeat: a still phone that stores
            // nothing for hours either got only fixes this gate drops, or got none at all, and
            // without this line the two look the same from the box.
            if (still) Trail.of(this).note("location.gated", "accuracy_m" to accuracy)
            return
        }
        val report = LocationReport(
            lat = fix.latitude,
            lon = fix.longitude,
            tst = fix.time / 1000,
            accuracyM = accuracy,
            velocityKmh = if (fix.hasSpeed()) (fix.speed * 3.6f).toInt() else null,
            courseDeg = if (fix.hasBearing()) fix.bearing.toInt() else null,
            batteryPct = battery(),
        )
        work.execute {
            try {
                queue?.enqueue(report)
            } catch (e: java.io.IOException) {
                Trail.of(applicationContext).note("location.queue_failed", "at" to "save", "error" to e.javaClass.simpleName)
            }
        }
        // With the box out of reach each try costs a lookup and a timeout, so a fix waits out the backoff too.
        if (now >= nextFlushAtMs) flushNow()
    }

    private fun flushNow() {
        if (!running) return
        main.removeCallbacks(tick)
        nextFlushAtMs = System.currentTimeMillis() + tuned.flushMs
        work.execute {
            // A round queued before the service stopped sends nothing: the switch may be off, or the
            // pairing gone.
            val q = queue
            if (!running || q == null) return@execute
            val outcome = try {
                Uplink.flush(q, state, ::status, TileScan.queue(this), site::call)
            } catch (_: Exception) {
                Uplink.Outcome.LATER
            }
            val left = q.size()
            main.post { flushed(outcome, left) }
        }
    }

    private fun networkChanged(network: Network, validated: Boolean) {
        val news = validated && (network != lastNetwork || !lastValidated)
        lastNetwork = network
        lastValidated = validated
        if (!running || !behind || !news) return
        behind = false
        flushNow()
    }

    private fun flushed(outcome: Uplink.Outcome, left: Int) {
        if (!running) return
        behind = outcome == Uplink.Outcome.LATER
        // The box took the fixes, so it will take the trail too; a failed round is worth a line.
        if (outcome == Uplink.Outcome.LATER) {
            Trail.of(this).note("location.later", "queued" to left)
        } else {
            Trail.of(this).shipSoon()
        }
        val wait = when (outcome) {
            Uplink.Outcome.SENT -> tuned.heartbeatMs.also { backoffMs = tuned.retryMs }
            // The box refills a token a second; this is about what two full batches cost.
            Uplink.Outcome.MORE -> tuned.drainMs.also { backoffMs = tuned.retryMs }
            Uplink.Outcome.LATER -> backoffMs.also { backoffMs = (backoffMs * 2).coerceAtMost(tuned.heartbeatMs) }
        }
        // Once all is sent, a moving phone may go again after a minute rather than at the heartbeat.
        nextFlushAtMs = System.currentTimeMillis() + if (outcome == Uplink.Outcome.SENT) tuned.flushMs else wait
        main.postDelayed(tick, wait)
        apply()
    }

    private fun status(): Status {
        val now = System.currentTimeMillis()
        val sharing = state.sharing
        val tracking = when {
            !allowed(this) -> "no_permission"
            sharing.recording(now) -> Sharing.ON
            else -> sharing.state
        }
        return Status(
            tracking = tracking,
            backgroundOk = granted(this, Manifest.permission.ACCESS_BACKGROUND_LOCATION),
            preciseOk = granted(this, Manifest.permission.ACCESS_FINE_LOCATION),
            batterySaver = getSystemService(PowerManager::class.java).isPowerSaveMode,
            queued = queue?.size() ?: 0,
            appVersion = packageManager.getPackageInfo(packageName, 0).longVersionCode,
        )
    }

    private fun battery(): Int? =
        getSystemService(BatteryManager::class.java)
            .getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
            .takeIf { it in 0..100 }

    private fun notifications() = getSystemService(NotificationManager::class.java)

    private fun note(): Notification {
        val sharing = state.sharing
        val now = System.currentTimeMillis()
        val (text, action) = when {
            sharing.recording(now) -> getString(R.string.location_on) to
                Notification.Action.Builder(null, getString(R.string.location_pause), self(PAUSE)).build()
            sharing.state == Sharing.PAUSED && sharing.untilMs != null -> getString(
                R.string.location_paused,
                DateFormat.getTimeInstance(DateFormat.SHORT).format(Date(sharing.untilMs)),
            ) to Notification.Action.Builder(null, getString(R.string.location_resume), self(RESUME)).build()
            else -> getString(R.string.location_off) to
                Notification.Action.Builder(null, getString(R.string.location_resume), self(RESUME)).build()
        }
        val open = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_location)
            .setContentTitle(getString(R.string.location_title))
            .setContentText(text)
            .setContentIntent(open)
            .addAction(action)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_SERVICE)
            .build()
    }

    private fun self(action: String): PendingIntent = PendingIntent.getService(
        this,
        action.hashCode(),
        Intent(this, LocationService::class.java).setAction(action),
        PendingIntent.FLAG_IMMUTABLE,
    )

    companion object {
        // One queue and one thread for the process, not per service run: a run that is stopping can
        // still have work queued, and two queues on one file would each rewrite it from their own copy.
        private val work = Executors.newSingleThreadExecutor()
        private var queue: FileFixQueue? = null
        private const val CHANNEL = "location"
        private const val NOTE = 0x10c
        private const val QUEUE = "fixes.ndjson"
        internal const val PREFS = "location"
        private const val PAUSE = "com.jbrain.app.location.PAUSE"
        private const val RESUME = "com.jbrain.app.location.RESUME"
        private const val TILES = "com.jbrain.app.location.TILES"
        private const val PAUSE_MS = 60 * 60_000L

        private fun granted(context: Context, permission: String) =
            context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

        /** Paired, let in by the owner, and allowed to know where the phone is. */
        fun allowed(context: Context): Boolean {
            val pairing = (context.applicationContext as App).pairing
            return pairing.confirmed && pairing.keyAlias != null && pairing.certificate != null &&
                (granted(context, Manifest.permission.ACCESS_FINE_LOCATION) ||
                    granted(context, Manifest.permission.ACCESS_COARSE_LOCATION))
        }

        /** Starts the tracker if it may run. From the background (a restart, an update) Android lets a
         * location service into the foreground only with leave to track all the time, and a service
         * started that never gets there takes the app down; so without that leave it waits for the
         * app to be opened. */
        fun start(context: Context, fromForeground: Boolean) {
            if (!allowed(context)) return
            if (!fromForeground && !granted(context, Manifest.permission.ACCESS_BACKGROUND_LOCATION)) return
            runCatching { context.startForegroundService(Intent(context, LocationService::class.java)) }
        }

        /** The leave to scan for Tiles, or the owner's switch, just changed: a running tracker
         * starts or stops the scan now. */
        fun tilesChanged(context: Context) {
            if (!allowed(context)) return
            runCatching {
                context.startForegroundService(Intent(context, LocationService::class.java).setAction(TILES))
            }
        }

        /** A pairing ended: nothing recorded for that box may go to the next one. */
        fun forget(context: Context) {
            context.stopService(Intent(context, LocationService::class.java))
            TileScan.forget(context)
            val file = File(context.filesDir, QUEUE)
            // On the queue's own thread, after anything a stopping service handed it.
            work.execute {
                queue = null
                FileFixQueue.delete(file)
            }
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit(commit = true) { clear() }
        }

        /** The motion sensor that wakes a still phone. The motion detector fires after about five
         * seconds of movement; significant motion waits for a change it is sure of, which in a car
         * came half a minute to three minutes into the drive, all of it missing from the track
         * (owner, 2026-12-28: a straight line leaving Titusville). Only a wake-up one-shot sensor
         * will do: anything else waits for the phone to wake on its own. A false wake, the phone
         * picked up and put down, costs about a minute of GPS ([SamplingPolicy.onMotion]). */
        fun motionSensor(sensors: SensorManager): Sensor? =
            listOf(Sensor.TYPE_MOTION_DETECT, Sensor.TYPE_SIGNIFICANT_MOTION).firstNotNullOfOrNull { type ->
                sensors.getDefaultSensor(type, true)?.takeIf { it.reportingMode == Sensor.REPORTING_MODE_ONE_SHOT }
            }

        fun channel(context: Context) {
            val channel = NotificationChannel(
                CHANNEL,
                context.getString(R.string.channel_location),
                NotificationManager.IMPORTANCE_LOW,
            )
            context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }
}

/** The tracker's memory, in its own preferences file. */
class PrefsTrackState(context: Context) : TrackState {
    private val prefs = context.getSharedPreferences(LocationService.PREFS, Context.MODE_PRIVATE)

    override var sharing: Sharing
        get() = read("state", "until") ?: Sharing.DEFAULT
        set(value) = write("state", "until", value)

    override var pending: Sharing?
        get() = read("pending", "pending_until")
        set(value) = write("pending", "pending_until", value)

    private fun read(stateKey: String, untilKey: String): Sharing? =
        prefs.getString(stateKey, null)?.let { Sharing(it, prefs.getLong(untilKey, -1).takeIf { at -> at >= 0 }) }

    private fun write(stateKey: String, untilKey: String, value: Sharing?) = prefs.edit(commit = true) {
        if (value == null) {
            remove(stateKey)
            remove(untilKey)
        } else {
            putString(stateKey, value.state)
            if (value.untilMs != null) putLong(untilKey, value.untilMs) else remove(untilKey)
        }
    }
}
