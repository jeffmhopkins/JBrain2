package com.jbrain.app.dictate

import android.content.Context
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
import org.json.JSONObject

/** The keyboard's words heard on the phone itself, by the same Parakeet the box runs (sherpa-onnx's
 * int8 export), so nothing said leaves the phone. Offered beside the box, never instead of it: the
 * owner picks it on the keyboard's setup screen, and the model comes from the box (backend
 * `phone_models.py`), which fetched it once from its one pinned source. The phone never reaches past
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

    /** The owner picked the phone, and the model is here: otherwise the box hears. */
    fun chosen(context: Context) =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(ON_PHONE, false) && ready(context)

    fun choose(context: Context, onPhone: Boolean) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit { putBoolean(ON_PHONE, onPhone) }
        if (!onPhone) release()
    }

    fun picked(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(ON_PHONE, false)

    fun forget(context: Context) {
        choose(context, false)
        dir(context).deleteRecursively()
    }

    /** The box fetches the model (once, from its pin), then the phone takes each part from the box.
     * [progress] is the bytes kept so far; blocks for as long as both take. */
    fun download(app: App, progress: (Long) -> Unit) {
        waitForBox(app)
        val dir = dir(app).apply { mkdirs() }
        var kept = 0L
        for (part in PARTS) {
            val file = File(dir, part.name)
            if (file.length() == part.size) {
                kept += part.size
                progress(kept)
                continue
            }
            val partial = File(dir, part.name + ".part")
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
                        progress(kept + total)
                    }
                    if (total != part.size) throw IOException("cut short")
                }
            }
            val sum = digest.digest().joinToString("") { "%02x".format(it) }
            if (sum != part.sha256) {
                partial.delete()
                throw IOException("${part.name} is not the pinned file")
            }
            if (!partial.renameTo(file)) throw IOException("not kept")
            kept += part.size
        }
    }

    private fun waitForBox(app: App) {
        val deadline = System.currentTimeMillis() + BOX_FETCH_MS
        var asked = false
        while (true) {
            val (status, body) = app.box.call(if (asked) "GET" else "POST", if (asked) MODEL else "$MODEL/fetch")
            asked = true
            if (status != 200) throw IOException("box answered $status")
            val state = JSONObject(body)
            if (state.optBoolean("ready")) return
            if (!state.optBoolean("fetching")) {
                throw IOException("the box couldn't fetch it: ${state.optString("failed", "unknown")}")
            }
            if (System.currentTimeMillis() > deadline) throw IOException("the box is still fetching it")
            Thread.sleep(POLL_MS)
        }
    }

    // ---- Hearing ----

    // Loaded once, at the first phrase, and kept while the owner keeps the phone: it takes a few
    // seconds and most of a gigabyte to load, and a phrase shouldn't wait for that each time.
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
            OfflineRecognizer(null, config).also { loaded = it }
        }
    }

    /** Started ahead of the first phrase, so its load overlaps the speaking. */
    fun warm(context: Context) {
        Thread({ runCatching { recognizer(context) } }, "phone-ear-load").apply { isDaemon = true }.start()
    }

    // On this object's own lock, as [hear] is: never freed mid-phrase.
    @Synchronized
    fun release() = synchronized(loading) {
        loaded?.release()
        loaded = null
    }

    /** The last phrase heard here: how long it was said and how long it took, for the setup screen
     * to show what the phone does (ms of speech to ms of work). */
    @Volatile var last: Pair<Long, Long>? = null
        private set

    /** One phrase's words. One at a time: the model already spreads one decode over the cores. */
    @Synchronized
    fun hear(context: Context, pcm: ByteArray): String {
        val began = android.os.SystemClock.elapsedRealtime()
        val samples = FloatArray(pcm.size / 2)
        val shorts = ByteBuffer.wrap(pcm).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
        for (i in samples.indices) samples[i] = shorts.get(i) / 32768f
        val model = recognizer(context)
        val stream = model.createStream()
        try {
            stream.acceptWaveform(samples, Ear.RATE)
            model.decode(stream)
            val words = model.getResult(stream).text.trim()
            last = samples.size * 1000L / Ear.RATE to android.os.SystemClock.elapsedRealtime() - began
            return words
        } finally {
            stream.release()
        }
    }

    /** [Hearing]'s road to the words, with the model where the box would be. */
    class Here(private val context: Context) : Hearing.Box {
        override fun open(): Hearing.Line = object : Hearing.Line {
            private val pcm = ByteArrayOutputStream()
            override fun write(pcm: ByteArray) = this.pcm.write(pcm)
            override fun finish(): Pair<Int, String> = whole(pcm.toByteArray())
            override fun cancel() = Unit
        }

        override fun whole(pcm: ByteArray): Pair<Int, String> = try {
            200 to JSONObject().put("text", hear(context, pcm)).toString()
        } catch (e: Exception) {
            // As the box's own fault reads: the phrase is lost, the next one is tried afresh.
            500 to "{}"
        }
    }

    private const val READ_MS = 60_000
    private const val POLL_MS = 5_000L
    // The box downloads 660 MB once; past this the phone stops waiting and says so.
    private const val BOX_FETCH_MS = 45 * 60_000L
    private const val THREADS = 4
}
