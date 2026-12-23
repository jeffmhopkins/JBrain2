package com.jbrain.app.notify

import java.io.Closeable
import java.io.IOException
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import org.json.JSONObject

/** One phone's hold on the box's notification stream: signs in as the phone, reads events
 * as they come and hands each to [post], and tells the box how far it got.
 *
 * Where it got to is kept twice. [Mark] is this phone's own, sent back on every reconnect so
 * nothing is shown twice; the box's per-device cursor (the ack) is what a reinstalled app,
 * with no mark, starts from. */
class Listener(
    private val link: BoxSend,
    private val mark: Mark,
    /** Shows a note; false when the phone can show nothing (notifications off), so the
     * stream stops here and the notes wait on the box rather than being acked unseen. */
    private val post: (Note) -> Boolean,
    private val session: BoxSession = BoxSession(link),
    /** A hint for the app rather than a note for the owner: never shown, whatever it says. */
    private val signal: (Note) -> Unit = {},
    /** The box answered: a moment to catch up on what a hint might have missed. */
    private val connected: () -> Unit = {},
    /** The app's trail: the stream's answer, and how long it held. */
    private val log: (event: String, fields: Map<String, Any?>) -> Unit = { _, _ -> },
    private val ackAfterMs: Long = ACK_AFTER_MS,
    private val acks: ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor { r ->
        Thread(r, "notify-ack").apply { isDaemon = true }
    },
) {
    interface Mark {
        var seq: Long
    }

    @Volatile private var open: Closeable? = null
    @Volatile private var closed = false
    private val acked = AtomicLong(0)
    private val ackDue = AtomicBoolean(false)

    /** Reads the stream until it ends. Returns whether it got as far as hearing the box. */
    fun once(): Boolean {
        if (closed) return false
        val cookie = session.cookie(::hold)
        val headers = buildMap {
            put("Accept", "text/event-stream")
            put("Cookie", cookie)
            mark.seq.takeIf { it > 0 }?.let { put("Last-Event-ID", it.toString()) }
        }
        val answer = link.send("GET", STREAM, headers, readTimeoutMs = STREAM_READ_MS, held = ::hold)
        val began = System.nanoTime()
        var notes = 0
        runCatching { log("stream.answer", mapOf("status" to answer.status, "after" to mark.seq)) }
        answer.use {
            when (answer.status) {
                200 -> Unit
                401 -> {
                    // The session lapsed; the next pass signs in again straight away.
                    session.lapsed(cookie)
                    return true
                }
                // Only a plain no is a refusal. A box mid-update answers 502 or 503 for a minute,
                // and three of those must not end listening until the app is next opened.
                in BoxSession.REFUSALS -> throw BoxSession.Refused(answer.status)
                else -> throw IOException("stream answered ${answer.status}")
            }
            runCatching(connected)
            try {
                val events = Sse(answer.body)
                while (!closed) {
                    val event = events.next() ?: break
                    val note = Note.parse(event.data) ?: continue
                    if (closed) break
                    if (note.signal) {
                        runCatching { signal(note) }
                        continue
                    }
                    // One note that can't be shown must not stall every one after it.
                    if (!(runCatching { post(note) }.getOrNull() ?: true)) break
                    notes++
                    if (note.seq > 0) {
                        mark.seq = note.seq
                        ack(note.seq, cookie)
                    }
                }
            } finally {
                open = null
                val held = (System.nanoTime() - began) / 1_000_000
                runCatching { log("stream.ended", mapOf("held_ms" to held, "notes" to notes, "closed" to closed)) }
            }
        }
        return true
    }

    /** Cuts the line in use, at whatever stage it is; the next [once] dials again. */
    fun stop() {
        runCatching { open?.close() }
    }

    /** For good: nothing more is read or shown, whatever stage a pass is at. */
    fun close() {
        closed = true
        stop()
        acks.shutdown()
    }

    private fun hold(line: Closeable) {
        open = line
        if (closed) runCatching { line.close() }
    }

    /** One ack for a burst: a replay of a week's notes should not be a week of round trips. */
    private fun ack(seq: Long, session: String) {
        acked.set(seq)
        if (!ackDue.compareAndSet(false, true)) return
        runCatching {
            acks.schedule({
                ackDue.set(false)
                val body = JSONObject().put("seq", acked.get()).toString().toByteArray()
                runCatching {
                    link.send("POST", ACK, mapOf("Content-Type" to "application/json", "Cookie" to session), body).close()
                }
            }, ackAfterMs, TimeUnit.MILLISECONDS)
        }.onFailure { ackDue.set(false) }
    }

    companion object {
        const val STREAM = "/api/notifications/stream"
        const val SESSION = BoxSession.PATH
        const val ACK = "/api/notifications/ack"
        // The box sends a keepalive each minute; two missed and the line is taken for dead.
        const val STREAM_READ_MS = 150_000
        const val ACK_AFTER_MS = 2_000L
    }
}
