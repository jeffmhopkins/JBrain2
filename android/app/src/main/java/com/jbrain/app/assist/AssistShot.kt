package com.jbrain.app.assist

import android.graphics.Bitmap
import android.os.SystemClock
import android.webkit.WebResourceResponse
import androidx.core.graphics.scale
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream

/** The screen the owner was on when they held the power button, for the assist page to attach.
 * In memory only: it may show anything (a bank balance, a message), so it never touches storage,
 * and it lapses on its own in case the sheet is never closed properly. */
object AssistShot {
    const val PATH = "/__assist/shot.jpg"
    private const val KEEP_MS = 5 * 60_000L
    private const val LONG_SIDE = 1600
    private const val QUALITY = 85

    internal var clock: () -> Long = SystemClock::elapsedRealtime

    @Volatile private var held: Pair<ByteArray, Long>? = null

    fun hold(jpeg: ByteArray) {
        held = jpeg to clock()
    }

    fun hold(bitmap: Bitmap) = hold(jpeg(bitmap))

    /** The shot, while it is fresh. */
    fun take(): ByteArray? {
        val (bytes, at) = held ?: return null
        if (clock() - at > KEEP_MS) {
            held = null
            return null
        }
        return bytes
    }

    fun clear() {
        held = null
    }

    /** What the WebView answers for [PATH]. Not cached: the next hold is another screen. */
    fun response(): WebResourceResponse {
        val headers = mapOf("Cache-Control" to "no-store")
        val bytes = take() ?: return WebResourceResponse("text/plain", "utf-8", 404, "Not Found", headers, ByteArrayInputStream(ByteArray(0)))
        return WebResourceResponse("image/jpeg", null, 200, "OK", headers, ByteArrayInputStream(bytes))
    }

    private fun jpeg(bitmap: Bitmap): ByteArray {
        val long = maxOf(bitmap.width, bitmap.height)
        // A phone screen is ~2.4k tall; the model sees no more than this, and the upload is smaller.
        val scaled = if (long <= LONG_SIDE) bitmap else bitmap.scale(bitmap.width * LONG_SIDE / long, bitmap.height * LONG_SIDE / long)
        // A hardware bitmap can't be compressed directly.
        val plain = if (scaled.config == Bitmap.Config.HARDWARE) scaled.copy(Bitmap.Config.ARGB_8888, false) else scaled
        return ByteArrayOutputStream().also { plain.compress(Bitmap.CompressFormat.JPEG, QUALITY, it) }.toByteArray()
    }
}
