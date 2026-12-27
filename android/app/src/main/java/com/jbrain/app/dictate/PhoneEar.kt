package com.jbrain.app.dictate

import android.content.Context
import android.os.SystemClock
import androidx.core.content.edit
import com.jbrain.app.App
import com.k2fsa.sherpa.onnx.OfflineModelConfig
import com.k2fsa.sherpa.onnx.OfflineRecognizer
import com.k2fsa.sherpa.onnx.OfflineRecognizerConfig
import com.k2fsa.sherpa.onnx.OfflineTransducerModelConfig
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock
import org.json.JSONObject

/** The keyboard's words heard on the phone itself, by the same Parakeet the box runs (sherpa-onnx's
 * int8 export), so nothing said leaves the phone. Offered beside the box: the owner picks it on the
 * keyboard's setup screen, and once downloaded it also stands in whenever the box can't hear
 * ([Spare]). The model comes from the box (backend `phone_models.py`), which fetched it once from
 * its one pinned source. The phone never reaches past
 * the box, and keeps a file only if it hashes to the pin here too.
 *
 * It slots into [Hearing] as a [Hearing.Box] whose lines run the model instead of the network, so a
 * phrase is cut, ordered and counted (the amber mic) exactly as it is for the box. */
object PhoneEar {
    private const val PREFS = "dictate"
    private const val ON_PHONE = "on_phone"
    private const val MODEL = "/api/owner-devices/models/parakeet"

    class Part(val name: String, val sha256: String, val size: Long)

    // The same pins as the box's `phone_models.PARAKEET`: a box that served anything else is refused.
    val PARTS = listOf(
        Part("encoder.int8.onnx", "928beda4b0aeebed5f577a60d7047a798228073fc3d32782ed3e7526f5760353", 652_282_309),
        Part("decoder.int8.onnx", "4d097bae3bac5c96018d5293ba39f1b657296102b142affda40378f38b020f41", 7_257_753),
        Part("joiner.int8.onnx", "77a29f3e5ac7d37074e0af465391b80f314015d5b97f0f90c6c7767f1d56f428", 1_739_080),
        Part("tokens.txt", "ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d", 9_384),
    )
    val SIZE = PARTS.sumOf { it.size }

    fun dir(context: Context) = File(context.filesDir, "parakeet")

    /** Every part is here at its full size (each was hashed as it was kept). */
    fun ready(context: Context) = PARTS.all { File(dir(context), it.name).length() == it.size }

    /** The owner picked the phone, and the model is here (and loads): otherwise the box hears. */
    fun chosen(context: Context) = !broken &&
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(ON_PHONE, false) && ready(context)

    // Set when the model wouldn't load or decode: the box hears until the app starts again, rather
    // than every phrase failing the same way.
    @Volatile var broken = false
        private set

