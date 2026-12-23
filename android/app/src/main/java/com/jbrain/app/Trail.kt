package com.jbrain.app

import com.jbrain.boxlink.Http
import android.content.Context
import android.util.Log
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import org.json.JSONArray
import org.json.JSONObject

/** The app's own account of what it did, sent to the box for whoever is debugging the phone
 * (`GET /api/debug/phone-logs`). The phone has no terminal and the owner no adb, so a service that
 * quietly stops away from home leaves no trace anywhere else.
 *
 * Kept on the phone until the box has it: a line that is down can't send its own news, so each
 * waits for the next time the box answers. Only short facts go in (an event name and a few
 * scalars), and text is scrubbed of links and long tokens here and again on the box, so nothing
 * secret rides along. Pure apart from [of], so it is JVM-unit-tested. */
class Trail(
    private val lines: Lines,
    private val clock: () -> Long = System::currentTimeMillis,
    private val echo: (String) -> Unit = {},
) {
    /** Where the lines wait: a file in the app, a list in the tests. */
    interface Lines {
        /** Adds [line]; how many of the oldest the cap dropped to make room. */
        fun append(line: String): Int
        fun peek(max: Int): List<String>
        fun drop(count: Int)
        fun size(): Int
    }

    private val lock = Any()
    private var seq = 0L

    /** Lines lost to the cap since the box last heard, so a gap in the trail says it is one. */
    @Volatile private var lost = 0

    fun note(event: String, vararg fields: Pair<String, Any?>) {
        val o = JSONObject().put("at", clock()).put("event", event)
        val f = JSONObject()
        for ((k, v) in fields.take(MAX_FIELDS)) {
            f.put(k.take(MAX_KEY), plain(v))
        }
        if (f.length() > 0) o.put("fields", f)
        val line = synchronized(lock) {
            o.put("seq", ++seq)
            o.toString().also { lost += lines.append(it) }
        }
        runCatching { echo(line) }
    }

    /** [note] for a failure: what kind of error, and its message scrubbed. */
    fun failed(event: String, e: Throwable, vararg fields: Pair<String, Any?>) =
        note(event, *fields, "error" to e.javaClass.simpleName, "message" to e.message)

    /** Sends what waits, a few batches at most. Each batch leaves the phone only once the box
     * has it. True when nothing is left. */
    fun ship(appVersion: Long, call: (method: String, path: String, body: String?) -> Http.Answer): Boolean {
        repeat(BATCHES) {
            val (batch, told) = synchronized(lock) { lines.peek(BATCH) to lost }
            if (batch.isEmpty()) return true
            val body = JSONObject()
                .put("app_version", appVersion)
                .put("lost", told)
                .put("lines", JSONArray(batch.mapNotNull { runCatching { JSONObject(it) }.getOrNull() }))
                .toString()
            val answer = try {
                call("POST", PATH, body)
            } catch (_: Exception) {
                return false
            }
            synchronized(lock) {
                if (answer.status !in setOf(200, 204, 413, 422)) return false
                // The cap may have trimmed the front while the batch was on its way, counting those
                // as lost: drop only what is still there, and uncount what the box did get.
                val left = sent(lines.peek(batch.size), batch)
                lost = if (answer.status == 413 || answer.status == 422) {
                    // A batch the box will never take would wedge every line behind it; its loss is told next.
                    lost + left
                } else {
                    (lost - told - (batch.size - left)).coerceAtLeast(0)
                }
                lines.drop(left)
            }
            if (batch.size < BATCH) return true
        }
        return synchronized(lock) { lines.size() == 0 }
    }

    companion object {
        const val PATH = "/api/app/logs"
        const val BATCH = 200
        const val BATCHES = 3
        const val MAX_FIELDS = 16
        const val MAX_KEY = 40
        const val MAX_TEXT = 200

        /** How many lines at the front of [front] were in [batch], which a trim may have cut into.
         * Each line is unique (its seq and time), so membership is enough. */
        internal fun sent(front: List<String>, batch: List<String>): Int {
            val sent = batch.toSet()
            return front.takeWhile { it in sent }.size
        }

        private val HOST = Regex("""\b(?:[A-Za-z0-9-]+\.)+[a-z]{2,}\b(?!\.[A-Za-z])""")
        private val LINK = Regex("""[a-zA-Z][a-zA-Z0-9+.-]*://\S+""")
        private val TOKEN = Regex("""[A-Za-z0-9_\-+/=%]{24,}""")

        /** A link can carry a secret in its path or query, a long unbroken run of letters and
         * digits is far likelier a token than anything a reader needs, and a host name says where
         * the box is reached from outside. An address stays: on the home network it is the clue. */
        fun scrub(text: String): String =
            HOST.replace(TOKEN.replace(LINK.replace(text, "<link>"), "<token>"), "<host>").take(MAX_TEXT)

        private fun plain(v: Any?): Any = when (v) {
            null -> JSONObject.NULL
            is Boolean, is Int, is Long -> v
            is Double -> if (v.isFinite()) v else v.toString()
            is Float -> if (v.isFinite()) v.toDouble() else v.toString()
            is Enum<*> -> v.name.lowercase()
            else -> scrub(v.toString())
        }

        @Volatile private var one: Holder? = null

        /** The app's one trail, with the box to send it to. Device-protected: a service started
         * after a restart runs before the first unlock, and is worth a line too. */
        fun of(context: Context): Holder = one ?: synchronized(this) {
            one ?: Holder(context.applicationContext).also { one = it }
        }
    }

    class Holder internal constructor(private val context: Context) {
        val trail = Trail(
            FileLines(File(context.createDeviceProtectedStorageContext().filesDir, "trail.ndjson")),
            echo = { Log.i("jbrain", it) },
        )
        private val work = Executors.newSingleThreadExecutor { Thread(it, "trail").apply { isDaemon = true } }
        private val due = AtomicBoolean(false)

        fun note(event: String, vararg fields: Pair<String, Any?>) = trail.note(event, *fields)

        fun failed(event: String, e: Throwable, vararg fields: Pair<String, Any?>) = trail.failed(event, e, *fields)

        /** Sends what waits, off the caller's thread. A call while one is on its way is the same call. */
        fun shipSoon() {
            if (!due.compareAndSet(false, true)) return
            work.execute {
                due.set(false)
                // Before the first unlock the pairing can't be read; nothing here may end the app.
                runCatching {
                    val app = context as App
                    if (app.pairing.confirmed) trail.ship(BuildConfig.VERSION_CODE.toLong(), app.ownerSite::call)
                }
            }
        }
    }
}

