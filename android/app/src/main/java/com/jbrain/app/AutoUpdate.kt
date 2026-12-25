package com.jbrain.app

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.os.Handler
import android.os.Looper
import androidx.core.content.edit
import com.jbrain.app.dictate.KeyboardUpdate
import com.jbrain.app.notify.OnScreen
import java.io.IOException
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread
import org.json.JSONObject

/** The app's own updates with nobody tapping (owner, 2026-12-24: "I really don't want to be sitting
 * here updating the Android app every single time"). Ops → Update has the box sign the new build
 * and then restart, so the notification stream's first answer after it, and the app leaving the
 * screen, ask the box; a newer build goes to Android's installer marked as needing no one's say,
 * which Android allows an app updating itself (UPDATE_PACKAGES_WITHOUT_USER_ACTION). Never while
 * the app is on screen: the install ends the process. Where Android still wants a tap, the build is
 * let go and that version is left to Ops → Updates. The box's Hold app updates stops
 * it all. Pure but for [check], [soon] and [Answer], so it is JVM-unit-tested. */
object AutoUpdate {
    const val OFFERED = "/api/owner-devices/app"
    const val APK = "/api/owner-devices/app/jbrain.apk"
    private const val APK_TYPE = "application/vnd.android.package-archive"

    /** A phone build is never this large: a box that says so is not believed. */
    const val MAX_BYTES = 100L * 1024 * 1024

    /** A stream that reconnects a few times running asks once. Short, because the one that matters,
     * just after an Ops → Update, may follow a look made while the box was still mid-update. */
    const val EVERY_MS = 60_000L

    /** After the app leaves the screen: long enough that a share sheet or a quick look at another
     * app comes and goes without the app being ended under it. */
    const val AFTER_LEAVING_MS = 30_000L

    private const val READ_MS = 60_000
    private const val PREFS = "auto_update"
    private const val LAST = "checked"
    private const val ASKED = "asked"
    private const val FAILED = "failed"
    private const val VERSION = "version"

    data class Offered(val version: Int, val size: Long, val held: Boolean)

    enum class Next { NOTHING, HELD, ASKED, NO_RIGHT, ON_SCREEN, INSTALL }

    /** The box's answer to [OFFERED]: null for no build ("null") and for anything that does not read. */
    fun offered(status: Int, body: String): Offered? {
        if (status != 200) return null
        return runCatching {
            val o = JSONObject(body)
            Offered(o.getInt("version"), o.getLong("size"), o.optBoolean("held", false))
                .takeIf { it.version > 0 && it.size in 1..MAX_BYTES }
        }.getOrNull()
    }

    /** [asked] is the newest version Android wanted a tap for: not fetched again by itself. */
    fun next(offered: Offered?, installed: Int, asked: Int, canInstall: Boolean, showing: Boolean, tapped: Boolean = false): Next = when {
        offered == null || offered.version <= installed -> Next.NOTHING
        offered.held -> Next.HELD
        // The owner's own tap is already fetching it (Updater): a second would install it twice.
        offered.version <= asked || tapped -> Next.ASKED
        !canInstall -> Next.NO_RIGHT
        showing -> Next.ON_SCREEN
        else -> Next.INSTALL
    }

    /** A clock set back counts as due, or the phone would wait for its old time to come round. */
    fun due(lastMs: Long, nowMs: Long) = nowMs - lastMs !in 0 until EVERY_MS

    /** An answer that settles it until the next cue; one that waits on the owner leaving does not,
     * or the leaving that follows within [EVERY_MS] would be turned away. An install that gives up
     * for the same reason is let off too ([install]). */
    fun settled(next: Next) = next != Next.ON_SCREEN

    /** After an install that failed: a build that won't take is not fetched again at every cue. */
    const val AFTER_FAILING_MS = 30 * 60_000L

    fun failedLately(failedMs: Long, nowMs: Long) = nowMs - failedMs in 0 until AFTER_FAILING_MS

    /** The app was on screen when the screen went off: still the owner's, mid-task, when they unlock.
     * Only leaving it with the screen on lets an update in. */
    @Volatile var lockedOver = false

    @Volatile private var tappedAt = 0L

    /** The owner tapped Update ([Updater]): left to that for a while. */
    fun tapped() {
        tappedAt = System.currentTimeMillis()
    }

    private const val TAP_MS = 10 * 60_000L

    private val busy = AtomicBoolean(false)
    private val main by lazy { Handler(Looper.getMainLooper()) }
    private var pending: Runnable? = null

    /** The app left the screen: look in a while, unless it comes back first ([stay]). */
    fun soon(context: Context) {
        val app = context.applicationContext
        stay()
        pending = Runnable { check(app, "left") }.also { main.postDelayed(it, AFTER_LEAVING_MS) }
    }