    fun choose(context: Context, onPhone: Boolean) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit { putBoolean(ON_PHONE, onPhone) }
        if (!onPhone) release()
    }

    fun picked(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(ON_PHONE, false)

    fun forget(context: Context) {
        choose(context, false)
        dir(context).deleteRecursively()
    }

    // One download a process: a setup screen opened again while one runs (or after a rotation)
    // would otherwise stream a second copy into the same .part file.
    private val downloading = AtomicBoolean(false)

    /** The bytes kept so far while a download runs, else null: what any setup screen shows. */
    @Volatile var kept: Long? = null
        private set

    /** The box fetches the model (once, from its pin), then the phone takes each part from the box.
     * Blocks for as long as both take. */
    fun download(app: App) {
        if (!downloading.compareAndSet(false, true)) throw IOException("already downloading")
        try {
            kept = 0L
            waitForBox(app)
            take(app)
        } finally {
            kept = null
            downloading.set(false)
        }
    }

    private fun take(app: App) {
        val dir = dir(app).apply { mkdirs() }
        var done = 0L
        for (part in PARTS) {
            val file = File(dir, part.name)
            if (file.length() == part.size) {
                done += part.size
                kept = done
                continue
            }
            val partial = File(dir, part.name + ".part")
            try {
                keep(app, part, partial, done)
            } catch (e: Exception) {
                // Most of a gigabyte of the phone's storage, of no use half-written.
                partial.delete()
                throw e
            }
            if (!partial.renameTo(file)) throw IOException("not kept")
            done += part.size
        }
    }

    private fun keep(app: App, part: Part, partial: File, before: Long) {
        val digest = MessageDigest.getInstance("SHA-256")
        app.box.open("$MODEL/${part.name}", "application/octet-stream", READ_MS).use { got ->
            if (got.status != 200) throw IOException("box answered ${got.status}")
            partial.outputStream().use { out ->
                val buffer = ByteArray(256 * 1024)
                var total = 0L
                while (true) {
                    val n = got.body.read(buffer)
                    if (n < 0) break
                    total += n
                    if (total > part.size) throw IOException("longer than pinned")
                    digest.update(buffer, 0, n)
                    out.write(buffer, 0, n)
                    kept = before + total
                }
                if (total != part.size) throw IOException("cut short")
            }
        }
        val sum = digest.digest().joinToString("") { "%02x".format(it) }
        if (sum != part.sha256) throw IOException("${part.name} is not the pinned file")
    }

    private fun waitForBox(app: App) {
        val deadline = System.currentTimeMillis() + BOX_FETCH_MS
        var ask = true
        while (true) {
            // A box restarting (an update) answers with an error or not at all for a minute or two:
            // waited out, as the fetch itself is, rather than ending the download.
            val got = runCatching { app.box.call(if (ask) "POST" else "GET", if (ask) "$MODEL/fetch" else MODEL) }
            val (status, body) = got.getOrNull() ?: (0 to "")
            if (status == 200) {
                val state = JSONObject(body)
                if (state.optBoolean("ready")) return
                val failed = if (state.isNull("failed")) null else state.optString("failed")
                if (failed != null) throw IOException("the box couldn't fetch it: $failed")
                // Neither fetching nor failed: a box restarted mid-fetch forgot it, so it is asked again.
                ask = !state.optBoolean("fetching")
            }
            if (System.currentTimeMillis() > deadline) {
                throw IOException(if (status == 200) "the box is still fetching it" else "box answered $status")
            }
            Thread.sleep(POLL_MS)
        }
    }

    // ---- Hearing ----

    // Loaded at the first phrase and kept until the phone has heard nothing for [IDLE_MIN]: it takes
    // a few seconds and most of a gigabyte to load, too slow to pay each phrase and too big to hold
    // for as long as the keyboard stays bound (which is nearly always).
    @Volatile private var loaded: OfflineRecognizer? = null
    private val loading = Any()

    private fun recognizer(context: Context): OfflineRecognizer = loaded ?: synchronized(loading) {
        loaded ?: run {
            val dir = dir(context)
            fun path(name: String) = File(dir, name).path
            val config = OfflineRecognizerConfig(
                modelConfig = OfflineModelConfig(
                    transducer = OfflineTransducerModelConfig(
                        encoder = path("encoder.int8.onnx"),
                        decoder = path("decoder.int8.onnx"),
                        joiner = path("joiner.int8.onnx"),
                    ),
                    tokens = path("tokens.txt"),
                    numThreads = THREADS,
                    modelType = "nemo_transducer",
                ),
            )
            try {
                OfflineRecognizer(null, config).also { loaded = it }
            } catch (e: Throwable) {
                // A model that won't load won't on the next phrase either: the box hears until the
                // app starts again.
                broken = true
                throw e
            }
        }
    }

    /** Started ahead of the first phrase, so its load overlaps the speaking. */
    fun warm(context: Context) {
        Thread({
            runCatching { recognizer(context) }
            idleLater()
        }, "phone-ear-load").apply { isDaemon = true }.start()
    }

    // Freeing waits for a phrase mid-decode (and a load), seconds the caller's main thread can't
    // spend, so it happens here.
    private val chores = Executors.newSingleThreadScheduledExecutor { Thread(it, "phone-ear").apply { isDaemon = true } }
    private val idleLock = Any()
    private var idle: ScheduledFuture<*>? = null

    private fun idleLater() = synchronized(idleLock) {
        idle?.cancel(false)
        idle = chores.schedule(Runnable { free() }, IDLE_MIN, TimeUnit.MINUTES)
    }

    /** Gives the model's memory back, soon and off the caller's thread. */
    fun release() {
        synchronized(idleLock) { idle?.cancel(false) }
        chores.execute(::free)
    }

    // The model is asked one thing at a time (a phrase's words, or a glimpse of one being said):
    // one decode already spreads over the cores. Freeing takes the same lock: never mid-phrase.
    private val decoding = ReentrantLock()

    private fun free() = decoding.withLock {
        synchronized(loading) {
            loaded?.release()
            loaded = null
        }
    }

    /** The last phrase heard here: how long it was said and how long it took, for the setup screen
     * to show what the phone does (ms of speech to ms of work). */
    @Volatile var last: Pair<Long, Long>? = null
        private set

    /** One phrase's words. */
    fun hear(context: Context, pcm: ByteArray): String = decoding.withLock {
        val began = SystemClock.elapsedRealtime()
        synchronized(idleLock) { idle?.cancel(false) }
        try {
            val words = decode(recognizer(context), pcm)
            last = pcm.size / 2 * 1000L / Ear.RATE to SystemClock.elapsedRealtime() - began
            words
        } finally {
            idleLater()
        }
    }

    /** A phrase's words so far, for [Glimpse]; null rather than wait, when the model is busy or not
     * yet loaded (a glimpse is never worth holding up a phrase's own words, or a load). */
    fun glance(pcm: ByteArray): String? {
        if (broken || loaded == null || !decoding.tryLock()) return null
        try {
            return loaded?.let { decode(it, pcm) }
        } finally {
            decoding.unlock()
        }
    }

    // Callers hold [decoding].
    private fun decode(model: OfflineRecognizer, pcm: ByteArray): String {
        val samples = FloatArray(pcm.size / 2)
        val shorts = ByteBuffer.wrap(pcm).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
        for (i in samples.indices) samples[i] = shorts.get(i) / 32768f
        val stream = model.createStream()
        try {
            stream.acceptWaveform(Ear.level(samples), Ear.RATE)
            model.decode(stream)
            return model.getResult(stream).text.trim()
        } finally {
            stream.release()
        }
    }

    // Glimpses run here, off the line that carries the audio: a decode takes longer than a frame.
    private val glimpser = Executors.newSingleThreadExecutor { Thread(it, "phone-ear-glimpse").apply { isDaemon = true } }

    /** Live words for one phrase heard here, shown on [screen]. */
    fun glimpse(screen: Glimpse.Screen, pace: Glimpse.Pace) =
        Glimpse(screen, ::glance, glimpser, pace, SystemClock::elapsedRealtime)

    /** [Hearing]'s road to the words, with the model where the box would be, and the box itself
     * ([toBox]) once the model won't load or decode, so the owner's words still arrive. */
    class Here(
        private val context: Context,
        private val toBox: Hearing.Box,
        /** Each phrase's live words while it is said, or null for none. */
        private val glimpse: (() -> Glimpse)? = null,
        private val fellBack: (Throwable) -> Unit,
    ) : Hearing.Box {
        override fun open(): Hearing.Line = if (broken) toBox.open() else object : Hearing.Line {
            private val pcm = ByteArrayOutputStream()
            private val live = glimpse?.invoke()
            override fun write(pcm: ByteArray) {
                this.pcm.write(pcm)
                live?.write(pcm)
            }
            override fun finish(): Pair<Int, String> = try {
                live?.seal()
                whole(pcm.toByteArray())
            } finally {
                live?.stop()
            }
            override fun cancel() {
                live?.stop()
            }
        }

        override fun whole(pcm: ByteArray): Pair<Int, String> {
            if (!broken) {
                try {
                    return 200 to JSONObject().put("text", hear(context, pcm)).toString()
                } catch (e: Throwable) {
                    // Throwable, not Exception: a missing native library or no memory for the
                    // model is an Error, and one escaping here would leave the phrase unanswered.
                    // This phrase goes to the box either way; only a failed load keeps it there.
                    if (broken) release()
                    fellBack(e)
                }
            }
            return toBox.whole(pcm)
        }
    }

    private const val READ_MS = 60_000
    private const val POLL_MS = 5_000L
    // The box downloads 660 MB once; past this the phone stops waiting and says so.
    private const val BOX_FETCH_MS = 45 * 60_000L
    private const val THREADS = 4
    private const val IDLE_MIN = 5L
}
