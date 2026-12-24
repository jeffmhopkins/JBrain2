package com.jbrain.app.watch

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import android.os.Handler
import android.os.Looper
import com.flyfishxu.kadb.Kadb
import com.flyfishxu.kadb.cert.KadbCert
import com.flyfishxu.kadb.cert.OkioFilePrivateKeyStore
import com.jbrain.app.App
import com.jbrain.app.Trail
import com.jbrain.app.notify.BoxLink
import com.jbrain.app.watch.AddWatch.Fix
import com.jbrain.app.watch.WatchSteps.Outcome
import java.io.File
import java.io.IOException
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.runBlocking
import okio.Path.Companion.toPath

/** The raw watch steps over wireless debugging, for both ways of walking them: the native Add a
 * watch ([AddWatchActivity]) and the box's own page through [WatchBridge] (docs/plans/ANDROID_APP_PLAN.md
 * design change 11). Finding the watch on the Wi-Fi, pairing with its six digits, installing the box's
 * watch build and handing over a pairing code are all it does: the commands are [WatchLink]'s fixed
 * few, never one a caller writes. Blocking, so each runs on a worker thread. */
class WatchWork(context: Context) : WatchSteps {
    private val context = context.applicationContext
    private val app get() = context as App
    private val trail by lazy { Trail.of(this.context) }
    private val nsd by lazy { this.context.getSystemService(NsdManager::class.java) }
    private val looking = mutableListOf<NsdManager.DiscoveryListener>()
    private val main = Handler(Looper.getMainLooper())

    /** The box over the phone's own key alone: the watch build is for enrolled devices, not sessions. */
    private val link by lazy { BoxLink({ app.path.dial() }, app::identity, app.ownerCa) }

    /** Every connect service seen, by host: which one is the watch is [WatchLink.connectTo]'s call. */
    val found = ConcurrentHashMap<String, WatchLink.Endpoint>()

    @Volatile var pairAt: WatchLink.Endpoint? = null
        private set

    @Volatile private var stopped = false
    private val toResolve = ArrayDeque<Pair<NsdServiceInfo, String>>()
    private var resolving = false

    init {
        // The adb key stays in this app and outlives a restart, so the watch is paired only once.
        KadbCert.configure(OkioFilePrivateKeyStore(File(this.context.noBackupFilesDir, "watch-adb-key.pem").absolutePath.toPath()))
    }

    fun onWifi(): Boolean {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        return cm.getNetworkCapabilities(cm.activeNetwork)?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
    }

    override fun hasLocalNetwork() =
        Build.VERSION.SDK_INT < 37 || context.checkSelfPermission(Manifest.permission.ACCESS_LOCAL_NETWORK) == PackageManager.PERMISSION_GRANTED

    /** The same Wi-Fi, and the watch seen on it. One that still knows this phone needs no pairing, but
     * only the watch this phone paired with before ([pinned]) or the address the owner typed is asked:
     * any device on the Wi-Fi can say yes to `echo ok`. Ok holds the host that still knows this phone,
     * or null when it is to be paired. */
    override fun wireless(typed: WatchLink.Endpoint?, pinned: String?): Outcome<String?> {
        if (!onWifi()) return Outcome.Failed(Fix.NOT_ON_WIFI)
        if (!hasLocalNetwork() && typed == null && pairAt == null) return Outcome.Failed(Fix.NO_LOCAL_NETWORK)
        val until = System.currentTimeMillis() + FIND_MS
        // A watch paired before is waited for by its own host, so another device seen first does not
        // send the owner to pair again for nothing.
        fun settled() = WatchLink.connectTo(typed, pinned, found) != null || pinned == null && (found.isNotEmpty() || pairAt != null)
        while (!settled() && System.currentTimeMillis() < until) Thread.sleep(POLL_MS)
        if (typed == null && found.isEmpty() && pairAt == null) return Outcome.Failed(Fix.WATCH_NOT_FOUND)
        val at = WatchLink.connectTo(typed, pinned, found)
        // Twice, and given time: a watch just woken can be slow to answer, and a miss here costs the
        // owner a whole new pairing.
        var why = if (at == null) (if (pinned == null) "no_paired_host" else "paired_host_not_seen") else ""
        val known = at != null && (1..2).any {
            runCatching {
                Kadb.create(at.host, at.port, CONNECT_MS, CONNECT_MS).use { it.shell("echo ok").output.trim() == "ok" }
            }.onFailure { why = it.javaClass.simpleName }.getOrDefault(false)
        }
        trail.note("watch.found", "paired" to known, "why" to why, "seen" to found.size)
        return Outcome.Ok(if (known) at?.host else null)
    }

