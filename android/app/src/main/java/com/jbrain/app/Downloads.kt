package com.jbrain.app

import android.app.DownloadManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Environment
import android.os.SystemClock
import android.provider.MediaStore
import android.text.format.Formatter
import java.io.IOException
import java.util.concurrent.atomic.AtomicInteger

/** Puts a file from a page into the phone's Downloads, hidden until it is whole. */
class Downloads(private val context: Context) {
    /** [size] is what the box said the file weighs, 0 when it didn't say. */
    fun open(name: String, type: String, size: Long): PageBridge.Saver {
        val files = context.contentResolver
        val shown = safeName(name)
        val kind = type.ifEmpty { "application/octet-stream" }
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, shown)
            put(MediaStore.Downloads.MIME_TYPE, kind)
            put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = files.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: throw IOException("no file")
        val out = files.openOutputStream(uri) ?: throw IOException("no stream")
        val note = DownloadNote(context, shown, size)
        return object : PageBridge.Saver {
            override fun write(chunk: ByteArray) {
                out.write(chunk)
                note.add(chunk.size)
            }

            override fun finish() {
                try {
                    out.close()
                    files.update(uri, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
                } catch (e: Exception) {
                    note.failed()
                    throw e
                }
                note.done(uri, kind)
            }

            override fun abandon() {
                runCatching(out::close)
                files.delete(uri, null, null)
                note.failed()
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

        /** Large enough that it won't be done before the owner wonders whether it started. */
        const val SLOW_BYTES = 5L * 1024 * 1024
    }
}

/** A download's notification, as a browser shows one: how far it has got, then a tap that opens
 * the file. The page hands a file over in pieces, and a big one takes minutes from away. */
class DownloadNote(private val context: Context, private val name: String, private val size: Long) {
    private val manager = context.getSystemService(NotificationManager::class.java)
    private val id = next.incrementAndGet()
    private var got = 0L
    private var shownAt = SystemClock.elapsedRealtime()

    init {
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL, context.getString(R.string.channel_downloads), NotificationManager.IMPORTANCE_LOW),
        )
        post(progress())
    }

    fun add(bytes: Int) {
        got += bytes
        // Android drops a note's updates past a few a second, which could be the last one.
        val now = SystemClock.elapsedRealtime()
        if (now - shownAt < EVERY_MS) return
        shownAt = now
        post(progress())
    }

    fun done(uri: Uri, type: String) {
        val view = Intent(Intent.ACTION_VIEW)
            .setDataAndType(uri, type)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        // A tap that opens nothing would look like the download that never was: the Downloads list
        // instead, when nothing on the phone opens this type.
        val open = if (context.packageManager.resolveActivity(view, 0) != null) view
        else Intent(DownloadManager.ACTION_VIEW_DOWNLOADS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        val tap = PendingIntent.getActivity(context, id, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        post(
            builder(android.R.drawable.stat_sys_download_done)
                .setContentTitle(name)
                .setContentText(context.getString(R.string.download_done, size(got)))
                .setContentIntent(tap)
                .setAutoCancel(true)
                .build(),
        )
    }

    fun failed() = post(
        builder(android.R.drawable.stat_notify_error)
            .setContentTitle(name)
            .setContentText(context.getString(R.string.download_failed))
            .setAutoCancel(true)
            .build(),
    )

    /** For a file that goes on elsewhere once whole, as the app's own update does to the installer. */
    fun cancel() = manager.cancel(TAG, id)

    private fun progress(): Notification {
        // A box that named no size, or a file that outgrew it, gets the bar that only moves.
        val known = size > 0 && got <= size
        val text = if (known) context.getString(R.string.download_of, size(got), size(size)) else size(got)
        return builder(android.R.drawable.stat_sys_download)
            .setContentTitle(name)
            .setContentText(text)
            .setProgress(PARTS, if (known) (got * PARTS / size).toInt() else 0, !known)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(Notification.CATEGORY_PROGRESS)
            .build()
    }

    private fun builder(icon: Int) = Notification.Builder(context, CHANNEL).setSmallIcon(icon)

    private fun size(bytes: Long) = Formatter.formatShortFileSize(context, bytes)

    private fun post(note: Notification) = runCatching { manager.notify(TAG, id, note) }

    companion object {
        const val CHANNEL = "downloads"
        const val TAG = "download"
        private const val PARTS = 1000
        private const val EVERY_MS = 500L
        // Above every other note's id: Channels.clear cancels id 100 whatever its tag.
        private val next = AtomicInteger(1000)
    }
}
