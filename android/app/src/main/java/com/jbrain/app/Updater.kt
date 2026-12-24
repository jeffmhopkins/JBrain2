package com.jbrain.app

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageInstaller
import androidx.core.content.ContextCompat

/** Hands a newer version of this app to Android's own installer, which asks the owner only where it
 * insists (an update by itself needs no say: [AutoUpdate]), and takes it
 * only if it is this app signed by the same key: the box's (backend owner_tunnel/apk.py). */
class Updater(private val context: Context, private val failed: () -> Unit) {
    private val installer = context.packageManager.packageInstaller

    // Not exported: what it is told to open must come from Android alone.
    private val answers = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
                PackageInstaller.STATUS_PENDING_USER_ACTION ->
                    ask(intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java) ?: return)
                PackageInstaller.STATUS_SUCCESS, PackageInstaller.STATUS_FAILURE_ABORTED -> Unit
                else -> failed()
            }
        }
    }

    fun start() {
        ContextCompat.registerReceiver(context, answers, IntentFilter(ACTION), ContextCompat.RECEIVER_NOT_EXPORTED)
        // Left by a download that was cut short: they hold a whole app's worth of space each.
        // One already handed over is waiting for the owner.
        installer.mySessions.filterNot { it.isCommitted }.forEach { runCatching { installer.abandonSession(it.sessionId) } }
    }

    /** Android's question, kept until the app is on the screen: from behind another it is dropped. */
    private var question: Intent? = null
    private var visible = false

    private fun ask(intent: Intent) {
        if (visible) context.startActivity(intent) else question = intent
    }

    fun shown(now: Boolean) {
        visible = now
        if (now) question.also { question = null }?.let(context::startActivity)
    }

    fun stop() = context.unregisterReceiver(answers)

    fun open(): PageBridge.Saver {
        AutoUpdate.tapped()
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
        params.setAppPackageName(context.packageName)
        // The owner's tap was the say: Android's own question after it is a second one.
        params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        val id = installer.createSession(params)
        val session = installer.openSession(id)
        val out = session.openWrite("jbrain.apk", 0, -1)
        return object : PageBridge.Saver {
            override fun write(chunk: ByteArray) = out.write(chunk)

            override fun finish() {
                session.fsync(out)
                out.close()
                // Mutable: the installer adds its answer to it.
                val answer = PendingIntent.getBroadcast(
                    context, id, Intent(ACTION).setPackage(context.packageName),
                    PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                )
                session.commit(answer.intentSender)
                session.close()
            }

            override fun abandon() {
                runCatching(out::close)
                runCatching(session::abandon)
            }
        }
    }

    companion object {
        private const val ACTION = "com.jbrain.app.UPDATE"

        /** The name and type the box gives the app (`/api/owner-devices/app/jbrain.apk`). */
        fun isApp(name: String, type: String) =
            name == "jbrain.apk" && type == "application/vnd.android.package-archive"
    }
}
