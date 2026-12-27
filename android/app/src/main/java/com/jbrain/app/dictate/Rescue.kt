package com.jbrain.app.dictate

import java.io.ByteArrayOutputStream
import kotlin.math.sqrt

/** The whole of one keyboard listening, kept beside the phrase gate: when the gate keeps no
 * phrase from a listening that had speech in it, what was said would vanish without a sign
 * (owner, 2026-12-27), so [pcm] is sent to the box as one instead. */
class Rescue(private val maxBytes: Int = MAX_BYTES) {
    private val all = ByteArrayOutputStream()
    private val lead = ArrayDeque<ByteArray>()
    private var loudFrames = 0

    /** Phrases the gate kept this listening, told by [counting]. */
    var kept = 0
        private set

    /** Phrases the gate opened, kept or dropped as a click. */
    var begun = 0
        private set

    val loudMs: Int get() = loudFrames * FRAME_MS

    /** One raw frame from the mic (s16 bytes and its samples), before the gate's lift. Kept from
     * just before its first loud frame, so a slow start doesn't spend the box's 30 s on silence. */
    fun frame(bytes: ByteArray, samples: FloatArray) {
        var sum = 0.0
        for (s in samples) sum += s.toDouble() * s
        val loud = sqrt(sum / samples.size) > LOUD_RMS
        if (loud) loudFrames++
        if (loudFrames == 0) {
            lead.addLast(bytes.copyOf())
            if (lead.size * FRAME_MS > Ear.PREROLL_MS) lead.removeFirst()
            return
        }
        while (lead.isNotEmpty()) keep(lead.removeFirst())
        keep(bytes)
    }

    private fun keep(bytes: ByteArray) {
        if (all.size() + bytes.size <= maxBytes) all.write(bytes)
    }

    /** Passes the gate's phrases on to [to], counting them. */
    fun counting(to: Ear.Live) = object : Ear.Live {
        override fun began() {
            begun++
            to.began()
        }

        override fun audio(pcm: ByteArray) = to.audio(pcm)

        override fun ended(kept: Boolean) {
            if (kept) this@Rescue.kept++
            to.ended(kept)
        }
    }

    /** No phrase kept, yet enough of the listening was louder than a room. */
    val needed: Boolean get() = kept == 0 && loudMs >= MIN_LOUD_MS

    fun pcm(): ByteArray = all.toByteArray()

    companion object {
        private const val FRAME_MS = 20
        // A frame of speech on the raw mic, over a quiet room's level (about -45 dBFS).
        private const val LOUD_RMS = 0.0056
        // This much of it with no phrase kept is speech the gate missed.
        const val MIN_LOUD_MS = 600
        // The box hears at most one phrase's length (`MAX_PHRASE_MS`) in a call, in 16 kHz s16.
        const val MAX_BYTES = (Ear.MAX_PHRASE_MS * 32).toInt()
    }
}
