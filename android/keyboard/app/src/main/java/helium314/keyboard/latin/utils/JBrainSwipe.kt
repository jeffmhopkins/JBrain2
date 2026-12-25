// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin.utils

import android.content.Context
import android.net.Uri
import java.io.File
import java.security.MessageDigest

/** Google's swipe library, handed over by the JBrain app, which downloads it and checks it against
 * the same checksum this keyboard expects. The library never comes from anywhere else: this keyboard
 * has no internet permission, and the JBrain app hands it only to a caller signed with its own key.
 * Copied into place only if it hashes right, so a wrong file is never loaded. */
object JBrainSwipe {
    private val LIBRARY: Uri = Uri.parse("content://com.jbrain.app.swipe/library")
    private const val MAX_BYTES = 8 * 1024 * 1024

    /** True when [into] now holds the library. Never throws: no library only means no swiping. */
    @JvmStatic
    fun fetch(context: Context, into: File, checksum: String): Boolean = runCatching {
        val bytes = context.contentResolver.openInputStream(LIBRARY)?.use { input ->
            val out = java.io.ByteArrayOutputStream()
            val buf = ByteArray(64 * 1024)
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                if (out.size() + n > MAX_BYTES) return@runCatching false
                out.write(buf, 0, n)
            }
            out.toByteArray()
        } ?: return@runCatching false
        val sum = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
        if (sum != checksum) return@runCatching false
        val part = File(into.path + ".part")
        part.writeBytes(bytes)
        // Read-only, as upstream's own library import leaves it: Android 14 refuses to load
        // writable code.
        part.setReadOnly()
        part.renameTo(into)
    }.getOrDefault(false)
}
