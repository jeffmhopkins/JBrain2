package com.jbrain.app.dictate

import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Binder
import android.os.IBinder
import android.os.ParcelFileDescriptor
import android.os.Process
import com.jbrain.app.App
import com.jbrain.app.Trail
import com.jbrain.app.notify.BoxSession
import com.jbrain.voice.IHeard
import com.jbrain.voice.IVoice
import java.io.DataInputStream
import java.io.EOFException
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import org.json.JSONObject

/** JBrain Keyboard's way to the box (`IVoice`): the keyboard records, as the input method on screen
 * may, and hands the audio over a pipe; this app cuts it into phrases ([Ear.Cutter], the composer's
 * rules), streams each to the box while it is said ([Hearing]) and hands back the words. The
 * keyboard has no internet permission, so this is its only road out, and it answers only an app
 * signed with this app's own key: everything typed near the mic passes through it. */
class VoiceService : Service() {
    private val trail by lazy { Trail.of(this) }
    private val rewrites = Executors.newSingleThreadExecutor { Thread(it, "keyboard-rewrite").apply { isDaemon = true } }

    private val binder = object : IVoice.Stub() {
        override fun listen(audio: ParcelFileDescriptor, heard: IHeard) {
            if (!ours()) return audio.close()
            Thread({ hear(audio, heard, GateSetting.load(this@VoiceService)) }, "keyboard-hear").apply { isDaemon = true }.start()
        }

        override fun listenWith(audio: ParcelFileDescriptor, gate: String, heard: IHeard) {
            if (!ours()) return audio.close()
            val chosen = Ear.Gate.named(gate) ?: KEYBOARD_GATE
            Thread({ hear(audio, heard, chosen) }, "keyboard-hear").apply { isDaemon = true }.start()
        }

        override fun rewrite(text: String, preset: String, heard: IHeard) {
            if (!ours()) return
            rewrites.execute { rewriteNow(text, preset, heard) }
        }

        override fun rewriteAs(text: String, instruction: String, heard: IHeard) {
            if (!ours()) return
            rewrites.execute { rewriteNow(text, CUSTOM, heard, instruction) }
        }

        override fun rewriteHow(text: String, preset: String, instruction: String?, how: String?, heard: IHeard) {
            if (!ours()) return
            rewrites.execute { rewriteNow(text, preset, heard, instruction, how) }
        }

        override fun noted(event: String, fields: String) {
            if (!ours() || !NOTED_EVENT.matches(event)) return
            val json = runCatching { JSONObject(fields) }.getOrNull() ?: return
            val pairs = json.keys().asSequence().take(Trail.MAX_FIELDS).map { k ->
                // Plain values only: anything nested is left out rather than passed along whole.
                val v = json.opt(k)
                k to (if (v is Boolean || v is Number || v is String) v else null)
            }.toList()
            trail.note("keyboard.$event", *pairs.toTypedArray())
            // A listening that stopped on its own is what the trail is wanted for.
            if (event == "mic_stopped" && json.optString("why") != "tap") trail.shipSoon()
        }
    }

    override fun onBind(intent: Intent): IBinder = binder

    override fun onDestroy() {
        rewrites.shutdownNow()
        // Most of a gigabyte while loaded (it also goes after a few idle minutes).
        PhoneEar.release()
        super.onDestroy()
    }

    private fun ours() =
        packageManager.checkSignatures(Process.myUid(), Binder.getCallingUid()) == PackageManager.SIGNATURE_MATCH

