package com.jbrain.app.dictate

import android.content.ContentProvider
import android.content.ContentValues
import android.content.pm.PackageManager
import android.database.Cursor
import android.net.Uri
import android.os.Binder
import android.os.Bundle
import com.jbrain.app.App

/** Where the keyboard's words are heard (the box, or the phone itself: [PhoneEar]), for JBrain
 * Keyboard's own settings, so the owner picks it where they look for it. The same state the setup
 * screen shows, so the two never disagree. Exported, so it answers only an app signed with this app's
 * own key, as [SwipeLibrary] does; any other caller is refused before anything is read. */
class HearingChoice : ContentProvider() {
    override fun onCreate() = true

    override fun call(method: String, arg: String?, extras: Bundle?): Bundle {
        val context = context ?: throw IllegalStateException()
        if (context.packageManager.checkSignatures(android.os.Process.myUid(), Binder.getCallingUid()) !=
            PackageManager.SIGNATURE_MATCH
        ) throw SecurityException("not for you")
        // The caller's identity is checked; what follows runs as this app.
        val token = Binder.clearCallingIdentity()
        try {
            when (method) {
                GET -> Unit
                CHOOSE -> PhoneEar.choose(context, arg == PHONE && PhoneEar.ready(context))
                DOWNLOAD -> PhoneEar.downloadInBackground(context.applicationContext as App)
                else -> throw IllegalArgumentException(method)
            }
            return state(context)
        } finally {
            Binder.restoreCallingIdentity(token)
        }
    }

    private fun state(context: android.content.Context) = Bundle().apply {
        putBoolean("ready", PhoneEar.ready(context))
        putBoolean("on_phone", PhoneEar.chosen(context))
        putBoolean("broken", PhoneEar.broken)
        putLong("size", PhoneEar.SIZE)
        PhoneEar.kept?.let { putLong("kept", it) }
        PhoneEar.failure?.let { putString("failed", it) }
        PhoneEar.last?.let { (said, took) ->
            putLong("said_ms", said)
            putLong("took_ms", took)
        }
    }

    override fun getType(uri: Uri): String? = null
    override fun query(uri: Uri, projection: Array<out String>?, selection: String?, args: Array<out String>?, sort: String?): Cursor? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, args: Array<out String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, selection: String?, args: Array<out String>?) = 0

    companion object {
        const val GET = "get"
        const val CHOOSE = "choose"
        const val DOWNLOAD = "download"
        const val PHONE = "phone"
    }
}
