package com.jbrain.app.dictate

import com.jbrain.app.notify.Sse
import java.io.Closeable
import java.io.InputStream
import java.util.UUID
import java.util.concurrent.atomic.AtomicInteger
import org.json.JSONObject

/** A listening's live words, Gboard's way: while a phrase is still being said, the words the box
 * has made of it so far (docs/plans/LIVE_DICTATION_PLAN.md). Each phrase's upload carries this
 * listening's [id] and its own number ([tag]); the box answers on one event stream beside them
 * (`GET /api/dictate/live`), and only when its live engine is the one chosen in Models → Speech.
 * A box that hears after each pause says so first, and the stream ends there.
 *
 * Live words are only ever shown, never typed: a phrase's words still land from its upload, as
 * they always have ([Hearing]). So a stream that fails costs the live words and nothing else.
 *
 * [show] gets the words to show now, or "" to show none. It is called from the stream's thread. */
class LiveWords(
    private val open: (path: String) -> Pair<InputStream, Closeable>,
    private val show: (String) -> Unit,
) {
    val id: String = UUID.randomUUID().toString().replace("-", "")
    private val count = AtomicInteger()
    private val done = HashSet<Int>()
    private var showing: Int? = null
    private val lock = Any()
    @Volatile private var line: Closeable? = null
    @Volatile private var stopped = false

    /** The query a phrase's upload carries: this listening, and the phrase's own number. */
    fun tag(): String = "listen=$id&n=${count.getAndIncrement()}"

    fun start(): LiveWords {
        Thread({ read() }, "live-words").apply { isDaemon = true }.start()
        return this
    }

    /** Listening is over: the stream is let go, and whatever was showing goes. */
    fun stop() {
        stopped = true
        runCatching { line?.close() }
        clear()
    }

    /** A phrase's words landed from its upload. Phrases land in the order said, so it is the
     * earliest one not yet done: marked done here too, so a live update for it that the stream
     * delivers after its words can't show again beside them. */
    fun landed() = synchronized(lock) {
        val n = (0 until count.get()).firstOrNull { it !in done } ?: return@synchronized
        done += n
        if (showing == n) {
            showing = null
            show("")
        }
    }

    /** Something went wrong: nothing live stays on screen over it. */
    fun clear() = synchronized(lock) {
        if (showing != null) {
            showing = null
            show("")
        }
    }

    private fun read() {
        try {
            val (input, closing) = open("$PATH?listen=$id")
            line = closing
            if (stopped) return closing.close()
            closing.use {
                val events = Sse(input)
                while (!stopped) {
                    val event = events.next() ?: break
                    if (!heard(event.data)) break
                }
            }
        } catch (_: Exception) {
            // The live words are a nicety beside the phrases: losing them is not worth a word.
        }
    }

    /** One event from the box; false once the stream has nothing more to say. */
    internal fun heard(data: String): Boolean {
        val event = runCatching { JSONObject(data) }.getOrNull() ?: return true
        if (event.has("live")) return event.optBoolean("live")
        val n = event.optInt("n", -1).takeIf { it >= 0 } ?: return true
        synchronized(lock) {
            if (event.optBoolean("done")) {
                done += n
                if (showing == n) {
                    showing = null
                    show("")
                }
            } else if (n !in done && !stopped) {
                val text = event.optString("text")
                if (text.isNotEmpty()) {
                    showing = n
                    show(text)
                }
            }
        }
        return true
    }

    companion object {
        const val PATH = "/api/dictate/live"

        /** The box sends a keepalive every 15 s through a pause. */
        const val READ_MS = 45_000
    }
}