    private fun hear(audio: ParcelFileDescriptor, heard: IHeard, gate: Ear.Gate) {
        val app = application as App
        // Picked on the keyboard's setup screen, and only once the model is on the phone.
        val onPhone = PhoneEar.chosen(this)
        trail.note("keyboard.listen", "on_phone" to onPhone)
        if (onPhone) PhoneEar.warm(this)
        // The words so far while a phrase is said: from the box's live engine when it is chosen
        // there, or glimpsed by the phone's own model for each phrase it hears ([Glimpse]).
        val screen = Glimpse.Screen { words -> runCatching { heard.partial(words) } }
        val pace = Glimpse.Pace()
        val glimpse = { PhoneEar.glimpse(screen, pace) }
        val live = if (onPhone) null else LiveWords(
            open = { path ->
                val answer = app.box.open(path, "text/event-stream", LiveWords.READ_MS)
                if (answer.status != 200) {
                    answer.close()
                    throw IOException("live words answered ${answer.status}")
                }
                answer.body to answer
            },
            show = { words -> runCatching { heard.partial(words) } },
        ).start()
        val toBox = object : Hearing.Box {
            override fun open(): Hearing.Line {
                val n = live?.next()
                val path = if (live != null && n != null) "$PATH?${live.tag(n)}" else PATH
                val (session, upload) = app.box.upload(app.link, path, TYPE, TIMEOUT_MS)
                return object : Hearing.Line {
                    override fun write(pcm: ByteArray) = upload.write(pcm)
                    override fun finish(): Pair<Int, String> = try {
                        upload.finish().use {
                            // Lapsed: the whole phrase goes again, and signs in afresh first.
                            if (it.status == 401) app.box.lapsed(session)
                            it.status to it.body.readNBytes(MAX_ANSWER).decodeToString()
                        }
                    } finally {
                        if (n != null) live?.landed(n)
                    }
                    override fun cancel() {
                        if (n != null) live?.landed(n)
                        upload.close()
                    }
                }
            }

            override fun whole(pcm: ByteArray) = app.box.post(PATH, TYPE, pcm, TIMEOUT_MS)
        }
        val hearBox: Hearing.Box = if (onPhone) {
                PhoneEar.Here(this, toBox, glimpse) { trail.failed("keyboard.phone_ear_failed", it) }
            } else {
                // Told once a listening: a strip note on each phrase would hide the words landing.
                val told = AtomicBoolean(false)
                Spare(
                    toBox,
                    canHear = { PhoneEar.ready(this) && !PhoneEar.broken },
                    hear = { PhoneEar.hear(this, it) },
                    fellOver = { why, cause ->
                        if (told.compareAndSet(false, true)) {
                            val reason = "why" to why.name
                            if (cause != null) trail.failed("keyboard.fell_over", cause, reason) else trail.note("keyboard.fell_over", reason)
                            val status = if (why == Spare.Why.BOX_FAILED) FELL_OVER_BOX_FAILED else FELL_OVER
                            runCatching { heard.status(status) }
                        }
                    },
                    phoneFailed = { trail.failed("keyboard.phone_ear_failed", it) },
                    warm = { PhoneEar.warm(this) },
                    down = BOX_DOWN,
                    glimpse = glimpse,
                )
            }
        val hearing = Hearing(
            box = hearBox,
            heard = { words ->
                Spoken.apply(words).takeIf { it.isNotEmpty() }?.let { runCatching { heard.phrase(it) } }
            },
            trouble = { why ->
                live?.clear()
                screen.clear()
                trail.note("keyboard.trouble", "why" to why.name)
                runCatching { heard.status(why.name.lowercase()) }
            },
            waiting = { phrases -> runCatching { heard.working(phrases) } },
            answered = { n, tookMs, again, lost ->
                // The slow, the sent-again and the lost: what a dictation that stalled shows.
                if (tookMs > SLOW_MS || again || lost != null) {
                    trail.note("keyboard.phrase", "n" to n, "took_ms" to tookMs, "again" to again, "lost" to lost?.name)
                }
            },
        )
        val rescue = Rescue()
        val cutter = Ear.Cutter(gate = gate, live = rescue.counting(hearing), lift = LIFT, room = rooms.recall())
        val frame = ByteArray(Ear.FRAME * 2)
        val samples = FloatArray(Ear.FRAME)
        val order = ByteBuffer.wrap(frame).order(ByteOrder.LITTLE_ENDIAN)
        // How long the keyboard's mic gave sound and how loud, so a listening that heard nothing
        // says whether the mic was silent (starting, or held by another app) or the gate shut.
        var frames = 0
        var firstSound = -1
        var peak = 0f
        try {
            DataInputStream(ParcelFileDescriptor.AutoCloseInputStream(audio)).use { input ->
                while (true) {
                    try {
                        input.readFully(frame)
                    } catch (_: EOFException) {
                        break
                    }
                    order.rewind()
                    var loudest = 0f
                    for (i in samples.indices) {
                        samples[i] = order.short / 32768f
                        loudest = maxOf(loudest, kotlin.math.abs(samples[i]))
                    }
                    rescue.frame(frame, samples)
                    if (firstSound < 0 && loudest > 0f) firstSound = frames
                    peak = maxOf(peak, loudest)
                    frames++
                    cutter.push(samples)
                    if (frames % 25 == 0) rooms.remember(cutter.room)
                }
            }
        } catch (e: Exception) {
            trail.failed("keyboard.listen_failed", e)
        }
        cutter.flush()
        hearing.close()
        if (rescue.needed) {
            sendWhole(hearBox, rescue, heard)
        } else if (rescue.kept == 0 && firstSound >= 0 && frames * FRAME_MS >= NOTHING_MS) {
            // A mic that gave only silence has had its own note from the keyboard already.
            runCatching { heard.status(NOTHING_HEARD) }
        }
        live?.stop()
        screen.clear()
        live?.let { trail.note("keyboard.live", "open_ms" to it.openMs, "box_live" to it.boxLive, "shown" to it.shown) }
        if (screen.shown > 0) trail.note("keyboard.glimpsed", "shown" to screen.shown)
        runCatching { heard.done() }
        trail.note(
            "keyboard.listened",
            "audio_ms" to frames * FRAME_MS,
            "silent_ms" to (if (firstSound < 0) frames else firstSound) * FRAME_MS,
            "peak_db" to if (peak > 0f) (20 * kotlin.math.log10(peak)).toInt() else null,
            "loud_ms" to rescue.loudMs,
            "phrases" to rescue.begun,
            "kept" to rescue.kept,
        )
        trail.shipSoon()
    }