    /** The watch's connect address, fixed for the whole step so a service that turns up meanwhile
     * changes nothing; waits a little for mDNS to see the paired host's. */
    override fun connect(typed: WatchLink.Endpoint?, pinned: String?): WatchLink.Endpoint? {
        val until = System.currentTimeMillis() + FIND_MS
        while (true) {
            WatchLink.connectTo(typed, pinned, found)?.let { return it }
            if (System.currentTimeMillis() >= until) return null
            Thread.sleep(POLL_MS)
        }
    }

    /** Nowhere to connect: not seen yet, or no pairing that says which device is the watch. */
    override fun notFound(typed: WatchLink.Endpoint?, pinned: String?) =
        if (pinned == null && typed == null) Fix.NOT_PAIRED else Fix.WATCH_NOT_FOUND

    /** The six digits, at the pairing address typed or seen. Ok holds the host the pairing proved is
     * the watch. */
    override fun pair(code: String, typed: WatchLink.Endpoint?): Outcome<String> {
        val digits = code.trim()
        if (!WatchLink.validCode(digits)) return Outcome.Failed(Fix.BAD_CODE)
        val at = typed ?: pairAt ?: return Outcome.Failed(Fix.PAIRING_NOT_FOUND)
        val paired = runCatching { runBlocking { Kadb.pair(at.host, at.port, digits) } }
            .onFailure { trail.failed("watch.pair_failed", it) }.isSuccess
        return if (paired) Outcome.Ok(at.host) else Outcome.Failed(Fix.PAIR_FAILED)
    }