/** Newline-delimited JSON on disk, appended to as lines come and rewritten only when lines are
 * sent or the cap trims the oldest. */
class FileLines(private val file: File, private val capacity: Int = CAP) : Trail.Lines {
    private val lines = ArrayDeque<String>()

    init {
        runCatching { if (file.exists()) file.readLines().forEach { if (it.isNotBlank()) lines.addLast(it) } }
    }

    override fun append(line: String): Int {
        lines.addLast(line)
        if (lines.size <= capacity) {
            runCatching { file.appendText(line + "\n") }
            return 0
        }
        // Trim well under the cap, so a phone long out of reach rewrites the file once in a while
        // rather than on every line.
        var dropped = 0
        while (lines.size > capacity - capacity / 10) {
            lines.removeFirst()
            dropped++
        }
        persist()
        return dropped
    }

    override fun peek(max: Int): List<String> = lines.take(max)

    override fun drop(count: Int) {
        repeat(minOf(count, lines.size)) { lines.removeFirst() }
        persist()
    }

    override fun size(): Int = lines.size

    private fun persist() {
        runCatching { file.writeText(if (lines.isEmpty()) "" else lines.joinToString("\n", postfix = "\n")) }
    }

    private companion object {
        // Days of a quiet phone, or an afternoon of a line that keeps dropping.
        const val CAP = 2000
    }
}
