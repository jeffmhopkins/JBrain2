package com.jbrain.app.watch

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.flyfishxu.kadb.Kadb
import com.flyfishxu.kadb.cert.KadbCert
import com.flyfishxu.kadb.cert.OkioFilePrivateKeyStore
import com.jbrain.app.R
import com.jbrain.app.Trail
import java.io.File
import java.util.concurrent.Executors
import kotlinx.coroutines.runBlocking
import okio.Path.Companion.toPath

/** Watch test (docs/plans/WATCH_APP_PLAN.md, wave 0), opened from the app icon's long-press menu:
 * walks the owner through Wear OS's wireless debugging, pairs with the watch, installs the watch
 * test build this app carries, lets it install its own update, and reads back what it found. Every
 * step and answer also goes to the app's trail, so whoever is debugging sees them on the box. */
class WatchSetupActivity : Activity() {
    private val work = Executors.newSingleThreadExecutor { Thread(it, "watch").apply { isDaemon = true } }
    private val trail by lazy { Trail.of(this) }
    private lateinit var status: TextView
    private lateinit var pairAt: EditText
    private lateinit var connectAt: EditText
    private lateinit var code: EditText
    private val nsd by lazy { getSystemService(NsdManager::class.java) }
    private val looking = mutableListOf<NsdManager.DiscoveryListener>()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // The adb key stays in this app and outlives a restart, so the watch is paired only once.
        KadbCert.configure(OkioFilePrivateKeyStore(File(noBackupFilesDir, "watch-adb-key.pem").absolutePath.toPath()))