    /** The newest signed watch app from the box, onto the watch at [at], then the right to install its
     * own builds (appops), which is how it updates itself from then on. [adding] a watch may uninstall
     * one signed elsewhere; an update keeps the watch's pairing, so it never does. Ok holds whether the
     * watch took that right. */
    override fun install(at: WatchLink.Endpoint, adding: Boolean, progress: WatchSteps.Progress): Outcome<Boolean> {
        progress.at(false, 0)
        val offered = try {
            link.send("GET", BoxAnswers.OFFERED).use { if (it.status == 200) BoxAnswers.offered(it.body.readNBytes(MAX_JSON).decodeToString()) else null }
                ?: return Outcome.Failed(Fix.NO_BUILD)
        } catch (e: IOException) {
            trail.failed("watch.box_failed", e)
            return Outcome.Failed(Fix.BOX_UNREACHABLE)
        }
        // A watch that already has this build only needs pairing: no 30 MB round trip to put the same
        // app on again (owner, 2026-12-24).
        val already = runCatching {
            Kadb.create(at.host, at.port, CONNECT_MS, SOCKET_MS).use { watch ->
                if (WatchLink.version(watch.shell(WatchLink.ASK_VERSION).output) != offered.version) return@use null
                if (WatchLink.size(watch.shell(WatchLink.ASK_SIZE).output) != offered.size) return@use null
                watch.shell(WatchLink.GRANT_INSTALL)
                WatchLink.granted(watch.shell(WatchLink.ASK_INSTALL).output)
            }
        }.getOrNull()
        if (already != null) {
            trail.note("watch.already_installed", "version" to offered.version, "self_update" to already)
            return Outcome.Ok(already)
        }
        // One at a time: the native walk and the page's each get their own name, so neither deletes
        // the other's half-written file.
        val apk = File(context.cacheDir, "jbrain-watch-${Thread.currentThread().id}.apk")
        try {
            link.send("GET", BoxAnswers.APK, readTimeoutMs = DOWNLOAD_MS).use { answer ->
                if (answer.status != 200) throw IOException("box answered ${answer.status}")
                apk.outputStream().use { out ->
                    val buffer = ByteArray(64 * 1024)
                    var got = 0L
                    while (true) {
                        val n = answer.body.read(buffer)
                        if (n < 0) break
                        got += n
                        if (got > offered.size) throw IOException("longer than offered")
                        out.write(buffer, 0, n)
                        progress.at(false, (got * 50 / offered.size).toInt())
                    }
                    if (got != offered.size) throw IOException("cut short")
                }
            }
        } catch (e: IOException) {
            apk.delete()
            trail.failed("watch.download_failed", e)
            return Outcome.Failed(Fix.BOX_UNREACHABLE)
        }
        progress.at(true, 60)
        return try {
            val granted = Kadb.create(at.host, at.port, CONNECT_MS, SOCKET_MS).use { watch ->
                // The old two-app watch build claims the same handover authority, so the installer
                // refuses this one (INSTALL_FAILED_CONFLICTING_PROVIDER) while it is still there.
                runCatching { watch.shell(WatchLink.REMOVE_OLD) }
                try {
                    watch.install(apk, "-r")
                } catch (e: Exception) {
                    // A watch being added keeps nothing worth a refusal; one being updated keeps its pairing.
                    if (!WatchLink.otherSigner(e.message) || !adding) throw e
                    if (!WatchLink.isWatch(watch.shell(WatchLink.ASK_KIND).output)) throw e
                    watch.uninstall(WatchLink.PACKAGE)
                    watch.install(apk)
                }
                progress.at(true, 90)
                val version = WatchLink.version(watch.shell(WatchLink.ASK_VERSION).output)
                if (version != offered.version) throw AddWatch.WrongVersion("the watch has version $version, not ${offered.version}")
                watch.shell(WatchLink.GRANT_INSTALL)
                val granted = WatchLink.granted(watch.shell(WatchLink.ASK_INSTALL).output)
                // Opened, it pairs itself with this phone (AutoPair) when it has no pairing yet.
                if (!adding) runCatching { watch.shell(WatchLink.OPEN_WATCH_APP) }
                granted
            }
            trail.note("watch.installed", "version" to offered.version, "self_update" to granted)
            Outcome.Ok(granted)
        } catch (e: Exception) {
            trail.failed("watch.install_failed", e)
            Outcome.Failed(AddWatch.installFix(e), e.message.orEmpty().take(80))
        } finally {
            apk.delete()
        }
    }

    /** [qr] (`/enroll/show`'s `qr_text`) to the watch app at [at], wiped first so a watch added again
     * joins rather than keeping its old pairing, with the box's home address beside it. */
    override fun handOver(at: WatchLink.Endpoint, qr: String): Outcome<Unit> = try {
        Kadb.create(at.host, at.port, CONNECT_MS, SOCKET_MS).use { watch ->
            if (!WatchLink.isWatch(watch.shell(WatchLink.ASK_KIND).output)) throw NotAWatch()
            watch.shell(WatchLink.CLEAR)
            // Clearing the app's data may take its ops with its permissions: the right to update
            // itself is given back, as the install gave it.
            watch.shell(WatchLink.GRANT_INSTALL)
            WatchHandOver.handOver(watch, qr, app.pairing.homeAddress)
        }
        trail.note("watch.code_handed_over")
        Outcome.Ok(Unit)
    } catch (e: NotAWatch) {
        trail.failed("watch.not_a_watch", e)
        Outcome.Failed(Fix.WATCH_NOT_FOUND)
    } catch (e: WatchHandOver.Refused) {
        trail.failed("watch.handover_refused", e)
        Outcome.Failed(Fix.HANDOVER_REFUSED, e.message.orEmpty().take(80))
    } catch (e: Exception) {
        trail.failed("watch.handover_failed", e)
        Outcome.Failed(Fix.WATCH_UNREACHABLE)
    }

