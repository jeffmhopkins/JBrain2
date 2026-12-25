package com.jbrain.app.dictate

import android.text.InputType
import android.view.inputmethod.EditorInfo
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt
import kotlin.math.tanh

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
    private const val LONG_PHRASE_MS = 5_000L
    private const val WARMUP_FRAMES = 15 // 300 ms
    private const val ROOM_CAP = 0.03

    /** How hard the mic listens before a sound counts as speech: the web app's `Gate`, with the
     * same three steps, picked in Device settings and handed over by the page ([GateSetting]).
     * Breath or a rustle sent to the box comes back as invented words, so a higher gate sends
     * less: a louder sound, further over the room's own level, held longer. [LOW] is the gate as
     * it first shipped. */
    enum class Gate(val minLevel: Double, val overRoom: Double, val minVoicedMs: Long) {
        LOW(0.01, 3.0, 120), // ~-40 dBFS
        MEDIUM(0.018, 4.0, 250), // ~-35 dBFS
        HIGH(0.032, 6.0, 400); // ~-30 dBFS

        companion object {
            val DEFAULT = MEDIUM

            /** The page's name for a level ("low", "medium", "high"); null for anything else. */
            fun named(name: String?): Gate? = entries.firstOrNull { it.name.equals(name, ignoreCase = true) }
        }
    }

    /** 16 kHz mono s16, little-endian: the body `POST /api/dictate` takes. */
    class Phrase(val pcm: ByteArray, val startMs: Long, val endMs: Long)

    /** A phrase as it is said, for sending it while it is still being spoken (the watch's way):
     * [began] at its first sound, with the pre-roll in [audio] at once, [audio] for each frame
     * after, and [ended] with whether it held enough speech to keep. */
    interface Live {
        fun began()
        fun audio(pcm: ByteArray)
        fun ended(kept: Boolean)
    }

    /** Cuts a stream of 16 kHz samples (-1..1) into phrases at each pause, with the gate following
     * the room's own level as the web app's does, so a fan is not an endless phrase. */
    class Cutter(startMs: Long = 0, private val gate: Gate = Gate.DEFAULT, private val live: Live? = null) {
        private var floor = gate.minLevel / gate.overRoom
        // The quietest of the first frames: a room louder than the gate's start, as a lifted
        // phone mic's can be, would otherwise open a phrase of noise at once and hold it.
        private var quietest = Double.MAX_VALUE
        private var frames = 0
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
            if (frames++ < WARMUP_FRAMES) {
                quietest = min(quietest, rms)
                // Never asking more than -30 dBFS of a sound, whatever the step, so speech from
                // the first instant is not taken for the room.
                floor = max(floor, min(quietest, ROOM_CAP / gate.overRoom))
            }
            val voiced = rms >= max(gate.minLevel, floor * gate.overRoom)
            clock += FRAME_MS
            val now = clock
            val open = phrase
            if (!voiced && open == null) {
                floor = floor * 0.95 + rms * 0.05
            } else if (open != null && now - phraseStart > LONG_PHRASE_MS) {
                // Aimed at three times the level whatever the step, as the web app's, so a higher
                // gate does not cut a long run of speech any sooner.
                floor = floor * 0.998 + rms * 3 / gate.overRoom * 0.002
            }
            if (open != null) {
                open += f
                live?.audio(pcm16(listOf(f)))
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
                live?.began()
                live?.audio(pcm16(phrase!!))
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
            live?.ended(voiced >= gate.minVoicedMs)
            if (voiced < gate.minVoicedMs) return null
            val end = min(now, lastVoice + FRAME_MS)
            lastEnd = end
            return Phrase(pcm16(frames), start, end)
        }
    }

    /** The phone's raw mic brought up to the level the gate was set for. The web app's gate hears
     * the browser's mic with its automatic gain on; Android's voice-recognition source has none,
     * so speech at arm's length sat under even the Low gate. A fixed gain, so the gate's sense
     * never drifts with what was just said, rounded off near full scale rather than clipped. */
    object Lift {
        private const val GAIN = 6f // about +16 dB
        private val TOP = tanh(GAIN)

        /** [samples], lifted in place. */
        fun apply(samples: FloatArray) {
            for (i in samples.indices) samples[i] = tanh(samples[i] * GAIN) / TOP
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
        // A mark said on its own ("comma") or a new line sits against what came before.
        val lead = if (head.isEmpty() || head.last().isWhitespace() || phrase.firstOrNull()?.let { it in ".,?!;:\n" } == true) "" else " "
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
