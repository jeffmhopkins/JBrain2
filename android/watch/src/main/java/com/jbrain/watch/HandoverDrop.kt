package com.jbrain.watch

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.net.Uri
import android.os.Binder
import android.os.ParcelFileDescriptor
import android.os.Process

/** Where the phone app leaves the pairing code. Over wireless debugging it runs
 * `content write --uri content://com.jbrain.watch.handover/qr` with the code on standard input
 * (`WatchLink.HAND_OVER` in the phone app), so the code is never on a command line, and it lands
 * in this app's private files ([Handover.FILE]). Only the debugging shell may write here: another
 * app on the watch has no business handing it a code, though a wrong one would only fail its check
 * against the owner CA. */
class HandoverDrop : ContentProvider() {
    override fun onCreate() = true

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        if (Binder.getCallingUid() != Process.SHELL_UID) throw SecurityException("only from the phone's debugging link")
        if ('w' !in mode) throw SecurityException("write only")
        val file = when (uri.lastPathSegment) {
            "qr" -> Handover.file(context!!.filesDir)
            "address" -> Handover.addressFile(context!!.filesDir)
            else -> throw SecurityException("qr or address only")
        }
        return ParcelFileDescriptor.open(
            file,
            ParcelFileDescriptor.MODE_WRITE_ONLY or ParcelFileDescriptor.MODE_CREATE or ParcelFileDescriptor.MODE_TRUNCATE,
        )
    }

    override fun getType(uri: Uri): String? = null

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?, args: Array<out String>?, sort: String?): Cursor? = null

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null

    override fun delete(uri: Uri, selection: String?, args: Array<out String>?) = 0

    override fun update(uri: Uri, values: ContentValues?, selection: String?, args: Array<out String>?) = 0
}