    /** A listening with speech in it whose gate kept no phrase: all of it goes to the box as one,
     * so what was said lands, or the keyboard says nothing was heard. */
    private fun sendWhole(box: Hearing.Box, rescue: Rescue, heard: IHeard) {
        val pcm = rescue.pcm()
        runCatching { heard.working(1) }
        val answer = runCatching { box.whole(pcm) }
        val status = answer.getOrNull()?.first
        val words = answer.getOrNull()?.takeIf { it.first == 200 }
            ?.let { runCatching { JSONObject(it.second).optString("text") }.getOrNull() }
            ?.let { Spoken.apply(it) }.orEmpty()
        trail.note(
            "keyboard.rescued",
            "loud_ms" to rescue.loudMs,
            "audio_ms" to pcm.size / 32,
            "status" to status,
            "chars" to words.length,
        )
        runCatching { heard.working(0) }
        val trouble = when {
            words.isNotEmpty() -> null
            status == null -> when (val e = answer.exceptionOrNull()) {
                is Hearing.Lost -> e.why.name.lowercase()
                is BoxSession.Refused -> "refused"
                else -> "unreachable"
            }
            status == 401 || status == 403 -> "refused"
            status == 503 -> "no_stt"
            status != 200 -> "failed"
            else -> NOTHING_HEARD
        }
        runCatching { if (trouble == null) heard.phrase(words) else heard.status(trouble) }
    }

    private fun rewriteNow(text: String, preset: String, heard: IHeard, instruction: String? = null, how: String? = null) {
        // Blank only for an ask writing into an empty box.
        val writes = preset == CUSTOM && !instruction.isNullOrBlank()
        if ((text.isBlank() && !writes) || text.length > MAX_REWRITE) {
            runCatching { heard.status("failed") }
            return
        }
        val body = JSONObject().put("text", text).put("preset", preset)
            .apply {
                if (instruction != null) put("instruction", instruction)
                // Passed through as the keyboard built it; a malformed one is simply left out.
                how?.let { runCatching { JSONObject(it) }.getOrNull() }?.let { put("how", it) }
            }.toString()
        val result = runCatching { (application as App).box.call("POST", DictateIme.REWRITE, body, DictateIme.REWRITE_TIMEOUT_MS) }
        val (code, answer) = result.getOrElse {
            trail.failed("keyboard.rewrite_failed", it)
            runCatching { heard.status("unreachable") }
            return
        }
        val out = if (code == 200) runCatching { JSONObject(answer).getString("text") }.getOrNull() else null
        if (out.isNullOrEmpty()) {
            trail.note("keyboard.rewrite_refused", "status" to code)
            runCatching { heard.status("failed") }
        } else {
            runCatching { heard.rewritten(out) }
        }
    }

    private companion object {
        /** The room this mic last heard, kept for the next listening ([Ear.RoomMemory]). */
        val rooms = Ear.RoomMemory()

        const val PATH = DictateIme.PATH
        const val TYPE = "application/octet-stream"
        const val TIMEOUT_MS = DictateIme.TIMEOUT_MS
        const val MAX_REWRITE = DictateIme.MAX_REWRITE
        const val MAX_ANSWER = 64 * 1024
        const val CUSTOM = "custom"
        /** Told to the keyboard (`IHeard.status`) when the phone heard what the box couldn't:
         * unreachable, or reached but its speech-to-text failing. */
        const val FELL_OVER = "on_phone"
        const val FELL_OVER_BOX_FAILED = "on_phone_box_failed"
        // Each mic tap is its own listening; the box being down outlasts one.
        val BOX_DOWN = Spare.Down()
        val KEYBOARD_GATE = Ear.Gate.LOW
        // One of the keyboard's frames ([Ear.FRAME] samples at 16 kHz).
        private const val FRAME_MS = 20
        // A listening this long that heard nothing says so.
        private const val NOTHING_MS = 2_000
        const val NOTHING_HEARD = "nothing_heard"
        private val NOTED_EVENT = Regex("[a-z_]{1,32}")
        // A phrase's words this long after it ended held up every phrase after it.
        private const val SLOW_MS = 3_000L
        // The keyboard's raw mic against the browser's, with its automatic gain (+12 dB).
        const val LIFT = 4.0
    }
}