    // ---- Finding the watch ----

    /** The watch announces both services on the Wi-Fi while its Wireless debugging screen is open.
     * A second call while looking does nothing; without the nearby-devices right nothing is seen, so
     * it waits to be called again once that is given. */
    @Synchronized
    override fun look() {
        if (looking.isNotEmpty() || !hasLocalNetwork()) return
        stopped = false
        // Wireless debugging takes new ports each time it is turned on: what an earlier look saw
        // would be dialled at once instead of waiting for the watch's new announcement.
        found.clear()
        pairAt = null
        listOf(WatchLink.PAIRING_SERVICE, WatchLink.CONNECT_SERVICE).forEach { type ->
            val listener = object : NsdManager.DiscoveryListener {
                override fun onServiceFound(info: NsdServiceInfo) = queue(info, type)
                override fun onServiceLost(info: NsdServiceInfo) = Unit
                override fun onDiscoveryStarted(serviceType: String) = Unit
                override fun onDiscoveryStopped(serviceType: String) = Unit
                override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) =
                    trail.note("watch.discovery_failed", "type" to serviceType, "code" to errorCode)
                override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) = Unit
            }
            looking += listener
            runCatching { nsd.discoverServices(type, NsdManager.PROTOCOL_DNS_SD, listener) }
        }
    }

    /** No more looking until [look] again. */
    @Synchronized
    override fun stop() {
        stopped = true
        looking.forEach { runCatching { nsd.stopServiceDiscovery(it) } }
        looking.clear()
    }

    /** API 33's NsdManager resolves one service at a time and refuses a second meanwhile, and the
     * watch announces two at once: so they wait their turn. */
    private fun queue(info: NsdServiceInfo, type: String) {
        synchronized(toResolve) {
            toResolve.addLast(info to type)
            if (resolving) return
            resolving = true
        }
        next()
    }

    private fun next() {
        val (info, type) = synchronized(toResolve) {
            // Stopped, the line is dropped and freed, so the next look resolves again.
            if (stopped) toResolve.clear()
            toResolve.removeFirstOrNull() ?: run {
                resolving = false
                return
            }
        }
        resolve(info, type)
    }

    @Suppress("DEPRECATION") // its replacement starts at API 34, and this app starts at 33
    private fun resolve(info: NsdServiceInfo, type: String) {
        nsd.resolveService(info, object : NsdManager.ResolveListener {
            override fun onResolveFailed(serviceInfo: NsdServiceInfo, errorCode: Int) {
                // Another app's resolve can hold the one slot too: this one goes back in line.
                if (errorCode == NsdManager.FAILURE_ALREADY_ACTIVE) {
                    main.postDelayed({ queue(info, type) }, RESOLVE_AGAIN_MS)
                }
                next()
            }

            override fun onServiceResolved(resolved: NsdServiceInfo) {
                // A link-local v6 address loses its scope here and would not connect; the v4 one does.
                (resolved.host as? java.net.Inet4Address)?.hostAddress?.let { host ->
                    val at = WatchLink.Endpoint(host, resolved.port)
                    if (type == WatchLink.PAIRING_SERVICE) pairAt = at else found[host] = at
                }
                next()
            }
        })
    }

    private class NotAWatch : Exception("not a watch")

    companion object {
        private const val FIND_MS = 10_000L
        private const val RESOLVE_AGAIN_MS = 500L
        private const val POLL_MS = 250L
        private const val CONNECT_MS = 10_000
        private const val SOCKET_MS = 120_000
        private const val DOWNLOAD_MS = 60_000
        private const val MAX_JSON = 4096
    }
}