        status = text(getString(R.string.watch_looking), 15f, R.color.text)
        pairAt = field(R.string.watch_pair_at, InputType.TYPE_CLASS_TEXT)
        connectAt = field(R.string.watch_connect_at, InputType.TYPE_CLASS_TEXT)
        code = field(R.string.watch_code, InputType.TYPE_CLASS_NUMBER)

        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(28), dp(20), dp(28))
            addView(text(getString(R.string.watch_title), 22f, R.color.text, bold = true))
            addView(text(getString(R.string.watch_intro), 15f, R.color.text_2))
            step(R.string.watch_step_1)
            step(R.string.watch_step_2)
            step(R.string.watch_step_3)
            addView(code)
            addView(pairAt)
            addView(button(R.string.watch_pair) { pair() })
            step(R.string.watch_step_4)
            addView(connectAt)
            addView(button(R.string.watch_install) { install() })
            step(R.string.watch_step_5)
            addView(button(R.string.watch_read) { readResults() })
            addView(status, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(20) })
        }
        setContentView(ScrollView(this).apply {
            setBackgroundColor(getColor(R.color.bg))
            addView(column)
        })
        trail.note("watch.setup_opened")

        if (Build.VERSION.SDK_INT >= 37 &&
            checkSelfPermission(Manifest.permission.ACCESS_LOCAL_NETWORK) != PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf(Manifest.permission.ACCESS_LOCAL_NETWORK), LOCAL)
        } else {
            look()
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        if (requestCode != LOCAL) return
        if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) look()
        else say(getString(R.string.watch_no_local))
    }

    override fun onDestroy() {
        looking.forEach { runCatching { nsd.stopServiceDiscovery(it) } }
        work.shutdownNow()
        super.onDestroy()
    }

    /** The watch announces both services on the Wi-Fi while its screen is open; each found one
     * fills its box, which the owner can still type over. */
    private fun look() {
        listOf(WatchLink.PAIRING_SERVICE to pairAt, WatchLink.CONNECT_SERVICE to connectAt).forEach { (type, box) ->
            val listener = object : NsdManager.DiscoveryListener {
                override fun onServiceFound(info: NsdServiceInfo) = resolve(info, box)
                override fun onServiceLost(info: NsdServiceInfo) = Unit
                override fun onDiscoveryStarted(serviceType: String) = Unit
                override fun onDiscoveryStopped(serviceType: String) = Unit
                override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) =
                    trail.note("watch.discovery_failed", "type" to serviceType, "code" to errorCode)
                override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) = Unit
            }
            looking += listener
            nsd.discoverServices(type, NsdManager.PROTOCOL_DNS_SD, listener)
        }
    }

    @Suppress("DEPRECATION") // its replacement starts at API 34, and this app starts at 33
    private fun resolve(info: NsdServiceInfo, box: EditText) {
        nsd.resolveService(info, object : NsdManager.ResolveListener {
            override fun onResolveFailed(serviceInfo: NsdServiceInfo, errorCode: Int) = Unit
            override fun onServiceResolved(found: NsdServiceInfo) {
                // A link-local v6 address loses its scope here and would not connect; the v4 one does.
                val host = (found.host as? java.net.Inet4Address)?.hostAddress ?: return
                val at = WatchLink.Endpoint(host, found.port).toString()
                runOnUiThread {
                    box.setText(at)
                    say(getString(R.string.watch_found))
                }
            }
        })
    }

    private fun pair() {
        val at = WatchLink.parse(pairAt.text.toString()) ?: return say(getString(R.string.watch_bad_address))
        val digits = code.text.toString().trim()
        if (!WatchLink.validCode(digits)) return say(getString(R.string.watch_bad_code))
        say(getString(R.string.watch_pairing))
        work.execute {
            runCatching { runBlocking { Kadb.pair(at.host, at.port, digits) } }
                .onSuccess {
                    trail.note("watch.paired")
                    say(getString(R.string.watch_paired))
                }
                .onFailure {
                    trail.failed("watch.pair_failed", it)
                    say(getString(R.string.watch_pair_failed, it.message.orEmpty()))
                }
            trail.shipSoon()
        }
    }

    private fun install() {
        val at = WatchLink.parse(connectAt.text.toString()) ?: return say(getString(R.string.watch_bad_address))
        say(getString(R.string.watch_installing))
        work.execute {
            runCatching {
                val apk = File(cacheDir, "watch-spike.apk")
                assets.open(WatchLink.ASSET).use { input -> apk.outputStream().use(input::copyTo) }
                Kadb.create(at.host, at.port, CONNECT_MS, SOCKET_MS).use { watch ->
                    // Each CI run signs the test build with a fresh debug key, so a newer phone build
                    // could not install over the old one.
                    runCatching { watch.uninstall(WatchLink.PACKAGE) }
                    watch.install(apk)
                    val grant = watch.shell(WatchLink.GRANT_INSTALL)
                    trail.note("watch.installed", "grant_exit" to grant.exitCode, "grant" to grant.allOutput.take(80))
                    watch.shell(WatchLink.OPEN)
                }
                apk.delete()
            }.onSuccess {
                say(getString(R.string.watch_installed))
            }.onFailure {
                trail.failed("watch.install_failed", it)
                say(getString(R.string.watch_install_failed, it.message.orEmpty()))
            }
            trail.shipSoon()
        }
    }

    private fun readResults() {
        val at = WatchLink.parse(connectAt.text.toString()) ?: return say(getString(R.string.watch_bad_address))
        work.execute {
            runCatching {
                Kadb.create(at.host, at.port, CONNECT_MS, SOCKET_MS).use { WatchLink.results(it.shell(WatchLink.READ_RESULTS).output) }
            }.onSuccess { found ->
                trail.note("watch.results", *found.entries.take(MAX_RESULTS).map { it.key to it.value }.toTypedArray())
                say(if (found.isEmpty()) getString(R.string.watch_no_results) else found.entries.joinToString("\n") { "${it.key}: ${it.value}" })
            }.onFailure {
                trail.failed("watch.read_failed", it)
                say(getString(R.string.watch_read_failed, it.message.orEmpty()))
            }
            trail.shipSoon()
        }
    }

    private fun say(words: String) = runOnUiThread { status.text = words }

    private fun LinearLayout.step(words: Int) =
        addView(text(getString(words), 16f, R.color.text), LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(20) })

    private fun text(words: String, size: Float, color: Int, bold: Boolean = false) = TextView(this).apply {
        text = words
        textSize = size
        setTextColor(getColor(color))
        if (bold) typeface = Typeface.DEFAULT_BOLD
        setPadding(0, dp(4), 0, dp(4))
    }

    private fun field(hint: Int, type: Int) = EditText(this).apply {
        setHint(hint)
        inputType = type
        setSingleLine()
        setTextColor(getColor(R.color.text))
    }

    private fun button(label: Int, run: () -> Unit) = Button(this).apply {
        setText(label)
        isAllCaps = false
        setOnClickListener { run() }
    }

    private fun dp(n: Int) = (n * resources.displayMetrics.density).toInt()

    private companion object {
        const val LOCAL = 1
        const val CONNECT_MS = 10_000
        const val SOCKET_MS = 120_000
        const val MAX_RESULTS = 12
    }
}

