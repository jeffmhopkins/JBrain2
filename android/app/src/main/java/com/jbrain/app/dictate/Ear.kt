package com.jbrain.app.dictate

import android.text.InputType
import android.view.inputmethod.EditorInfo
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/** The voice keyboard's pure half: where phrases end, where their words land, and which fields it
 * keeps out of. A port of the web app's `dictation.ts`, with the same numbers, so dictating in the
 * composer and in any other app behaves the same. JVM-unit-tested.
 *
 * THE PHONE CUTS THE PHRASES, NOT THE BOX: each pause ends one, and each goes to the box's own
 * speech-to-text (`POST /api/dictate`) as one short clip, so the owner's voice never goes to
 * Google the way Gboard's would. */
object Ear {
    const val RATE = 16_000

    /** Matches `MAX_PHRASE_MS` in the box's `dictate.py`. */
    const val MAX_PHRASE_MS = 30_000L
    const val PHRASE_END_MS = 700L
    const val PREROLL_MS = 300L

    /** A mic left on in a pocket is what this guards against. */
    const val IDLE_OFF_MS = 120_000L

    internal const val FRAME = RATE * 20 / 1000
    private const val FRAME_MS = 20L
    private const val MIN_VOICED_MS = 120L
    private const val MIN_GATE = 0.01
    private const val LONG_PHRASE_MS = 5_000L

    /** 16 kHz mono s16, little-endian: the body `POST /api/dictate` takes. */
    class Phrase(val pcm: ByteArray, val startMs: Long, val endMs: Long)

    /** Cuts a stream of 16 kHz samples (-1..1) into phrases at each pause, with the gate following
     * the room's own level as the web app's does, so a fan is not an endless phrase. */
    class Cutter(startMs: Long = 0) {
        private var floor = MIN_GATE / 3
        private var pending = FloatArray(0)
        private val preroll = ArrayDeque<FloatArray>()
        private var phrase: MutableList<FloatArray>? = null
        private var phraseStart = 0L
        private var voicedMs = 0L
        private var lastVoice = 0L
        private var lastEnd = startMs
        private var clock = startMs

        /** The newest frame's level, 0..1, for the meter. */
        var level = 0f
            private set

        val lastVoiceMs: Long get() = max(lastVoice, lastEnd)
        val nowMs: Long get() = clock

        fun push(samples: FloatArray): List<Phrase> {
            val buf = pending + samples
            val out = mutableListOf<Phrase>()
            var at = 0
            while (at + FRAME <= buf.size) {
                frame(buf.copyOfRange(at, at + FRAME))?.let(out::add)
                at += FRAME
            }
            pending = buf.copyOfRange(at, buf.size)
            return out
        }

        /** Ends a phrase in progress now (listening stopped), if it held speech. */
        fun flush(): Phrase? = if (phrase != null) close(clock) else null

        private fun frame(f: FloatArray): Phrase? {
            var sum = 0.0
            for (s in f) sum += s * s
            val rms = sqrt(sum / f.size)
            level = min(1.0, rms * 8).toFloat()
            val gate = max(MIN_GATE, floor * 3)
            val voiced = rms >= gate
            clock += FRAME_MS
            val now = clock
            val open = phrase
            if (!voiced && open == null) {
                floor = floor * 0.95 + rms * 0.05
            } else if (open != null && now - phraseStart > LONG_PHRASE_MS) {
                floor = floor * 0.998 + rms * 0.002
            }
            if (open != null) {
                open += f
                if (voiced) {
                    voicedMs += FRAME_MS
                    lastVoice = now
                }
                return if (now - lastVoice >= PHRASE_END_MS || now - phraseStart >= MAX_PHRASE_MS) close(now) else null
            }
            preroll.addLast(f)
            while (preroll.size * FRAME_MS > PREROLL_MS) preroll.removeFirst()
            if (voiced) {
                phrase = preroll.toMutableList()
                preroll.clear()
                phraseStart = now - phrase!!.size * FRAME_MS
                voicedMs = FRAME_MS
                lastVoice = now
            }
            return null
        }

        private fun close(now: Long): Phrase? {
            val frames = phrase.orEmpty()
            val start = phraseStart
            val voiced = voicedMs
            phrase = null
            voicedMs = 0
            if (voiced < MIN_VOICED_MS) return null
            val end = min(now, lastVoice + FRAME_MS)
            lastEnd = end
            return Phrase(pcm16(frames), start, end)
        }
    }

    internal fun pcm16(frames: List<FloatArray>): ByteArray {
        val out = ByteArray(frames.sumOf { it.size } * 2)
        var i = 0
        for (f in frames) for (s in f) {
            val v = (s.coerceIn(-1f, 1f) * 0x7fff).toInt()
            out[i++] = v.toByte()
            out[i++] = (v shr 8).toByte()
        }
        return out
    }

    /** What to do to the field so a phrase lands at the cursor, as the composer's `placePhrase`
     * does: a selection is replaced, a cursor strictly inside a word replaces that word (so a
     * misheard word is fixed by tapping into it and saying it again), and otherwise the words go
     * in with a space either side. */
    class Place(val deleteBefore: Int, val deleteAfter: Int, val text: String)

    fun place(before: String, after: String, selected: Boolean, phrase: String): Place {
        var cutBefore = 0
        var cutAfter = 0
        if (!selected && isWord(before.lastOrNull()) && isWord(after.firstOrNull())) {
            cutBefore = before.takeLastWhile(::isWord).length
            cutAfter = after.takeWhile(::isWord).length
        }
        val head = before.dropLast(cutBefore)
        val tail = after.drop(cutAfter)
        val lead = if (head.isEmpty() || head.last().isWhitespace()) "" else " "
        val trail = if (tail.isEmpty() || tail.first().isWhitespace()) "" else " "
        // An engine ends every phrase with a full stop; mid-sentence it would split the sentence.
        val words = if (tail.trimStart().firstOrNull()?.isLetterOrDigit() == true) phrase.removeSuffix(".") else phrase
        return Place(cutBefore, cutAfter, lead + words + trail)
    }

    private fun isWord(c: Char?) = c != null && (c.isLetterOrDigit() || c == '\'' || c == '’')

    /** A field that asks for an incognito keyboard (Chrome's incognito tabs, private messengers):
     * the mic waits for a tap there, and nothing in it is sent for a rewrite. */
    fun isPrivate(imeOptions: Int): Boolean = imeOptions and EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING != 0

    /** Fields whose words the owner would not say aloud, or that a phrase can't fill: passwords
     * of every kind, and numbers, dates and phone numbers, which a spoken phrase would only garble. The keyboard goes back to the typing
     * one there rather than listen. */
    fun keepsOut(inputType: Int): Boolean {
        val cls = inputType and InputType.TYPE_MASK_CLASS
        val variation = inputType and InputType.TYPE_MASK_VARIATION
        return when (cls) {
            InputType.TYPE_CLASS_TEXT -> variation == InputType.TYPE_TEXT_VARIATION_PASSWORD ||
                variation == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD ||
                variation == InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD
            InputType.TYPE_CLASS_NUMBER, InputType.TYPE_CLASS_PHONE, InputType.TYPE_CLASS_DATETIME -> true
            else -> false
        }
    }
}
