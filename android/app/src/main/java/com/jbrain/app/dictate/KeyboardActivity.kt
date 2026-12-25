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
import com.jbrain.app.App
import com.jbrain.app.AutoUpdate
import com.jbrain.app.R
import com.jbrain.app.Trail
import com.jbrain.app.dictate.Keyboard.Step
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/** Device settings → This phone → Phone keyboard: JBrain Keyboard installed from the box and set up,
 * with JBrain's voice typing behind its mic key. Each step reads the phone afresh whenever the screen shows, since most
 * are done in Android's own settings and the owner comes back here after. What Android insists on
 * asking (installing another app, turning a keyboard on, picking one) it still asks; this links
 * straight to each place. */
class KeyboardActivity : Activity() {
    private val work = Executors.newSingleThreadExecutor { Thread(it, "keyboard").apply { isDaemon = true } }
    private val trail by lazy { Trail.of(this) }
    private lateinit var column: LinearLayout

    @Volatile private var latest: AutoUpdate.Offered? = null
    @Volatile private var asked = false
    @Volatile private var unreachable = false
    @Volatile private var busy: Step? = null
    @Volatile private var problem: Pair<Step, String>? = null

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
            latest = runCatching { KeyboardUpdate.offered(application as App) }
                .onFailure { trail.failed("keyboard.offered_failed", it); unreachable = true }.getOrNull()
            asked = true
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

    private fun phone(): Keyboard.Phone {
        val imm = getSystemService(InputMethodManager::class.java)
        val (version, genuine) = KeyboardUpdate.installed(this)
        val enabled = imm.enabledInputMethodList
        val mine = ComponentName(this, DictateIme::class.java).flattenToShortString()
        val default = Settings.Secure.getString(contentResolver, Settings.Secure.DEFAULT_INPUT_METHOD).orEmpty()
        return Keyboard.Phone(
            installed = version,
            genuine = genuine,
            keyboardEnabled = enabled.any { it.packageName == Keyboard.PACKAGE },
            voiceEnabled = enabled.any { it.id == mine || it.component.flattenToShortString() == mine },
            keyboardDefault = default.startsWith(Keyboard.PACKAGE + "/"),
            mic = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED,
            swipe = SwipeLibrary.file(this).isFile,
        )
    }

    // ---- Drawing ----

    private fun draw() {
        if (isDestroyed) return
        val p = phone()
        val todo = Keyboard.todo(p)
        column.removeAllViews()
        column.addView(text(getString(R.string.keyboard_title), 24f, R.color.text, bold = true))
        column.addView(text(getString(if (todo.isEmpty()) R.string.keyboard_ready else R.string.keyboard_intro), 15f, R.color.text_2), spaced(8))

        val next = latest
        val wanted = Keyboard.wanted(next?.version, p)
        val installWords = when {
            next == null && unreachable -> getString(R.string.keyboard_no_release)
            p.installed == null && next == null && asked -> getString(R.string.keyboard_install_unbuilt)
            p.installed == null -> getString(R.string.keyboard_install_none)
            !p.genuine -> getString(R.string.keyboard_install_other)
            wanted && next != null -> getString(R.string.keyboard_install_update, p.installed, next.version)
            else -> getString(R.string.keyboard_install_done, p.installed)
        }
        val installLabel = when {
            !wanted -> null
            p.installed == null -> R.string.keyboard_install
            !p.genuine -> R.string.keyboard_replace
            else -> R.string.keyboard_update
        }
        step(Step.INSTALL, R.string.keyboard_step_install, installWords, !wanted && Step.INSTALL !in todo, installLabel?.let { it to ::install })
        step(
            Step.SWIPE, R.string.keyboard_step_swipe, getString(if (p.swipe) R.string.keyboard_swipe_saved else R.string.keyboard_swipe_body),
            p.swipe, R.string.keyboard_swipe_get to ::getSwipe,
        )
        step(
            Step.ENABLE, R.string.keyboard_step_enable, getString(R.string.keyboard_enable_body), Step.ENABLE !in todo,
            R.string.keyboard_open_settings to { open(Settings.ACTION_INPUT_METHOD_SETTINGS) },
        )
        step(
            Step.PICK, R.string.keyboard_step_pick, getString(R.string.keyboard_pick_body), Step.PICK !in todo,
            R.string.keyboard_choose to { getSystemService(InputMethodManager::class.java).showInputMethodPicker() },
        )
        step(
            Step.MICROPHONE, R.string.keyboard_step_microphone, getString(R.string.keyboard_microphone_body), Step.MICROPHONE !in todo,
            R.string.allow to { requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), MIC) },
        )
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
        val build = latest ?: return failed(Step.INSTALL, getString(R.string.keyboard_no_release))
        // A keyboard with another signer can't be replaced in place: Android refuses the update.
        if (KeyboardUpdate.installed(this).let { it.first != null && !it.second }) {
            runCatching { startActivity(Intent(Intent.ACTION_DELETE, android.net.Uri.parse("package:${Keyboard.PACKAGE}"))) }
            return
        }
        start(Step.INSTALL)
        work.execute {
            try {
                // The library first, so the keyboard's first start finds it waiting.
                if (!SwipeLibrary.file(this).isFile) runCatching { fetchSwipe() }
                KeyboardUpdate.install(application as App, build, quiet = false, Intent(ACTION).setPackage(packageName))
                trail.note("keyboard.install_asked", "version" to build.version)
            } catch (e: Exception) {
                trail.failed("keyboard.download_failed", e)
                failed(Step.INSTALL, getString(R.string.keyboard_download_failed))
            }
        }
    }

    private fun getSwipe() {
        start(Step.SWIPE)
        work.execute {
            try {
                if (fetchSwipe()) done(Step.SWIPE) else failed(Step.SWIPE, getString(R.string.keyboard_swipe_wrong))
            } catch (e: Exception) {
                trail.failed("keyboard.swipe_failed", e)
                failed(Step.SWIPE, getString(R.string.keyboard_download_failed))
            }
        }
    }

    /** From where HeliBoard's docs point, kept only if it hashes right. False for a wrong file. */
    private fun fetchSwipe(): Boolean {
        val lib = get(Keyboard.SWIPE_URL, MAX_LIB)
        if (Keyboard.sha256(lib) != Keyboard.SWIPE_SHA256) {
            trail.note("keyboard.swipe_refused", "bytes" to lib.size)
            return false
        }
        val file = SwipeLibrary.file(this)
        file.parentFile?.mkdirs()
        val part = File(file.path + ".part")
        part.writeBytes(lib)
        if (!part.renameTo(file)) throw IOException("not kept")
        trail.note("keyboard.swipe_saved")
        return true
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

    // ---- The internet, for the swipe library alone: the keyboard itself comes from the box ----

    private fun get(url: String, max: Int): ByteArray {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 15_000
        c.readTimeout = 30_000
        c.setRequestProperty("User-Agent", "JBrain")
        try {
            if (c.responseCode != 200) throw IOException("answered ${c.responseCode}")
            val out = ByteArrayOutputStream()
            c.inputStream.use { input ->
                val buf = ByteArray(64 * 1024)
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) break
                    if (out.size() + n > max) throw IOException("too big")
                    out.write(buf, 0, n)
                }
            }
            return out.toByteArray()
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
        private const val MAX_LIB = 8 * 1024 * 1024
    }
}
