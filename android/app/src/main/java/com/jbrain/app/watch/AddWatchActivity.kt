package com.jbrain.app.watch

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import com.flyfishxu.kadb.Kadb
import com.flyfishxu.kadb.cert.KadbCert
import com.flyfishxu.kadb.cert.OkioFilePrivateKeyStore
import com.jbrain.app.App
import com.jbrain.app.R
import com.jbrain.app.Trail
import com.jbrain.app.notify.BoxLink
import com.jbrain.app.watch.AddWatch.Fix
import com.jbrain.app.watch.AddWatch.Step
import java.io.File
import java.io.IOException
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import kotlinx.coroutines.runBlocking
import okio.Path.Companion.toPath

/** Add a watch (docs/plans/WATCH_APP_PLAN.md W3), mock D's phone half
 * (docs/mocks/watch-app/d-logo.html): a bar of steps on top, one step a screen with a picture of the
 * watch's own menu and the item to tap outlined, Back and one button, and a plain fix in rose when a
 * step fails, the button then Try again. [AddWatch] is the walk; this does each step's work over
 * wireless debugging (Kadb, the watch found on the Wi-Fi by mDNS) and the box (the watch build, the
 * pairing code, Device settings → Phones & watch's list), and keeps where it stopped. Every step also goes to the
 * app's trail, so whoever is debugging sees it on the box. Opened by [open] with `update` (Ops →
 * Updates' Update the watch, or Done's button) it is "Update the watch": wireless debugging, and the
 * newest build from the box installed over the old one. */
class AddWatchActivity : Activity() {
    private val work = Executors.newSingleThreadExecutor { Thread(it, "watch").apply { isDaemon = true } }
    private val trail by lazy { Trail.of(this) }
    private val app get() = application as App
    private val prefs by lazy { getSharedPreferences("add_watch", Context.MODE_PRIVATE) }
    private val nsd by lazy { getSystemService(NsdManager::class.java) }
    private val looking = mutableListOf<NsdManager.DiscoveryListener>()

    /** The box over the phone's own key alone: the watch build is for enrolled devices, not sessions. */
    private val link by lazy { BoxLink({ app.path.dial() }, app::identity, app.ownerCa) }

    @Volatile private var walk = AddWatch.Walk()

    /** Bumped whenever the screen moves on by the owner's hand, so work for an old step that ends late
     * changes nothing. */
    @Volatile private var turn = 0

    /** The connect address the owner typed, read on the main thread when the button is tapped. */
    @Volatile private var typedAt: WatchLink.Endpoint? = null

    @Volatile private var pairAt: WatchLink.Endpoint? = null

    /** Every connect service seen, by host: which one is the watch is [WatchLink.connectTo]'s call. */
    private val found = ConcurrentHashMap<String, WatchLink.Endpoint>()
    private var words: List<String>? = null
    private var progress: Pair<Int, String>? = null

