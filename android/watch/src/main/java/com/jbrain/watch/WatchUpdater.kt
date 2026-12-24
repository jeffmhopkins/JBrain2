package com.jbrain.watch

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import java.io.IOException
import kotlin.concurrent.thread

/** [SelfUpdate]'s side that talks to the box and to Android's installer. Every request goes over the
 * watch's own owner-site line, so only this enrolled watch is handed the build, and Android takes it
 * only signed by the key the box signed the installed one with. */
object WatchUpdater {
    private const val PREFS = "update"
    private const val LAST = "checked"
    private const val ACTION = "com.jbrain.watch.UPDATED"
    private const val READ_MS = 60_000
    private const val QUIET = "quiet"

    @Volatile private var offered: SelfUpdate.Offered? = null

    /** The screen is up (MainActivity): the charger's check leaves an update to its tap. */
    @Volatile var onScreen = false

    /** Asks the box for a newer build when a day has passed since it last found none; quietly gives up
     * (the box out of reach, or the watch not let in). */
    fun checkIfDue(context: Context) {
        val app = context.applicationContext
        if (!SelfUpdate.due(app.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getLong(LAST, 0), System.currentTimeMillis())) return
        check(app)
    }

    private fun check(app: Context) {
        val prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        thread(name = "update-check") {
            runCatching {
                val answer = WatchBox.of(app).call("GET", SelfUpdate.offeredPath(BuildConfig.VERSION_CODE))
                val found = SelfUpdate.offered(answer.status, answer.body)
                offered = found
                val next = SelfUpdate.next(found, BuildConfig.VERSION_CODE, app.packageManager.canRequestPackageInstalls())
                // Only the box saying there is nothing new waits a day: a refusal (a watch not yet let
                // in, say) is asked again at the next opening, and so is one on offer until it is in.
                if (SelfUpdate.settled(answer.status, next)) prefs.edit().putLong(LAST, now).apply()
                SelfUpdate.show(next)
            }
        }
    }

    /** The owner tapped the update: the build streamed into a session, which Android installs. */
    fun install(context: Context) {
        val app = context.applicationContext
        // The installer's answer can come to a restarted app, which has forgotten the build: a tap on
        // its Failed asks the box again, and the owner taps the offer that comes back.
        val build = offered ?: return check(app)
        if (!app.packageManager.canRequestPackageInstalls()) return SelfUpdate.show(SelfUpdate.Shown.FromPhone(build.version))
        SelfUpdate.show(SelfUpdate.Shown.Getting)
        thread(name = "update") {
            if (!runCatching { stream(app, build, quiet = false) }.isSuccess) SelfUpdate.show(SelfUpdate.Shown.Failed)
        }
    }

    /** The charger's check ([UpdateJob]), on its own thread: asks the box, and installs a newer build
     * with nobody there. Gives up quietly; the screen's own check and offer remain. */
    fun checkQuietly(context: Context) {
        val app = context.applicationContext
        // The owner's own tap is already fetching one.
        if (SelfUpdate.shown.value == SelfUpdate.Shown.Getting) return
        // The charger's job and the phone's word can come together: one download, not two.
        if (!quietBusy.compareAndSet(false, true)) return
        try {
            quietly(app)
        } finally {
            quietBusy.set(false)
        }
    }

    private val quietBusy = java.util.concurrent.atomic.AtomicBoolean()

    private fun quietly(app: Context) {
        runCatching {
            val answer = WatchBox.of(app).call("GET", SelfUpdate.offeredPath(BuildConfig.VERSION_CODE))
            val found = SelfUpdate.offered(answer.status, answer.body)
            offered = found
            val next = SelfUpdate.next(found, BuildConfig.VERSION_CODE, app.packageManager.canRequestPackageInstalls())
            // A tap made while this asked has its own download under way, and says so.
            if (SelfUpdate.shown.value == SelfUpdate.Shown.Getting) return
            SelfUpdate.show(next)
            if (found != null && SelfUpdate.quietly(next, TalkService.talking || onScreen)) stream(app, found, quiet = true)
        }
    }

    private fun stream(app: Context, build: SelfUpdate.Offered, quiet: Boolean) {
        val installer = app.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(app.packageName)
            setSize(build.size)
            setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        }
        val id = installer.createSession(params)
        try {
            installer.openSession(id).use { session ->
                val line = WatchBox.of(app).openLine(READ_MS)
                line.tls.use { tls ->
                    tls.outputStream.apply {
                        write(SelfUpdate.request())
                        flush()
                    }
                    val input = tls.inputStream.buffered()
                    val head = TalkWire.readHead(input)
                    if (head.status != 200) throw IOException("box answered ${head.status}")
                    val body = TalkWire.body(input, head)
                    session.openWrite("jbrain-watch.apk", 0, build.size).use { out ->
                        val buffer = ByteArray(64 * 1024)
                        var got = 0L
                        while (true) {
                            val n = body.read(buffer)
                            if (n < 0) break
                            got += n
                            if (got > build.size) throw IOException("longer than offered")
                            out.write(buffer, 0, n)
                        }
                        if (got != build.size) throw IOException("cut short")
                        session.fsync(out)
                    }
                }
                // A talk begun while it came: the install would end it.
                if (quiet && (TalkService.talking || onScreen)) throw IOException("in use")
                // Mutable: the installer adds its answer to it.
                val answer = PendingIntent.getBroadcast(
                    app, id, Intent(ACTION).setClass(app, Answer::class.java).putExtra(QUIET, quiet),
                    PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                )
                session.commit(answer.intentSender)
            }
        } catch (e: Exception) {
            runCatching { installer.abandonSession(id) }
            throw e
        }
    }

    /** Android's answer to an install. Not exported: only the installer's own PendingIntent reaches it. */
    class Answer : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
                PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                    if (intent.getBooleanExtra(QUIET, false)) {
                        // Nobody is there to answer Android's question: the screen offers the tap.
                        val session = intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1)
                        runCatching { context.packageManager.packageInstaller.abandonSession(session) }
                        offered?.let { SelfUpdate.show(SelfUpdate.Shown.Ready(it)) }
                        return
                    }
                    val ask = intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                        ?: return SelfUpdate.show(SelfUpdate.Shown.Failed)
                    // The owner has just tapped the update on the open screen, so this may come forward.
                    runCatching { context.startActivity(ask.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                        .onFailure { SelfUpdate.show(SelfUpdate.Shown.Failed) }
                }
                PackageInstaller.STATUS_SUCCESS -> SelfUpdate.show(SelfUpdate.Shown.None)
                PackageInstaller.STATUS_FAILURE_ABORTED -> offered?.let { SelfUpdate.show(SelfUpdate.Shown.Ready(it)) }
                // One nobody started says nothing of failing: its offer stays, for a tap or the next charge.
                else -> if (intent.getBooleanExtra(QUIET, false)) offered?.let { SelfUpdate.show(SelfUpdate.Shown.Ready(it)) }
                else SelfUpdate.show(SelfUpdate.Shown.Failed)
            }
        }
    }
}
