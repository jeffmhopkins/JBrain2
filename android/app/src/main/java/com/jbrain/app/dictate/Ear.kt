package com.jbrain.app.dictate

import android.text.InputType
import android.view.inputmethod.EditorInfo
import kotlin.math.exp
import kotlin.math.log10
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
    private const val LONG_PHRASE_MS = 5_000L
    private const val WARMUP_FRAMES = 15 // 300 ms
    private const val ROOM_CAP = 0.03
    // How fast the room's level follows the room (~0.4 s), and a sound just under the gate (~4 s).
    private const val ROOM_RATE = 0.05
    private const val RISE_NEAR = 0.005
    private const val NEAR_VOICE_MS = 2_000L
    // Once open, a phrase hears down to this share of the level that opened it.
    private const val HOLD = 0.5
    // The voice's level: the 90th percentile of the loud frames, moved ~0.4 dB a frame at most, as
    // the web app's, so a door slam or someone across the room barely shifts it.
    private const val VOICE_Q = 0.9
    private const val VOICE_STEP = 0.05

    /** A room heard this recently is where the next listening starts from ([RoomMemory]). */
    const val ROOM_KEEP_MS = 5 * 60_000L

    /** How hard the mic listens before a sound counts as speech: the web app's `Gate`, with the
     * same three steps, picked in Device settings and handed over by the page ([GateSetting]).
     * Breath or a rustle sent to the box comes back as invented words, so a higher gate sends
     * less: a louder sound, further over the room's own level, held longer. [LOW] is the gate as
     * it first shipped. */
    enum class Gate(val minLevel: Double, val overRoom: Double, val leastOverRoom: Double, val minVoicedMs: Long) {
        LOW(0.01, 3.0, 2.0, 120), // ~-40 dBFS
        MEDIUM(0.018, 4.0, 2.5, 250), // ~-35 dBFS
        HIGH(0.032, 6.0, 3.5, 400); // ~-30 dBFS

        companion object {
            val DEFAULT = MEDIUM

            /** The page's name for a level ("low", "medium", "high"); null for anything else. */
            fun named(name: String?): Gate? = entries.firstOrNull { it.name.equals(name, ignoreCase = true) }
        }
    }

    /** What a cutter learned of where it listens, as the gate hears it (lifted): the room's level
     * and the voice's (0 until one is heard). */
    data class Room(val floor: Double, val voice: Double)

    /** What the last listening learned, for the next one, as the web app's `rememberRoom`. One per
     * mic: the keyboard's and the voice service's hear at different levels. From a quiet room's
     * guess, the first second of every dictation in a loud room opened a phrase of the room itself. */
    class RoomMemory {
        private var last: Pair<Room, Long>? = null

        @Synchronized
        fun remember(room: Room, atMs: Long = System.currentTimeMillis()) {
            last = room to atMs
        }

        /** The room last remembered, if within [ROOM_KEEP_MS]. */
        @Synchronized
        fun recall(atMs: Long = System.currentTimeMillis()): Room? {
            val (room, at) = last ?: return null
            return if (atMs < at || atMs - at > ROOM_KEEP_MS) null else room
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
     * the room's own level as the web app's does, so a fan is not an endless phrase. The bar to
     * begin a phrase follows the voice too, as the web app's: halfway (in dB) between the room and
     * the voice, no higher than [Gate.overRoom] and no lower than [Gate.leastOverRoom], so a voice
     * only a little over a loud room is still heard. What holds a phrase open is unchanged.
     *
     * [lift] is how much quieter than the browser's this mic is. The web app's gate hears the
     * browser's mic with its automatic gain on; Android's raw voice-recognition source has none,
     * so speech at arm's length sat under even the Low gate. The gate hears the audio [lift] times
     * louder; the audio itself goes to the box as it came, unshaped. */
    class Cutter(
        startMs: Long = 0,
        private val gate: Gate = Gate.DEFAULT,
        private val live: Live? = null,
        private val lift: Double = 1.0,
        room: Room? = null,
    ) {
        private var floor = room?.floor ?: (gate.minLevel / gate.overRoom)
        private var voice = room?.voice ?: 0.0
        // The floor as last heard with nobody speaking for a while, which is what is kept: in and
        // just after a phrase it climbs on the voice on purpose, as the web app's.
        private var quietFloor = floor
        // The quietest of the first frames, for a lifted mic only: a room louder than the gate's
        // start would otherwise open a phrase of noise at once and hold it.
        private var quietest = Double.MAX_VALUE
        private var frames = 0
        private var pending = FloatArray(0)
        private val preroll = ArrayDeque<FloatArray>()
        private var phrase: MutableList<FloatArray>? = null
        private var phraseStart = 0L
        private var voicedMs = 0L
        // Nothing heard yet: the start of listening is not "soon after speech".
        private var lastVoice = startMs - NEAR_VOICE_MS
        private var lastEnd = startMs
        private var clock = startMs

        /** The newest frame's level, 0..1, for the meter. */
        var level = 0f
            private set

        val room: Room get() = Room(quietFloor, voice)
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
            val rms = sqrt(sum / f.size) * lift
            level = min(1.0, rms * 8).toFloat()
            if (lift > 1.0 && frames++ < WARMUP_FRAMES) {
                quietest = min(quietest, rms)
                // Never asking more than -30 dBFS of a sound, whatever the step, so speech from
                // the first instant is not taken for the room.
                floor = max(floor, min(quietest, ROOM_CAP / gate.overRoom))
            }
            val opens = max(gate.minLevel, floor * gate.overRoom)
            val begins = beginsAt()
            val voiced = rms >= opens
            clock += FRAME_MS
            val now = clock
            val open = phrase
            hearVoice(rms)
            if (rms < begins && open == null) {
                // A frame just under the gate (over half of it) soon after speech is most likely a
                // soft syllable, so it lifts the room only slowly: at the room's own pace, a soft
                // speaker's gate climbed past their voice until only a peak or two got through
                // (dropped as a click). Long after speech it is the room, a fan just switched on.
                val soft = rms >= opens * HOLD && rms > floor && now - lastVoice < NEAR_VOICE_MS
                val rate = if (soft) RISE_NEAR else ROOM_RATE
                floor = floor * (1 - rate) + rms * rate
            } else if (open != null && !voiced) {
                // Inside a phrase too, slowly. A sound HOLD still hears (a noise that came up under
                // the gate mid-phrase would otherwise hold it open until the creep) aims the gate at
                // three times its level, so no step cuts speech sooner than another. A pause under
                // the room's level brings it down, which keeps the creep's climb on loud words in
                // check; one over it says nothing new about the room.
                if (rms >= opens * HOLD) floor += (rms * 3 / gate.overRoom - floor) * RISE_NEAR
                else if (rms < floor) floor += (rms - floor) * RISE_NEAR
            } else if (open != null && now - phraseStart > LONG_PHRASE_MS) {
                // Aimed so the HOLD level sits at three times the level whatever the step, as the
                // web app's, so a higher gate does not cut a long run of speech any sooner.
                floor = floor * 0.998 + rms * 3 / (gate.overRoom * HOLD) * 0.002
            }
            if (open != null) {
                open += f
                live?.audio(pcm16(listOf(f)))
                // Once open, a phrase keeps hearing at half the level that opened it: a soft word
                // between louder ones is still speech, not the pause that ends the phrase, and it
                // counts toward minVoicedMs, which is what had soft phrases dropped as clicks. A
                // soft stretch held for more than ~2 s does lift the floor above, and is split.
                if (rms >= opens * HOLD) {
                    voicedMs += FRAME_MS
                    lastVoice = now
                }
                return if (now - lastVoice >= PHRASE_END_MS || now - phraseStart >= MAX_PHRASE_MS) close(now) else null
            }
            if (now - lastVoiceMs >= NEAR_VOICE_MS) quietFloor = floor
            preroll.addLast(f)
            while (preroll.size * FRAME_MS > PREROLL_MS) preroll.removeFirst()
            if (rms >= begins) {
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

        // Halfway, in dB, between the room and the voice; before a voice is heard, the gate as it was.
        private fun beginsAt(): Double {
            val over = if (voice > 0 && floor > 0) {
                min(gate.overRoom, max(gate.leastOverRoom, sqrt(voice / floor)))
            } else {
                gate.overRoom
            }
            return max(gate.minLevel, floor * over)
        }

        // Only a sound that could begin a phrase at the lowest bar says anything about the voice.
        private fun hearVoice(rms: Double) {
            if (rms < max(gate.minLevel, floor * gate.leastOverRoom)) return
            voice = if (voice <= 0) rms else voice * exp(if (rms > voice) VOICE_STEP * VOICE_Q else -VOICE_STEP * (1 - VOICE_Q))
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

    /** The box's `level` (deploy/tts-stt/stt_parakeet.py), with the same numbers, for the phrases
     * the phone hears itself: Parakeet heard this mic's quiet speech worse than the same words
     * louder, and a soft word after a loud one worse still. A compressor (3:1 above 18 dB under
     * the phrase's loud speech but never within 10 dB of its room, ~15 ms attack, ~200 ms
     * release) and then make-up gain, peaks under -1 dBFS, that puts
     * loud speech at -20 dBFS, by at most 48 dB. */
    fun level(wave: FloatArray): FloatArray {
        val win = RATE / 100
        val n = wave.size / win
        if (n < 3) return wave
        val db = DoubleArray(n) { w ->
            var sum = 0.0
            for (i in w * win until (w + 1) * win) sum += wave[i].toDouble() * wave[i]
            10 * log10(sum / win + 1e-12)
        }
        // Digital silence (a capture starting, a mic another app holds) is not the room, as the box's.
        val live = db.filter { it > LEVEL_SILENCE_DB }.toDoubleArray()
        if (live.size < 3) return wave
        val room = percentile(live, 0.10)
        // Loud speech is read from what stands over the room, as the box's: a phrase that is mostly
        // pause would otherwise raise its hiss to speech level. Nothing over the room: as it came.
        val speech = db.filter { it > room + LEVEL_SPEECH_DB }.toDoubleArray()
        if (speech.size < 3) return wave
        val top = percentile(speech, 0.95)
        // Never down into the room, as the box's: that hid the words in a noise they barely clear.
        val threshold = max(top - LEVEL_BELOW_DB, room + LEVEL_OVER_ROOM_DB)
        val g = DoubleArray(n)
        var now = 0.0
        for (w in 0 until n) {
            val wanted = -max(db[w] - threshold, 0.0) * (1 - 1 / LEVEL_RATIO)
            now += (wanted - now) * (if (wanted < now) LEVEL_ATTACK else LEVEL_RELEASE)
            g[w] = now
        }
        val squeezed = max(top - threshold, 0.0) * (1 - 1 / LEVEL_RATIO)
        val makeup = min(LEVEL_TARGET_DB - top + squeezed, LEVEL_MAX_GAIN_DB)
        val gain = DoubleArray(n) { Math.pow(10.0, (g[it] + makeup) / 20) }
        val out = FloatArray(wave.size) { i ->
            // Between window centers, as numpy's interp: flat past the first and last.
            val at = (i - win / 2.0) / win
            val lo = at.toInt().coerceIn(0, n - 1)
            val hi = min(lo + 1, n - 1)
            val t = (at - lo).coerceIn(0.0, 1.0)
            (wave[i] * (gain[lo] + (gain[hi] - gain[lo]) * t)).toFloat()
        }
        // Peaks pushed past full scale bring the whole phrase down rather than clip flat.
        val peak = out.maxOf { kotlin.math.abs(it) }
        if (peak > LEVEL_PEAK) for (i in out.indices) out[i] = (out[i] * (LEVEL_PEAK / peak)).toFloat()
        return out
    }

    /** numpy's percentile: linear between the two nearest ranks. */
    private fun percentile(values: DoubleArray, q: Double): Double {
        val sorted = values.sorted()
        val rank = (sorted.size - 1) * q
        val r = rank.toInt()
        return sorted[r] + (sorted[min(r + 1, sorted.size - 1)] - sorted[r]) * (rank - r)
    }

    private const val LEVEL_BELOW_DB = 18.0
    private const val LEVEL_OVER_ROOM_DB = 10.0
    private const val LEVEL_SPEECH_DB = 6.0
    private const val LEVEL_SILENCE_DB = -90.0
    private const val LEVEL_RATIO = 3.0
    private const val LEVEL_ATTACK = 0.5
    private const val LEVEL_RELEASE = 0.05
    private const val LEVEL_TARGET_DB = -20.0
    private const val LEVEL_MAX_GAIN_DB = 48.0
    private const val LEVEL_PEAK = 0.891 // -1 dBFS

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
