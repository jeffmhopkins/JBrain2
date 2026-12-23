package com.jbrain.app

import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.content.FileProvider
import java.io.File

/** Where a file the page hands over ends up. */
enum class Keep { DOWNLOADS, CLIPBOARD, SHARE }

/** A long press on a picture, as a phone's browser offers it: copy it, download it or share it.
 * WebView has no such menu of its own. The page fetches the picture with its own session and
 * sends it over the same way as a download; copying and sharing hold it in the app's cache. */
object Pictures {
    private const val FOLDER = "pictures"
    private const val DAY_MS = 24 * 60 * 60 * 1000L

    /** Only the box's own pictures: anything else would be the app fetching a stranger's address
     * with the owner's session. */
    fun isPicture(url: String): Boolean =
        NavigationPolicy.sameOrigin(OWNER_ORIGIN, url) && url.startsWith("$OWNER_ORIGIN/") ||
            url.startsWith("blob:$OWNER_ORIGIN/") ||
            url.startsWith("data:image/")

    /** The menu itself; [done] hears what was picked, and nothing if it was dismissed. */
    fun menu(activity: Activity, done: (Keep) -> Unit) {
        val keeps = listOf(Keep.CLIPBOARD, Keep.DOWNLOADS, Keep.SHARE)
        val labels = listOf(R.string.picture_copy, R.string.picture_download, R.string.picture_share)
        AlertDialog.Builder(activity)
            .setItems(labels.map(activity::getString).toTypedArray()) { _, i -> done(keeps[i]) }
            .show()
    }

    /** A file in the app's cache that, once whole, goes on the clipboard or to the share sheet. */
    fun open(context: Context, name: String, type: String, keep: Keep): PageBridge.Saver {
        val folder = File(context.cacheDir, FOLDER).apply { mkdirs() }
        // What was copied a day ago has long been pasted, or never will be.
        folder.listFiles()?.filter { it.lastModified() < System.currentTimeMillis() - DAY_MS }?.forEach { it.deleteRecursively() }
        val file = File(File(folder, System.nanoTime().toString()).apply { mkdirs() }, Downloads.safeName(name))
        val out = file.outputStream()
        return object : PageBridge.Saver {
            override fun write(chunk: ByteArray) = out.write(chunk)

            override fun finish() {
                out.close()
                val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
                if (keep == Keep.SHARE) share(context, uri, type) else copy(context, uri)
            }

            override fun abandon() {
                runCatching(out::close)
                file.parentFile?.deleteRecursively()
            }
        }
    }

    // Android grants the app that pastes it a read of the file; it shows its own "Copied" too.
    private fun copy(context: Context, uri: Uri) {
        val clips = context.getSystemService(ClipboardManager::class.java)
        clips.setPrimaryClip(ClipData.newUri(context.contentResolver, "Image", uri))
    }

    private fun share(context: Context, uri: Uri, type: String) {
        val send = Intent(Intent.ACTION_SEND)
            .setType(type.ifEmpty { "image/*" })
            .putExtra(Intent.EXTRA_STREAM, uri)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        // The chooser shows the picture from this, and hands the grant on to what is picked.
        send.clipData = ClipData.newRawUri(null, uri)
        context.startActivity(Intent.createChooser(send, null))
    }
}