    private lateinit var column: LinearLayout
    private val code by lazy { field(R.string.watch_code_hint, InputType.TYPE_CLASS_NUMBER) }
    // One for each of wireless debugging's two addresses, which differ: pairing's and connecting's.
    private val pairAddress by lazy { field(R.string.watch_address_hint, InputType.TYPE_CLASS_TEXT) }
    private val address by lazy { field(R.string.watch_address_hint, InputType.TYPE_CLASS_TEXT) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // The adb key stays in this app and outlives a restart, so the watch is paired only once.
        KadbCert.configure(OkioFilePrivateKeyStore(File(noBackupFilesDir, "watch-adb-key.pem").absolutePath.toPath()))
        val saved = AddWatch.restore(prefs.all.mapNotNull { (k, v) -> (v as? String)?.let { k to it } }.toMap())
        // Exported for the launcher's shortcut, so any app may open this; only this app's own
        // The PWA knows the token that opens it on Update the watch.
        walk = AddWatch.opened(saved, update = intent.getStringExtra(UPDATE) == opener)
        column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(24), dp(20), dp(24))
        }
        setContentView(ScrollView(this).apply {
            // An app drawn over this one could otherwise steer the owner's taps on Pair and Send the code.
            filterTouchesWhenObscured = true
            setBackgroundColor(getColor(R.color.bg))
            isFillViewport = true
            addView(column)
            // Drawn edge to edge on API 35+: the bar of steps and the title sat under the status bar.
            setOnApplyWindowInsetsListener { view, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                WindowInsets.CONSUMED
            }
        })
        trail.note("watch.walk_opened", "mode" to walk.mode.name, "step" to walk.step.name, "done" to walk.done)
        draw()
        if (Build.VERSION.SDK_INT >= 37 && !hasLocalNetwork()) {
            requestPermissions(arrayOf(Manifest.permission.ACCESS_LOCAL_NETWORK), LOCAL)
        } else {
            look()
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        if (requestCode == LOCAL && grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) look()
    }

    override fun onDestroy() {
        gone = true
        looking.forEach { runCatching { nsd.stopServiceDiscovery(it) } }
        work.shutdownNow()
        super.onDestroy()
    }

    private fun hasLocalNetwork() =
        Build.VERSION.SDK_INT < 37 || checkSelfPermission(Manifest.permission.ACCESS_LOCAL_NETWORK) == PackageManager.PERMISSION_GRANTED

    // ---- The walk ----

    private fun set(next: AddWatch.Walk) {
        walk = next
        prefs.edit().clear().apply { AddWatch.save(next).forEach { (k, v) -> putString(k, v) } }.apply()
        draw()
    }

    /** From the worker: applied only if the owner has not moved on meanwhile. */
    private fun settle(asOf: Int, change: (AddWatch.Walk) -> AddWatch.Walk) = runOnUiThread {
        if (asOf != turn || isDestroyed) return@runOnUiThread
        progress = null
        val next = change(walk)
        next.fix?.let { trail.note("watch.step_failed", "step" to walk.step.name, "fix" to it.name) }
        if (next.at != walk.at || next.done != walk.done) trail.note("watch.step_passed", "step" to walk.step.name)
        set(next)
        trail.shipSoon()
    }

    private fun back() {
        turn++
        progress = null
        set(walk.back())
    }

    private fun primary() {
        if (walk.done) {
            turn++
            return set(if (walk.unpaired) walk.toPair() else walk.toUpdate())
        }
        val asOf = ++turn
        typedAt = WatchLink.parse(address.text.toString())
        set(walk.working())
        when (walk.step) {
            Step.DEVELOPER -> settle(asOf) { it.passed() }
            Step.WIRELESS -> work.execute { wireless(asOf) }
            Step.PAIR -> pair(asOf)
            Step.INSTALL -> work.execute { install(asOf) }
            Step.JOIN -> work.execute { join(asOf) }
            Step.WORDS -> work.execute { confirm(asOf) }
            Step.HELLO -> work.execute { hello(asOf) }
        }
    }

    // ---- What each step does ----

    private fun onWifi(): Boolean {
        val cm = getSystemService(ConnectivityManager::class.java)
        return cm.getNetworkCapabilities(cm.activeNetwork)?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
    }

    /** The same Wi-Fi, and the watch seen on it. One that still knows this phone needs no pairing, but
     * only the watch this phone paired with before (or the address the owner typed) is asked: any
     * device on the Wi-Fi can say yes to `echo ok`. */
    private fun wireless(asOf: Int) {
        if (!onWifi()) return settle(asOf) { it.failed(Fix.NOT_ON_WIFI) }
        val typed = typed()
        if (!hasLocalNetwork() && typed == null && pairAt == null) return settle(asOf) { it.failed(Fix.NO_LOCAL_NETWORK) }
        val pinned = walk.host
        val until = System.currentTimeMillis() + FIND_MS
        // A watch paired before is waited for by its own host, so another device seen first does not
        // send the owner to pair again for nothing.
        fun settled() = WatchLink.connectTo(typed, pinned, found) != null || pinned == null && (found.isNotEmpty() || pairAt != null)
        while (!settled() && System.currentTimeMillis() < until) Thread.sleep(POLL_MS)
        if (typed == null && found.isEmpty() && pairAt == null) return settle(asOf) { it.failed(Fix.WATCH_NOT_FOUND) }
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
        settle(asOf) { if (known && at != null) it.alreadyPaired(at.host) else it.passed() }
    }

    /** The watch's connect address, fixed for the whole step so a service that turns up meanwhile
     * changes nothing; waits a little for mDNS to see the paired host's. */
    private fun connect(): WatchLink.Endpoint? {
        val until = System.currentTimeMillis() + FIND_MS
        while (true) {
            WatchLink.connectTo(typed(), walk.host, found)?.let { return it }
            if (System.currentTimeMillis() >= until) return null
            Thread.sleep(POLL_MS)
        }
    }

    /** Nowhere to connect: not seen yet, or no pairing that says which device is the watch. */
    private fun notFound() = if (walk.host == null && typed() == null) Fix.NOT_PAIRED else Fix.WATCH_NOT_FOUND

    private fun pair(asOf: Int) {
        val digits = code.text.toString().trim()
        if (!WatchLink.validCode(digits)) return settle(asOf) { it.failed(Fix.BAD_CODE) }
        val at = WatchLink.parse(pairAddress.text.toString()) ?: pairAt ?: return settle(asOf) { it.failed(Fix.PAIRING_NOT_FOUND) }
        work.execute {
            val paired = runCatching { runBlocking { Kadb.pair(at.host, at.port, digits) } }
                .onFailure { trail.failed("watch.pair_failed", it) }.isSuccess
            settle(asOf) { if (paired) it.paired(at.host) else it.failed(Fix.PAIR_FAILED) }
            runOnUiThread { code.text.clear() }
        }
    }

    private fun show(asOf: Int, text: Int, percent: Int = -1) = show(asOf, getString(text), percent)

    private fun show(asOf: Int, text: String, percent: Int = -1) = runOnUiThread {
        if (asOf == turn) {
            progress = percent to text
            draw()
        }
    }

    /** The newest signed watch app from the box, onto the watch over wireless debugging, then the right
     * to install its own builds (appops), which is how it updates itself from then on. */
    private fun install(asOf: Int) {
        val at = connect() ?: return settle(asOf) { it.failed(notFound()) }
        show(asOf, R.string.watch_install_getting, 0)
        val offered = try {
            link.send("GET", BoxAnswers.OFFERED).use { if (it.status == 200) BoxAnswers.offered(it.body.readNBytes(MAX_JSON).decodeToString()) else null }
                ?: return settle(asOf) { it.failed(Fix.NO_BUILD) }
        } catch (e: IOException) {
            trail.failed("watch.box_failed", e)
            return settle(asOf) { it.failed(Fix.BOX_UNREACHABLE) }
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
            return settle(asOf) { it.installed(already) }
        }
        val apk = File(cacheDir, "jbrain-watch.apk")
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
                        show(asOf, R.string.watch_install_getting, (got * 50 / offered.size).toInt())
                    }
                    if (got != offered.size) throw IOException("cut short")
                }
            }
        } catch (e: IOException) {
            apk.delete()
            trail.failed("watch.download_failed", e)
            return settle(asOf) { it.failed(Fix.BOX_UNREACHABLE) }
        }
        show(asOf, R.string.watch_install_putting, 60)
        try {
            val granted = Kadb.create(at.host, at.port, CONNECT_MS, SOCKET_MS).use { watch ->
                // The old two-app watch build claims the same handover authority, so the installer
                // refuses this one (INSTALL_FAILED_CONFLICTING_PROVIDER) while it is still there.
                runCatching { watch.shell(WatchLink.REMOVE_OLD) }
                try {
                    watch.install(apk, "-r")
                } catch (e: Exception) {
                    // A watch being added keeps nothing worth a refusal; one being updated keeps its pairing.
                    if (!WatchLink.otherSigner(e.message) || walk.mode != AddWatch.Mode.ADD) throw e
                    watch.uninstall(WatchLink.PACKAGE)
                    watch.install(apk)
                }
                show(asOf, R.string.watch_install_putting, 90)
                val version = WatchLink.version(watch.shell(WatchLink.ASK_VERSION).output)
                if (version != offered.version) throw AddWatch.WrongVersion("the watch has version $version, not ${offered.version}")
                watch.shell(WatchLink.GRANT_INSTALL)
                val granted = WatchLink.granted(watch.shell(WatchLink.ASK_INSTALL).output)
                // Opened, it pairs itself with this phone (AutoPair) when it has no pairing yet.
                if (walk.mode == AddWatch.Mode.UPDATE) runCatching { watch.shell(WatchLink.OPEN_WATCH_APP) }
                granted
            }
            trail.note("watch.installed", "version" to offered.version, "self_update" to granted)
            settle(asOf) { it.installed(granted) }
        } catch (e: Exception) {
            trail.failed("watch.install_failed", e)
            failure = e.message.orEmpty().take(80)
            settle(asOf) { it.failed(AddWatch.installFix(e)) }
        } finally {
            apk.delete()
        }
    }

    @Volatile private var failure = ""

    /** A fresh pairing code from the box, handed to the watch app (wiped first, so a watch added again
     * joins rather than keeping its old pairing), then Device settings → Phones & watch watched for the watch that
     * joins with it. */
    private fun join(asOf: Int) {
        val at = connect() ?: return settle(asOf) { it.failed(notFound()) }
        val before = try {
            devices()?.map { it.id }?.toSet() ?: return settle(asOf) { it.failed(Fix.BOX_UNREACHABLE) }
        } catch (e: IOException) {
            return settle(asOf) { it.failed(Fix.BOX_UNREACHABLE) }
        }
        val qr = try {
            val (status, body) = app.box.call("POST", BoxAnswers.SHOW, "{}")
            when (status) {
                200 -> BoxAnswers.qrText(body) ?: return settle(asOf) { it.failed(Fix.NO_CODE) }
                409 -> return settle(asOf) { it.failed(Fix.PHONE_WAITING) }
                else -> return settle(asOf) { it.failed(Fix.NO_CODE) }
            }
        } catch (e: IOException) {
            trail.failed("watch.code_failed", e)
            return settle(asOf) { it.failed(Fix.BOX_UNREACHABLE) }
        }
        forget(asOf)
        try {
            Kadb.create(at.host, at.port, CONNECT_MS, SOCKET_MS).use { watch ->
                watch.shell(WatchLink.CLEAR)
                // Clearing the app's data may take its ops with its permissions: the right to update
                // itself is given back, as the install gave it.
                watch.shell(WatchLink.GRANT_INSTALL)
                WatchHandOver.handOver(watch, qr, app.pairing.homeAddress)
            }
        } catch (e: WatchHandOver.Refused) {
            trail.failed("watch.handover_refused", e)
            failure = e.message.orEmpty().take(80)
            return settle(asOf) { it.failed(Fix.HANDOVER_REFUSED) }
        } catch (e: Exception) {
            trail.failed("watch.handover_failed", e)
            return settle(asOf) { it.failed(Fix.WATCH_UNREACHABLE) }
        }
        trail.note("watch.code_handed_over")
        show(asOf, getString(R.string.watch_join_waiting))
        val until = System.currentTimeMillis() + JOIN_MS
        while (System.currentTimeMillis() < until && asOf == turn) {
            Thread.sleep(JOIN_POLL_MS)
            val found = runCatching { devices() }.getOrNull()?.let { BoxAnswers.joined(it, before) } ?: continue
            runOnUiThread { words = found.words }
            return settle(asOf) { it.joined(found.id) }
        }
        settle(asOf) { it.failed(Fix.NOT_JOINED) }
    }

    /** Saved before the wipe, not after: the app can be closed mid-join. Only once the box has handed
     * out a code, so a join that fails before it leaves an enrolled watch known. */
    private fun forget(asOf: Int) {
        val saved = java.util.concurrent.CountDownLatch(1)
        runOnUiThread {
            if (asOf == turn && !isDestroyed) set(walk.wiped())
            saved.countDown()
        }
        saved.await()
    }

    private fun devices(): List<BoxAnswers.Device>? {
        val (status, body) = app.box.call("GET", BoxAnswers.DEVICES)
        return if (status == 200) BoxAnswers.devices(body) else null
    }

    /** The words the box has for the watch, to compare with the watch's own. */
    private fun loadWords() {
        val id = walk.watchId ?: return
        work.execute {
            val found = runCatching { devices() }.getOrNull()?.firstOrNull { it.id == id }
            runOnUiThread {
                words = found?.words
                if (found != null && walk.step == Step.WORDS) draw()
            }
        }
    }

    private fun confirm(asOf: Int) {
        val id = walk.watchId ?: return settle(asOf) { it.checked() }
        val status = runCatching { app.box.call("POST", BoxAnswers.confirm(id)).first }.getOrNull()
        settle(asOf) {
            when (status) {
                204 -> it.passed()
                404 -> it.failed(Fix.NOT_WAITING)
                else -> it.failed(Fix.CONFIRM_FAILED)
            }
        }
    }

    /** The box has had the watch over the owner site: it is talking to the box on its own. */
    private fun hello(asOf: Int) {
        val id = walk.watchId ?: return settle(asOf) { it.checked() }
        val seen = AddWatch.waitForHello(
            AddWatch.HELLO_MS, AddWatch.HELLO_POLL_MS, System::currentTimeMillis, Thread::sleep,
            asked = { asOf == turn },
        ) { runCatching { devices() }.getOrNull()?.firstOrNull { it.id == id }?.heardSinceConfirmed == true }
        settle(asOf) { if (seen) it.passed() else it.failed(Fix.NOT_HEARD) }
    }

    private fun typed(): WatchLink.Endpoint? = typedAt

    // ---- Finding the watch ----

    @Volatile private var gone = false
    private val main by lazy { Handler(mainLooper) }
    private val toResolve = ArrayDeque<Pair<NsdServiceInfo, String>>()
    private var resolving = false

    /** The watch announces both services on the Wi-Fi while its Wireless debugging screen is open. */
    private fun look() {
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
            toResolve.removeFirstOrNull() ?: run {
                resolving = false
                return
            }
        }
        if (gone) return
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

    // ---- The screen ----

    private class Shown(val where: Int, val title: Int, val body: Int, val button: Int, val menu: List<Int> = emptyList(), val hit: Int = -1)

    private fun shown(step: Step): Shown = when (step) {
        Step.DEVELOPER -> Shown(
            R.string.watch_where_watch, R.string.watch_developer_title, R.string.watch_developer_body, R.string.watch_developer_button,
            listOf(R.string.watch_menu_about, R.string.watch_menu_versions, R.string.watch_menu_build), 2,
        )
        Step.WIRELESS -> Shown(
            R.string.watch_where_watch, R.string.watch_wireless_title,
            if (walk.mode == AddWatch.Mode.UPDATE) R.string.watch_wireless_update_body else R.string.watch_wireless_body,
            R.string.watch_wireless_button,
            listOf(R.string.watch_menu_adb, R.string.watch_menu_wireless, R.string.watch_menu_bluetooth), 1,
        )
        Step.PAIR -> Shown(
            R.string.watch_where_both, R.string.watch_pair_title, R.string.watch_pair_body, R.string.watch_pair_button,
            listOf(R.string.watch_menu_pair_new, R.string.watch_menu_paired), 0,
        )
        Step.INSTALL -> Shown(R.string.watch_where_here, R.string.watch_install_title, R.string.watch_install_body, R.string.watch_install_button)
        Step.JOIN -> Shown(
            R.string.watch_where_home, R.string.watch_join_title, R.string.watch_join_body, R.string.watch_join_button,
            listOf(R.string.watch_menu_join_title, R.string.watch_menu_join), 1,
        )
        Step.WORDS -> Shown(R.string.watch_where_both, R.string.watch_words_title, R.string.watch_words_body, R.string.watch_words_button)
        Step.HELLO -> Shown(R.string.watch_where_watch, R.string.watch_hello_title, R.string.watch_hello_body, R.string.watch_hello_button)
    }

    private fun fixText(fix: Fix): String = when (fix) {
        Fix.NOT_ON_WIFI -> getString(R.string.watch_fix_not_on_wifi)
        Fix.NO_LOCAL_NETWORK -> getString(R.string.watch_fix_no_local_network)
        Fix.WATCH_NOT_FOUND -> getString(R.string.watch_fix_watch_not_found)
        Fix.BAD_CODE -> getString(R.string.watch_fix_bad_code)
        Fix.PAIRING_NOT_FOUND -> getString(R.string.watch_fix_pairing_not_found)
        Fix.PAIR_FAILED -> getString(R.string.watch_fix_pair_failed)
        Fix.NOT_PAIRED -> getString(R.string.watch_fix_not_paired)
        Fix.WATCH_UNREACHABLE -> getString(R.string.watch_fix_watch_unreachable)
        Fix.NO_BUILD -> getString(R.string.watch_fix_no_build)
        Fix.BOX_UNREACHABLE -> getString(R.string.watch_fix_box_unreachable)
        Fix.INSTALL_FAILED -> getString(R.string.watch_fix_install_failed, failure)
        Fix.OTHER_SIGNER -> getString(R.string.watch_fix_other_signer)
        Fix.OLD_APP -> getString(R.string.watch_fix_old_app)
        Fix.PHONE_WAITING -> getString(R.string.watch_fix_phone_waiting)
        Fix.NO_CODE -> getString(R.string.watch_fix_no_code)
        Fix.NOT_JOINED -> getString(R.string.watch_fix_not_joined)
        Fix.HANDOVER_REFUSED -> getString(R.string.watch_fix_handover_refused, failure)
        Fix.NOT_WAITING -> getString(R.string.watch_fix_not_waiting)
        Fix.CONFIRM_FAILED -> getString(R.string.watch_fix_confirm_failed)
        Fix.NOT_HEARD -> getString(R.string.watch_fix_not_heard)
    }

    private fun draw() {
        column.removeAllViews()
        column.addView(bar())
        if (walk.done) return drawDone()
        val s = shown(walk.step)
        column.addView(text(getString(R.string.watch_kicker, walk.at + 1, walk.count, getString(s.where)), 11f, R.color.text_2))
        column.addView(text(getString(s.title), 20f, R.color.text, bold = true), spaced(10))
        if (walk.welcomeBack) column.addView(note(AddWatch.welcome(walk.at), R.color.green, R.color.green_tint), spaced(8))
        if (s.menu.isNotEmpty()) column.addView(watchMenu(s.menu, s.hit), centered(150))
        column.addView(text(getString(s.body), 14f, R.color.text_2), spaced(8))
        when (walk.step) {
            Step.PAIR -> {
                column.addView(detach(code), spaced(8))
                if (walk.fix == Fix.PAIRING_NOT_FOUND || pairAt == null && walk.fix != null) column.addView(detach(pairAddress), spaced(4))
            }
            Step.WIRELESS, Step.INSTALL, Step.JOIN ->
                if (walk.fix == Fix.WATCH_NOT_FOUND || walk.fix == Fix.NO_LOCAL_NETWORK) column.addView(detach(address), spaced(4))
            Step.WORDS -> {
                val shownWords = words
                if (shownWords == null) loadWords()
                column.addView(wordsBox(shownWords), spaced(8))
            }
            else -> Unit
        }
        progress?.let { (percent, line) ->
            column.addView(text(line, 13f, R.color.text_2), spaced(10))
            if (percent >= 0) column.addView(ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
                max = 100
                this.progress = percent
            }, spaced(4))
        }
        walk.fix?.let { column.addView(note(fixText(it), R.color.rose, R.color.rose_tint), spaced(12)) }
        column.addView(View(this), LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        column.addView(foot(
            back = if (walk.at > 0) getString(R.string.watch_back) else null,
            button = getString(if (walk.fix != null) R.string.watch_try_again else s.button),
            busy = walk.busy,
        ))
    }

    private fun drawDone() {
        if (walk.unpaired) {
            column.addView(text(getString(R.string.watch_unpaired_title), 20f, R.color.text, bold = true), spaced(10))
            column.addView(note(getString(R.string.watch_unpaired_note), R.color.rose, R.color.rose_tint), spaced(8))
            column.addView(text(getString(R.string.watch_unpaired_body), 14f, R.color.text_2), spaced(8))
            column.addView(View(this), LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
            column.addView(foot(back = getString(R.string.watch_done_again), button = getString(R.string.watch_unpaired_button), busy = false, again = true))
            return
        }
        val update = walk.mode == AddWatch.Mode.UPDATE
        column.addView(text(getString(if (update) R.string.watch_updated_title else R.string.watch_done_title), 20f, R.color.text, bold = true), spaced(10))
        column.addView(note(getString(if (update) R.string.watch_updated_ok else R.string.watch_done_ok), R.color.green, R.color.green_tint), spaced(8))
        val then = when (walk.selfUpdate) {
            true -> R.string.watch_done_self
            false -> R.string.watch_done_phone
            null -> R.string.watch_done_unknown
        }
        column.addView(text(getString(then), 14f, R.color.text_2), spaced(8))
        column.addView(View(this), LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        column.addView(foot(back = getString(R.string.watch_done_again), button = getString(R.string.watch_done_update), busy = false, again = true))
    }

    private fun bar() = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        walk.bar().forEach { b ->
            addView(View(context).apply {
                background = rounded(
                    when (b) {
                        AddWatch.Bar.DONE -> R.color.green
                        AddWatch.Bar.NOW -> R.color.steel
                        AddWatch.Bar.TO_DO -> R.color.surface_2
                    },
                    2,
                )
            }, LinearLayout.LayoutParams(0, dp(4), 1f).apply { marginEnd = dp(4) })
        }
        setPadding(0, 0, 0, dp(6))
    }

    /** A picture of the watch's own screen: its menu items, with the one to tap outlined. */
    private fun watchMenu(items: List<Int>, hit: Int) = FrameLayout(this).apply {
        background = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor(0xFF000000.toInt())
            setStroke(dp(6), 0xFF2A2C30.toInt())
        }
        addView(LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            items.forEachIndexed { i, item ->
                addView(TextView(context).apply {
                    text = getString(item)
                    textSize = 11f
                    setTextColor(getColor(if (i == hit) R.color.text else R.color.text_2))
                    setPadding(dp(8), dp(5), dp(8), dp(5))
                    background = rounded(R.color.surface_2, 10, outline = i == hit)
                }, LinearLayout.LayoutParams(dp(110), WRAP_CONTENT).apply { topMargin = dp(5) })
            }
        }, FrameLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT, Gravity.CENTER))
    }

    private fun wordsBox(found: List<String>?) = text(
        found?.chunked(3)?.joinToString("\n") { it.joinToString(" · ") } ?: getString(R.string.watch_words_loading),
        15f,
        R.color.text,
    ).apply {
        typeface = Typeface.MONOSPACE
        gravity = Gravity.CENTER
        setPadding(dp(10), dp(10), dp(10), dp(10))
        background = rounded(R.color.surface_2, 10)
    }

    private fun foot(back: String?, button: String, busy: Boolean, again: Boolean = false) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        setPadding(0, dp(16), 0, 0)
        addView(Button(context, null, android.R.attr.borderlessButtonStyle).apply {
            text = back.orEmpty()
            isAllCaps = false
            visibility = if (back == null) View.INVISIBLE else View.VISIBLE
            setTextColor(getColor(R.color.text_2))
            setOnClickListener {
                if (again) {
                    turn++
                    words = null
                    set(walk.startOver())
                } else {
                    back()
                }
            }
        })
        addView(View(context), LinearLayout.LayoutParams(0, 1, 1f))
        addView(Button(context).apply {
            text = button
            isAllCaps = false
            isEnabled = !busy
            alpha = if (busy) 0.5f else 1f
            setTextColor(getColor(R.color.bg))
            background = rounded(R.color.steel, 10)
            setPadding(dp(16), 0, dp(16), 0)
            setOnClickListener { primary() }
        })
    }

    private fun note(words: String, color: Int, tint: Int) = text(words, 13f, color).apply {
        setPadding(dp(10), dp(10), dp(10), dp(10))
        background = rounded(tint, 12)
    }

    private fun rounded(color: Int, radius: Int, outline: Boolean = false) = GradientDrawable().apply {
        setColor(getColor(color))
        cornerRadius = dp(radius).toFloat()
        if (outline) setStroke(dp(2), getColor(R.color.steel))
    }

    private fun text(words: String, size: Float, color: Int, bold: Boolean = false) = TextView(this).apply {
        text = words
        textSize = size
        setTextColor(getColor(color))
        if (bold) typeface = Typeface.DEFAULT_BOLD
        setLineSpacing(0f, 1.25f)
    }

    private fun field(hint: Int, type: Int) = EditText(this).apply {
        setHint(hint)
        inputType = type
        setSingleLine()
        setTextColor(getColor(R.color.text))
        setHintTextColor(getColor(R.color.text_2))
    }

    /** The fields keep what was typed across redraws, so they move from one drawing to the next. */
    private fun detach(view: View): View {
        (view.parent as? LinearLayout)?.removeView(view)
        return view
    }

    private fun spaced(top: Int) = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(top) }

    private fun centered(size: Int) = LinearLayout.LayoutParams(dp(size), dp(size)).apply {
        gravity = Gravity.CENTER_HORIZONTAL
        topMargin = dp(12)
        bottomMargin = dp(6)
    }

    private fun dp(n: Int) = (n * resources.displayMetrics.density).toInt()

    companion object {
        /** Opens on "Update the watch" rather than where the walk stopped, given [opener]. */
        private const val UPDATE = "com.jbrain.app.watch.UPDATE"

        /** Known to this process alone, so no other app can choose which walk opens. */
        private val opener = UUID.randomUUID().toString()

        private const val LOCAL = 1
        private const val FIND_MS = 10_000L
        private const val RESOLVE_AGAIN_MS = 500L
        private const val POLL_MS = 250L
        private const val CONNECT_MS = 10_000
        private const val SOCKET_MS = 120_000
        private const val DOWNLOAD_MS = 60_000
        /** The box's pairing window. */
        private const val JOIN_MS = 5 * 60_000L
        private const val JOIN_POLL_MS = 3_000L
        private const val MAX_JSON = 4096

        fun open(context: Context, update: Boolean = false) {
            val intent = Intent(context, AddWatchActivity::class.java)
            if (update) intent.putExtra(UPDATE, opener)
            if (context !is Activity) intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(intent)
        }
    }
}
