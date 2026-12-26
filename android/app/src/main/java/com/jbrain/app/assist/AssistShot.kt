package com.jbrain.app.assist

import android.graphics.Bitmap
import android.os.SystemClock
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import androidx.core.graphics.scale
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream

/** The screen the owner was on when they held the power button, for the assist page to attach.
 * In memory only: it may show anything (a bank balance, a message), so it never touches storage,
 * and it lapses on its own in case the sheet is never closed properly. */
object AssistShot {
    const val PATH = "/__assist/shot.jpg"

    /** The box's "turn on screenshots" link: the app opens the accessibility switch's page. */
    const val SETUP = "/__assist/screen-setup"

    /** Carried by the box's own fetch of [SETUP]: an `<img>` or a frame can't set a header, and
     * another origin's fetch would need a preflight first, so only the sheet's page opens it. */
    const val SETUP_HEADER = "X-Assist-Setup"

    fun isSetup(request: WebResourceRequest) =
        request.url.path == SETUP && request.method == "GET" && request.requestHeaders[SETUP_HEADER] == "1"

    /** Whether a hold can take the screen at all; the page says how to turn it on if not. */
    fun setupResponse(context: android.content.Context): WebResourceResponse {
        android.os.Handler(android.os.Looper.getMainLooper()).post { AssistScreen.openSetup(context) }
        return WebResourceResponse("text/plain", "utf-8", 204, "No Content", mapOf("Cache-Control" to "no-store"), "".byteInputStream())
    }
    private const val KEEP_MS = 5 * 60_000L
    private const val LONG_SIDE = 2560
    private const val QUALITY = 85

    internal var clock: () -> Long = SystemClock::elapsedRealtime

    @Volatile private var held: Pair<ByteArray, Long>? = null

    /** Which hold the shot belongs to: a sheet closing late must not clear the next hold's. */
    @Volatile var generation = 0L
        private set

    /** Why this hold has no shot, for the page to say: `off` (Android offered none, usually its
     * screen-sharing switch being off), `none` (the screen can't be captured), `late` (it never came). */
    @Volatile var missed: String? = null
        private set

    /** Sheets open now: a service worker's request can't say which WebView it came from, so it
     * is answered only while there is a sheet to have asked. */
    @Volatile var sheets = 0
        internal set

    /** A sheet is open ahead of its shot, and waits for it ([afterShot]) before drawing anything
     * the picture would catch. */
    @Volatile var expecting = false
        private set
    private val waiters = mutableListOf<() -> Unit>()

    // The hold's own generation is set when it starts (clear), so the sheet that opens ahead of
    // its shot still owns the shot that comes after.
    @Synchronized
    fun hold(jpeg: ByteArray) {
        held = jpeg to clock()
        settle()
    }

    fun has() = held != null

    @Synchronized
    fun expect() {
        expecting = true
    }

    /** The shot is in, or none is coming: whoever waits on it goes on. */
    fun settle() {
        val go = synchronized(this) {
            expecting = false
            waiters.toList().also { waiters.clear() }
        }
        go.forEach { it() }
    }

    /** Runs [then] once this hold's shot is settled, or after [maxMs] at the most. On the main thread. */
    fun afterShot(main: android.os.Handler, maxMs: Long, then: () -> Unit) {
        var ran = false
        val once = { if (!ran) { ran = true; then() } }
        val queued = synchronized(this) { if (expecting) waiters.add { main.post(once) } else false }
        if (!queued) return once()
        main.postDelayed(once, maxMs)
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
        synchronized(this) {
            generation++
            held = null
            missed = null
            // The sheet that waited is closing or being replaced: it draws nothing more, and a
            // late answer finds nobody expecting it ([AssistSession] then keeps no picture).
            expecting = false
            waiters.clear()
        }
    }

    fun miss(why: String) {
        if (held == null) missed = why
    }

    /** Clears the shot only if it is still the one of [of]. */
    @Synchronized
    fun clear(of: Long) {
        if (generation == of) clear()
    }

    /** What the WebView answers for [PATH]. Not cached: the next hold is another screen. */
    fun response(): WebResourceResponse {
        val headers = mapOf("Cache-Control" to "no-store")
        val bytes = take() ?: return missing(missed ?: "late")
        return WebResourceResponse("image/jpeg", null, 200, "OK", headers, ByteArrayInputStream(bytes))
    }

    /** Answered by every page but the sheet's, so the path never reaches the box either. */
    fun missing(why: String? = null) = WebResourceResponse(
        "text/plain", "utf-8", 404, "Not Found",
        mapOf("Cache-Control" to "no-store") + (why?.let { mapOf(REASON to it) } ?: emptyMap()),
        ByteArrayInputStream(ByteArray(0)),
    )

    /** For a request the page's service worker passed on rather than the page itself. */
    fun forWorker() = if (sheets > 0) response() else missing()

    const val REASON = "X-Assist-Shot"

    private fun jpeg(bitmap: Bitmap): ByteArray {
        val long = maxOf(bitmap.width, bitmap.height)
        // A phone screen (~2.4k tall) is kept whole: the page lays it exactly over the app under
        // the sheet, for the box's glass to blur, and a smaller copy would show soft there.
        val scaled = if (long <= LONG_SIDE) bitmap else bitmap.scale(bitmap.width * LONG_SIDE / long, bitmap.height * LONG_SIDE / long)
        // A hardware bitmap can't be compressed directly.
        val plain = if (scaled.config == Bitmap.Config.HARDWARE) scaled.copy(Bitmap.Config.ARGB_8888, false) else scaled
        return ByteArrayOutputStream().also { plain.compress(Bitmap.CompressFormat.JPEG, QUALITY, it) }.toByteArray()
    }
}
