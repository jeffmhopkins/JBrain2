package com.jbrain.app.dictate

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import androidx.core.content.edit
import com.jbrain.app.App
import com.jbrain.app.AutoUpdate
import com.jbrain.app.Trail
import java.io.File
import java.io.IOException

/** JBrain Keyboard from the box to Android's installer: the setup screen's Install, where Android
 * asks the owner first (this app may not put another app on unasked), and the quiet updates after,
 * which Android lets the app that installed it make with nobody tapping. */
object KeyboardUpdate {
    private const val APK_TYPE = "application/vnd.android.package-archive"
    private const val READ_MS = 60_000
    private const val PREFS = "keyboard_update"
    private const val FAILED = "failed"
    private const val ASKED = "asked"
    private const val VERSION = "version"

    fun offered(app: App): AutoUpdate.Offered? {
        val (version, genuine) = installed(app)
        val (status, body) = app.box.call("GET", Keyboard.OFFERED + Keyboard.haveQuery(version, genuine))
        // Not "no keyboard yet": the setup screen tells the owner the box is out of reach instead.
        if (status != 200) throw IOException("box answered $status")
        return AutoUpdate.offered(status, body)
    }

    /** After an install, so Ops → Updates shows the new keyboard now, not at the next update check. */
    fun reported(app: App, done: () -> Unit = {}) {
        Thread({
            try {
                runCatching { offered(app) }
            } finally {
                done()
            }
        }, "keyboard-reported").start()
    }

    /** The installed keyboard's version code and whether this app's key signed it. */
    fun installed(context: Context): Pair<Long?, Boolean> {
        val pm = context.packageManager
        val info = runCatching { pm.getPackageInfo(Keyboard.PACKAGE, PackageManager.GET_SIGNING_CERTIFICATES) }.getOrNull()
            ?: return null to false
        return info.longVersionCode to (pm.checkSignatures(context.packageName, Keyboard.PACKAGE) == PackageManager.SIGNATURE_MATCH)
    }

    /** Off the main thread, at the app's own update cues ([AutoUpdate.check]): a newer build for a
     * keyboard this app put on goes in with nobody tapping. The keyboard restarts for it, so a word
     * half-typed in another app may need its keyboard tapped up again. */
    fun quiet(app: App) {
        val (version, genuine) = installed(app)
        if (version == null || !genuine) return
        val prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        if (AutoUpdate.failedLately(prefs.getLong(FAILED, 0), System.currentTimeMillis())) return
        val build = offered(app) ?: return
        if (build.held || build.version <= version || build.version <= prefs.getInt(ASKED, 0)) return
        Trail.of(app).note("keyboard.update.auto", "offered" to build.version, "installed" to version)
        try {
            install(app, build, quiet = true, Intent(app, Answer::class.java).putExtra(VERSION, build.version))
        } catch (e: Exception) {
            prefs.edit { putLong(FAILED, System.currentTimeMillis()) }
            throw e
        }
    }

    /** Off the main thread. The box's build, to a file first: a first install has no installed
     * keyboard for Android to hold its signer to, so it is checked here to be this app's own key,
     * package and version before Android sees it. */
    fun install(app: App, build: AutoUpdate.Offered, quiet: Boolean, answer: Intent) {
        val apk = File(app.noBackupFilesDir, "keyboard.apk")
        try {
            fetch(app, build, apk)
            check(app, build, apk)
            hand(app, build, apk, quiet, answer)
        } finally {
            apk.delete()
        }
    }

    private fun fetch(app: App, build: AutoUpdate.Offered, apk: File) {
        app.box.open(Keyboard.APK, APK_TYPE, READ_MS).use { got ->
            if (got.status != 200) throw IOException("box answered ${got.status}")
            apk.outputStream().use { out ->
                val buffer = ByteArray(64 * 1024)
                var total = 0L
                while (true) {
                    val n = got.body.read(buffer)
                    if (n < 0) break
                    total += n
                    if (total > build.size) throw IOException("longer than offered")
                    out.write(buffer, 0, n)
                }
                if (total != build.size) throw IOException("cut short")
            }
        }
    }

    private fun check(app: App, build: AutoUpdate.Offered, apk: File) {
        val pm = app.packageManager
        val info = pm.getPackageArchiveInfo(apk.path, PackageManager.GET_SIGNING_CERTIFICATES)
            ?: throw IOException("not an app")
        val theirs = info.signingInfo?.apkContentsSigners?.map { it.toByteArray() }.orEmpty()
        val ours = pm.getPackageInfo(app.packageName, PackageManager.GET_SIGNING_CERTIFICATES)
            .signingInfo?.apkContentsSigners?.map { it.toByteArray() }.orEmpty()
        if (info.packageName != Keyboard.PACKAGE || info.longVersionCode != build.version.toLong() || !Keyboard.sameSigner(theirs, ours)) {
            throw IOException("not our keyboard: ${info.packageName} ${info.longVersionCode}")
        }
    }

    private fun hand(app: App, build: AutoUpdate.Offered, apk: File, quiet: Boolean, answer: Intent) {
        val installer = app.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(Keyboard.PACKAGE)
            setSize(build.size)
            if (quiet) setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        }
        val id = installer.createSession(params)
        try {
            installer.openSession(id).use { session ->
                session.openWrite("keyboard.apk", 0, build.size).use { out ->
                    apk.inputStream().use { it.copyTo(out) }
                    session.fsync(out)
                }
                // Mutable: the installer adds its answer to it.
                val pending = PendingIntent.getBroadcast(app, id, answer, PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
                session.commit(pending.intentSender)
            }
        } catch (e: Exception) {
            // A session left open holds an app's worth of space until something abandons it.
            runCatching { installer.abandonSession(id) }
            throw e
        }
    }

    /** Android's answer to a quiet update. Not exported: only the installer's PendingIntent reaches it. */
    class Answer : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
            val version = intent.getIntExtra(VERSION, 0)
            val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            when (status) {
                PackageInstaller.STATUS_SUCCESS -> {
                    // A quiet install lands with the app in the background, which Android may end
                    // as soon as this returns: held open until the box has heard.
                    val pending = goAsync()
                    reported(context.applicationContext as App) { pending.finish() }
                }
                PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                    // Nobody is there to answer it: the setup screen's Update asks instead.
                    prefs.edit { putInt(ASKED, version) }
                    val session = intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1)
                    runCatching { context.packageManager.packageInstaller.abandonSession(session) }
                }
                else -> prefs.edit { putLong(FAILED, System.currentTimeMillis()) }
            }
            Trail.of(context).note(
                "keyboard.update.answer",
                "status" to status,
                "version" to version,
                "message" to intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE)?.take(120),
            )
        }
    }
}
