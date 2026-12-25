package com.jbrain.app.dictate

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.content.pm.PackageManager
import android.database.Cursor
import android.net.Uri
import android.os.Binder
import android.os.ParcelFileDescriptor
import java.io.File
import java.io.FileNotFoundException

/** Hands the checked swipe library to JBrain Keyboard, which has no internet permission to fetch it
 * itself (android/keyboard's `JBrainSwipe.kt` takes it on its first start). Exported, so it answers
 * only an app signed with this app's own key: a signature permission would be granted only if this
 * app were installed first, and the keyboard may come first. Read-only, the one file. */
class SwipeLibrary : ContentProvider() {
    override fun onCreate() = true

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        val context = context ?: throw FileNotFoundException()
        if (mode != "r" || uri.path != "/library" || !ours(context, Binder.getCallingUid())) throw SecurityException("not for you")
        val file = file(context)
        if (!file.isFile) throw FileNotFoundException("no library yet")
        return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun getType(uri: Uri): String? = null
    override fun query(uri: Uri, projection: Array<out String>?, selection: String?, args: Array<out String>?, sort: String?): Cursor? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, args: Array<out String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, selection: String?, args: Array<out String>?) = 0

    companion object {
        fun file(context: Context) = File(File(context.filesDir, "swipe"), "libjni_latinimegoogle.so")

        private fun ours(context: Context, uid: Int) =
            context.packageManager.checkSignatures(android.os.Process.myUid(), uid) == PackageManager.SIGNATURE_MATCH
    }
}
