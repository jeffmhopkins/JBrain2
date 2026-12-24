package com.jbrain.app.dictate

import android.Manifest
import android.app.Activity
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.provider.Settings
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowInsets
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.content.ContextCompat
import com.jbrain.app.Downloads
import com.jbrain.app.R
import com.jbrain.app.Trail
import com.jbrain.app.dictate.HeliBoard.Step
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.OutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/** Device settings → This phone → Phone keyboard: HeliBoard installed and set up, with JBrain's voice
 * typing behind its mic key. Each step reads the phone afresh whenever the screen shows, since most
 * are done in Android's own settings and the owner comes back here after. What Android insists on
 * asking (installing another app, turning a keyboard on, picking one) it still asks; this links
 * straight to each place. */
class KeyboardActivity : Activity() {
    private val work = Executors.newSingleThreadExecutor { Thread(it, "keyboard").apply { isDaemon = true } }
    private val trail by lazy { Trail.of(this) }
    private lateinit var column: LinearLayout

    @Volatile private var latest: HeliBoard.Release? = null
    @Volatile private var busy: Step? = null
    @Volatile private var problem: Pair<Step, String>? = null
    @Volatile private var swipeSaved = false

    private val installed = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
                PackageInstaller.STATUS_PENDING_USER_ACTION ->
                    intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)?.let(::startActivity)
                PackageInstaller.STATUS_SUCCESS -> {
                    trail.note("keyboard.installed")
                    done(Step.INSTALL)
                }
                else -> {
                    trail.note("keyboard.install_failed", "status" to status)
                    failed(Step.INSTALL, getString(R.string.keyboard_install_failed))
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(24), dp(20), dp(24))
        }
        setContentView(ScrollView(this).apply {
            // An app drawn over this one could otherwise steer the owner's tap on Install.
            filterTouchesWhenObscured = true
            setBackgroundColor(getColor(R.color.bg))
            addView(column)
            setOnApplyWindowInsetsListener { view, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                WindowInsets.CONSUMED
            }
        })
        ContextCompat.registerReceiver(this, installed, IntentFilter(ACTION), ContextCompat.RECEIVER_NOT_EXPORTED)
        trail.note("keyboard.opened")
        work.execute {
            latest = runCatching { HeliBoard.release(get(HeliBoard.RELEASES, MAX_JSON).decodeToString()) }
                .onFailure { trail.failed("keyboard.release_failed", it) }.getOrNull()
            runOnUiThread(::draw)
        }
    }

    override fun onResume() {
        super.onResume()
        draw()
    }

    override fun onDestroy() {
        unregisterReceiver(installed)
        work.shutdownNow()
        super.onDestroy()
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) = draw()

    // ---- What the phone has ----

    private fun phone(): HeliBoard.Phone {
        val imm = getSystemService(InputMethodManager::class.java)
        val info = runCatching { packageManager.getPackageInfo(HeliBoard.PACKAGE, PackageManager.GET_SIGNING_CERTIFICATES) }.getOrNull()
        val signers = info?.signingInfo?.apkContentsSigners?.map { it.toByteArray() }.orEmpty()
        val enabled = imm.enabledInputMethodList
        val mine = ComponentName(this, DictateIme::class.java).flattenToShortString()
        val default = Settings.Secure.getString(contentResolver, Settings.Secure.DEFAULT_INPUT_METHOD).orEmpty()
        val otherVoice = enabled.filter { imi ->
            imi.packageName != packageName && imm.getEnabledInputMethodSubtypeList(imi, true).any { it.mode == "voice" }
        }.map { it.loadLabel(packageManager).toString() }
        return HeliBoard.Phone(
            installed = info?.versionName,
            genuine = HeliBoard.signedByHeliBoard(signers),
            heliEnabled = enabled.any { it.packageName == HeliBoard.PACKAGE },
            voiceEnabled = enabled.any { it.id == mine || it.component.flattenToShortString() == mine },
            heliDefault = default.startsWith(HeliBoard.PACKAGE + "/"),
            otherVoice = otherVoice,
            mic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED,
        )
    }

    // ---- Drawing ----

    private fun draw() {
        if (isDestroyed) return
        val p = phone()
        val todo = HeliBoard.todo(p)
        column.removeAllViews()
        column.addView(text(getString(R.string.keyboard_title), 24f, R.color.text, bold = true))
        column.addView(text(getString(if (todo.isEmpty()) R.string.keyboard_ready else R.string.keyboard_intro), 15f, R.color.text_2), spaced(8))

        val next = latest
        val installWords = when {
            p.installed == null -> getString(R.string.keyboard_install_none)
            !p.genuine -> getString(R.string.keyboard_install_other)
            next != null && newer(next.version, p.installed) -> getString(R.string.keyboard_install_update, p.installed, next.version)
            else -> getString(R.string.keyboard_install_done, p.installed)
        }
        val installLabel = when {
            p.installed == null || !p.genuine -> R.string.keyboard_install
            next != null && newer(next.version, p.installed) -> R.string.keyboard_update
            else -> null
        }
        step(Step.INSTALL, R.string.keyboard_step_install, installWords, Step.INSTALL !in todo, installLabel?.let { it to ::install })
        step(
            Step.ENABLE, R.string.keyboard_step_enable, getString(R.string.keyboard_enable_body), Step.ENABLE !in todo,
            R.string.keyboard_open_settings to { open(Settings.ACTION_INPUT_METHOD_SETTINGS) },
        )
        step(
            Step.PICK, R.string.keyboard_step_pick, getString(R.string.keyboard_pick_body), Step.PICK !in todo,
            R.string.keyboard_choose to { getSystemService(InputMethodManager::class.java).showInputMethodPicker() },
        )
        val micWords = if (p.otherVoice.isEmpty()) getString(R.string.keyboard_mic_key_done)
        else getString(R.string.keyboard_mic_key_body, p.otherVoice.joinToString(", "))
        step(
            Step.MIC_KEY, R.string.keyboard_step_mic_key, micWords, Step.MIC_KEY !in todo,
            if (p.otherVoice.isEmpty()) null else R.string.keyboard_open_settings to { open(Settings.ACTION_INPUT_METHOD_SETTINGS) },
        )
        step(
            Step.MICROPHONE, R.string.keyboard_step_microphone, getString(R.string.keyboard_microphone_body), Step.MICROPHONE !in todo,
            R.string.allow to { requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), MIC) },
        )
        val swipeWords = getString(if (swipeSaved) R.string.keyboard_swipe_saved else R.string.keyboard_swipe_body)
        val swipeAction = if (swipeSaved) R.string.keyboard_open_heliboard to ::openHeliBoard else R.string.keyboard_swipe_get to ::getSwipe
        step(Step.SWIPE, R.string.keyboard_step_swipe, swipeWords, false, if (p.installed != null) swipeAction else null)
        column.addView(text(getString(R.string.keyboard_look), 14f, R.color.text_2), spaced(20))
    }

    private fun step(which: Step, title: Int, body: String, done: Boolean, action: Pair<Int, () -> Unit>?) {
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(14), dp(16), dp(14))
            background = GradientDrawable().apply {
                cornerRadius = dp(14).toFloat()
                setColor(getColor(R.color.surface))
                setStroke(dp(1), getColor(R.color.border))
            }
        }
        val mark = if (done) "✓  " else ""
        card.addView(text(mark + getString(title), 17f, if (done) R.color.green else R.color.text, bold = true))
        card.addView(text(body, 14f, R.color.text_2), spaced(6))
        problem?.takeIf { it.first == which }?.let { card.addView(text(it.second, 14f, R.color.rose), spaced(6)) }
        if (busy == which) {
            card.addView(text(getString(R.string.keyboard_working), 14f, R.color.steel), spaced(10))
        } else if (action != null && !done) {
            card.addView(Button(this).apply {
                text = getString(action.first)
                isAllCaps = false
                setOnClickListener { action.second() }
            }, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { topMargin = dp(10) })
        }
        column.addView(card, spaced(14))
    }

    // ---- The steps' work ----

    private fun install() {
        val release = latest ?: return failed(Step.INSTALL, getString(R.string.keyboard_no_release))
        start(Step.INSTALL)
        work.execute {
            val apk = File(cacheDir, "heliboard.apk")
            try {
                download(release.apkUrl, apk, MAX_APK)
                val info = packageManager.getPackageArchiveInfo(apk.path, PackageManager.GET_SIGNING_CERTIFICATES)
                val signers = info?.signingInfo?.apkContentsSigners?.map { it.toByteArray() }.orEmpty()
                if (info?.packageName != HeliBoard.PACKAGE || !HeliBoard.signedByHeliBoard(signers)) {
                    trail.note("keyboard.apk_refused", "package" to info?.packageName)
                    return@execute failed(Step.INSTALL, getString(R.string.keyboard_not_genuine))
                }
                hand(apk)
                trail.note("keyboard.install_asked", "version" to release.version)
            } catch (e: Exception) {
                trail.failed("keyboard.download_failed", e)
                failed(Step.INSTALL, getString(R.string.keyboard_download_failed))
            } finally {
                apk.delete()
            }
        }
    }

    /** To Android's installer, which asks the owner first: this app may update itself unasked, but
     * not install another. */
    private fun hand(apk: File) {
        val installer = packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
        params.setAppPackageName(HeliBoard.PACKAGE)
        val id = installer.createSession(params)
        try {
            installer.openSession(id).use { session ->
                session.openWrite("heliboard.apk", 0, apk.length()).use { out ->
                    apk.inputStream().use { it.copyTo(out) }
                    session.fsync(out)
                }
                val answer = PendingIntent.getBroadcast(
                    this, id, Intent(ACTION).setPackage(packageName),
                    PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                )
                session.commit(answer.intentSender)
            }
        } catch (e: Exception) {
            // A session left open holds an app's worth of space until something abandons it.
            runCatching { installer.abandonSession(id) }
            throw e
        }
    }

    private fun getSwipe() {
        start(Step.SWIPE)
        work.execute {
            try {
                val lib = get(HeliBoard.SWIPE_URL, MAX_LIB)
                if (HeliBoard.sha256(lib) != HeliBoard.SWIPE_SHA256) {
                    trail.note("keyboard.swipe_refused", "bytes" to lib.size)
                    return@execute failed(Step.SWIPE, getString(R.string.keyboard_swipe_wrong))
                }
                Downloads(this).open(HeliBoard.SWIPE_NAME, "application/octet-stream", lib.size.toLong()).apply {
                    write(lib)
                    finish()
                }
                trail.note("keyboard.swipe_saved")
                swipeSaved = true
                done(Step.SWIPE)
            } catch (e: Exception) {
                trail.failed("keyboard.swipe_failed", e)
                failed(Step.SWIPE, getString(R.string.keyboard_download_failed))
            }
        }
    }

    private fun openHeliBoard() {
        packageManager.getLaunchIntentForPackage(HeliBoard.PACKAGE)?.let(::startActivity)
    }

    private fun open(action: String) = runCatching { startActivity(Intent(action)) }

    private fun start(which: Step) {
        busy = which
        problem = null
        draw()
    }

    private fun done(which: Step) = runOnUiThread {
        if (busy == which) busy = null
        draw()
    }

    private fun failed(which: Step, why: String) = runOnUiThread {
        if (busy == which) busy = null
        problem = which to why
        draw()
    }

    // ---- The internet: HeliBoard's own sources, not the box ----

    private fun connect(url: String): HttpURLConnection {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 15_000
        c.readTimeout = 30_000
        c.setRequestProperty("User-Agent", "JBrain")
        if (c.responseCode != 200) {
            c.disconnect()
            throw IOException("answered ${c.responseCode}")
        }
        return c
    }

    private fun get(url: String, max: Int): ByteArray {
        val out = ByteArrayOutputStream()
        fetch(url, max, out)
        return out.toByteArray()
    }

    /** Straight to the file, so an app's worth never sits in memory. */
    private fun download(url: String, to: File, max: Int) = to.outputStream().use { fetch(url, max, it) }

    private fun fetch(url: String, max: Int, out: OutputStream) {
        val c = connect(url)
        try {
            c.inputStream.use { input ->
                val buf = ByteArray(64 * 1024)
                var total = 0L
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) return
                    total += n
                    if (total > max) throw IOException("too big")
                    out.write(buf, 0, n)
                }
            }
        } finally {
            c.disconnect()
        }
    }

    // ---- Small things ----

    private fun text(words: String, size: Float, color: Int, bold: Boolean = false) = TextView(this).apply {
        text = words
        textSize = size
        setTextColor(getColor(color))
        if (bold) typeface = Typeface.DEFAULT_BOLD
        setLineSpacing(0f, 1.25f)
    }

    private fun spaced(top: Int) = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(top) }

    private fun dp(n: Int) = (n * resources.displayMetrics.density).toInt()

    companion object {
        private const val ACTION = "com.jbrain.app.dictate.INSTALLED"
        private const val MIC = 1
        private const val MAX_JSON = 1024 * 1024
        private const val MAX_APK = 64 * 1024 * 1024
        private const val MAX_LIB = 8 * 1024 * 1024

        /** "4.10" is newer than "4.9": numbers, part by part. */
        internal fun newer(a: String, b: String): Boolean {
            val x = a.split('.').map { it.toIntOrNull() ?: 0 }
            val y = b.split('.').map { it.toIntOrNull() ?: 0 }
            for (i in 0 until maxOf(x.size, y.size)) {
                val d = x.getOrElse(i) { 0 } - y.getOrElse(i) { 0 }
                if (d != 0) return d > 0
            }
            return false
        }
    }
}