    /** Unlocked, but maybe into another app: the leaving the screen-off held back counts now. */
    fun unlocked(context: Context) {
        if (!lockedOver) return
        lockedOver = false
        soon(context)
    }

    fun stay() {
        lockedOver = false
        pending?.let(main::removeCallbacks)
        pending = null
    }

    /** Asks the box for a newer build and installs it; quietly gives up when the box is out of reach.
     * [why] is who asked, for the trail. */
    fun check(context: Context, why: String) {
        val app = context.applicationContext as App
        if (!app.pairing.confirmed) return
        val prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        if (!due(prefs.getLong(LAST, 0), now) || failedLately(prefs.getLong(FAILED, 0), now)) return
        if (!busy.compareAndSet(false, true)) return
        thread(name = "auto-update") {
            val trail = Trail.of(app)
            try {
                // `have` tells the box what this phone runs, for Ops → Updates.
                val (status, body) = app.box.call("GET", "$OFFERED?have=${BuildConfig.VERSION_CODE}")
                val offered = offered(status, body)
                val next = next(
                    offered,
                    BuildConfig.VERSION_CODE,
                    prefs.getInt(ASKED, 0),
                    app.packageManager.canRequestPackageInstalls(),
                    OnScreen.showing || lockedOver,
                    tapped = now - tappedAt in 0 until TAP_MS,
                )
                if (settled(next)) prefs.edit { putLong(LAST, now) }
                if (next != Next.NOTHING) trail.note("update.auto", "why" to why, "next" to next.name, "offered" to offered?.version)
                if (next == Next.INSTALL && offered != null) install(app, offered, prefs)
                // Unless the app itself is installing, the keyboard it put on may update now (its own
                // restart, not this one's), whatever holds the app's own build back.
                if (next != Next.INSTALL) runCatching { KeyboardUpdate.quiet(app) }
                    .onFailure { trail.failed("keyboard.update.auto", it) }
            } catch (e: Exception) {
                trail.failed("update.auto", e, "why" to why)
            } finally {
                busy.set(false)
            }
        }
    }

    private fun install(app: App, build: Offered, prefs: android.content.SharedPreferences) {
        val installer = app.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(app.packageName)
            setSize(build.size)
            setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        }
        val id = installer.createSession(params)
        try {
            installer.openSession(id).use { session ->
                app.box.open(APK, APK_TYPE, READ_MS).use { answer ->
                    if (answer.status != 200) throw IOException("box answered ${answer.status}")
                    session.openWrite("jbrain.apk", 0, build.size).use { out ->
                        val buffer = ByteArray(64 * 1024)
                        var got = 0L
                        while (true) {
                            val n = answer.body.read(buffer)
                            if (n < 0) break
                            got += n
                            if (got > build.size) throw IOException("longer than offered")
                            out.write(buffer, 0, n)
                        }
                        if (got != build.size) throw IOException("cut short")
                        session.fsync(out)
                    }
                }
                // Back on screen while it came, or the owner's own tap since: the next leaving tries again.
                if (OnScreen.showing || lockedOver || System.currentTimeMillis() - tappedAt in 0 until TAP_MS) {
                    prefs.edit { remove(LAST) }
                    throw IOException("on screen")
                }
                // Mutable: the installer adds its answer to it.
                val answer = PendingIntent.getBroadcast(
                    app, id, Intent(app, Answer::class.java).putExtra(VERSION, build.version),
                    PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                )
                Trail.of(app).note("update.auto.commit", "version" to build.version)
                session.commit(answer.intentSender)
            }
        } catch (e: Exception) {
            runCatching { installer.abandonSession(id) }
            if (e.message != "on screen") prefs.edit { putLong(FAILED, System.currentTimeMillis()) }
            throw e
        }
    }

    /** Android's answer to an install made with nobody there. Not exported: only the installer's own
     * PendingIntent reaches it. A success ends this process first, so it is seldom heard. */
    class Answer : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
            val version = intent.getIntExtra(VERSION, 0)
            val trail = Trail.of(context)
            val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            if (status != PackageInstaller.STATUS_PENDING_USER_ACTION && status != PackageInstaller.STATUS_SUCCESS) {
                prefs.edit { putLong(FAILED, System.currentTimeMillis()) }
            }
            if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                // Nobody is there to answer it: the owner's install in Ops → Updates asks instead.
                prefs.edit { putInt(ASKED, version) }
                val session = intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1)
                runCatching { context.packageManager.packageInstaller.abandonSession(session) }
            }
            trail.note(
                "update.auto.answer",
                "status" to status,
                "version" to version,
                "message" to intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE)?.take(120),
            )
        }
    }
}
