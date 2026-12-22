package com.jbrain.app

import android.content.ContentValues
import android.content.Context
import android.os.Environment
import android.provider.MediaStore
import java.io.IOException

/** Puts a file from a page into the phone's Downloads, hidden until it is whole. */
class Downloads(private val context: Context) {
    fun open(name: String, type: String): PageBridge.Saver {
        val files = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, safeName(name))
            put(MediaStore.Downloads.MIME_TYPE, type.ifEmpty { "application/octet-stream" })
            put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = files.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: throw IOException("no file")
        val out = files.openOutputStream(uri) ?: throw IOException("no stream")
        return object : PageBridge.Saver {
            override fun write(chunk: ByteArray) = out.write(chunk)

            override fun finish() {
                out.close()
                files.update(uri, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
            }

            override fun abandon() {
                runCatching(out::close)
                files.delete(uri, null, null)
            }
        }
    }

    companion object {
        /** A plain file name: no folders, nothing hidden. */
        fun safeName(name: String): String =
            name.substringAfterLast('/').substringAfterLast('\\')
                .filterNot { it.isISOControl() || it in "<>:\"|?*" }
                .trim().trimStart('.').take(120)
                .ifEmpty { "download" }
    }
}
