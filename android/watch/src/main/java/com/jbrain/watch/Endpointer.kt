package com.jbrain.watch

import kotlin.math.sqrt

/** Finds where the owner starts and stops speaking, on the watch, so only speech goes to the box.
 *
 * By loudness against the room, as the door into hearing on GrowBot's page is (its `vadTick`; Silero
 * there only judges a clip once it is cut, and would want ONNX Runtime on the watch). Its rules are
 * kept: the room's level falls at once and rises only slowly, speech or not; a pause ends what was
 * said after [HOLD_FRAMES], and a longer one once a pause has cut the owner off mid-thought. Frames
 * are [FRAME] samples, 20 ms at 16 kHz.
 *
 * Two bars, as speech detectors keep: a higher one to begin, so the room's own noises rarely start a
 * turn, and a lower one to stay in speech, so the softer syllables of a sentence said at arm's length
 * do not count as silence. With one high bar the watch heard the owner only when he spoke loudly
 * (2026-12-24: three of five things said dropped as too short).
 *
 * The watch's mic is not a quiet one: it read 150 to 160 with nobody speaking and the owner's voice
 * 410 to 540 (2026-12-24, version 181), under three times the room. So the bars are the owner's to
 * set ([WatchSettings.Mic]: twice the room to begin unless he says otherwise, not three times it),
 * and the level is taken past a high-pass, since a mic's own hum and offset sit under a voice. */
class Endpointer(
    private val startFrames: Int = 3,
    private val endFrames: Int = HOLD_FRAMES,
    private val maxEndFrames: Int = HOLD_MAX_FRAMES,
    private val preRollFrames: Int = 30,
    private val minSpeechFrames: Int = 6,
    private val maxFrames: Int = 55 * 50,
    private val maxSoftFrames: Int = 100,
    private val mic: WatchSettings.Levels = WatchSettings.Mic.MEDIUM.levels,
) {
    sealed interface Out {
        data object Quiet : Out

        /** Speech has begun: what came just before it, so its first sound is kept. */
        class Began(val held: List<ShortArray>) : Out

        class Speech(val frame: ShortArray) : Out

        /** It ended. [short] for a cough or a knock, which is better never sent. */
        data class Ended(val short: Boolean) : Out
    }

    private var floor = INITIAL_FLOOR
    private val before = ArrayDeque<ShortArray>()
    private var loud = 0
    private var speaking = false
    private var voiced = 0
    private var silent = 0
    private var sinceStrong = 0
    private var length = 0
    private var hold = endFrames
    private var sinceEnd = Int.MAX_VALUE
    private var lastIn = 0.0
    private var lastOut = 0.0

    /** The pause that ends what is said now, in frames: it grows when a pause cut the owner off. */
    val holdFrames: Int get() = hold

    /** The last frame was a voice, whether or not anything has begun: for a talk the owner ends
     * by hand, where this only colors the screen. */
    var voiceNow = false
        private set

    /** For the talk's report: how often speech began, how often it was dropped as [Out.Ended.short],
     * the loudest frame, and the mean level of the frames counted as speech. */
    var began = 0
        private set
    var shorts = 0
        private set
    var peak = 0.0
        private set
    private var voicedSum = 0.0
    private var voicedCount = 0
    val voicedMean: Double get() = if (voicedCount == 0) 0.0 else voicedSum / voicedCount
    val roomLevel: Double get() = floor
    val beginBar: Double get() = startThreshold()

    /** How loud the last frame was against the room, 0 to 1, for the meter. */
    var level = 0f
        private set

    /** After jerv has spoken: nothing held, and what is said next is no quick restart. A pause that
     * was answered was the right one, so the hold eases as it does after any clean turn. */
    fun reset() {
        if (sinceEnd < Int.MAX_VALUE) hold = maxOf(endFrames, hold - HOLD_EASE_FRAMES)
        sinceEnd = Int.MAX_VALUE
        clear()
    }

    /** What is being heard is not the owner's turn after all: dropped, the pause it taught kept. */
    fun forget() {
        sinceEnd = Int.MAX_VALUE
        clear()
    }

    private fun clear() {
        before.clear()
        loud = 0
        speaking = false
        voiced = 0
        silent = 0
        sinceStrong = 0
        length = 0
    }

    fun feed(frame: ShortArray): Out {
        val rms = level(frame)
        peak = maxOf(peak, rms)
        val strong = rms > startThreshold()
        val voice = strong || (speaking && rms > keepThreshold())
        voiceNow = strong || rms > keepThreshold()
        learn(rms)
        if (speaking && voice) {
            voicedSum += rms
            voicedCount++
        }
        level = ((rms - floor) / (floor * 9 + 1)).toFloat().coerceIn(0f, 1f)
        if (!speaking) {
            loud = if (voice) loud + 1 else 0
            before.addLast(frame)
            if (before.size > preRollFrames + startFrames) before.removeFirst()
            if (sinceEnd < Int.MAX_VALUE) sinceEnd++
            if (loud < startFrames) return Out.Quiet
            // GrowBot's adaptive hold: speech again soon after a pause ended it means that pause
            // was mid-thought, so the next one is waited through for longer; a clean turn eases it.
            if (sinceEnd < RESTART_FRAMES) {
                hold = minOf(maxEndFrames, hold + HOLD_GROW_FRAMES)
            } else if (sinceEnd < Int.MAX_VALUE) {
                hold = maxOf(endFrames, hold - HOLD_EASE_FRAMES)
            }
            speaking = true
            began++
            voiced = loud
            silent = 0
            length = before.size
            return Out.Began(before.toList()).also { before.clear() }
        }
        length++
        sinceStrong = if (strong) 0 else sinceStrong + 1
        if (voice) {
            voiced++
            silent = 0
        } else {
            silent++
        }
        // The box takes a minute at most; a voice that long is a mic left in a noisy room.
        // Speech has a syllable above the bar to begin every so often; a level that only holds the
        // lower bar this long is the room stepping up (a fan turned on), which the floor, never
        // learning on speech, would otherwise follow only once the minute is up.
        if (silent >= hold || sinceStrong >= maxOf(maxSoftFrames, hold + startFrames) || length >= maxFrames) {
            val short = voiced < minSpeechFrames
            if (short) shorts++
            clear()
            // A cough is no pause in a thought: only what was sent can have been cut off.
            sinceEnd = if (short) Int.MAX_VALUE else 0
            return Out.Ended(short)
        }
        return Out.Speech(frame)
    }

    /** Speech begins this far above the room, and never so low that hiss counts. */
    private fun startThreshold() = maxOf(floor * over(mic.begin, LEAST_BEGIN), mic.minBegin)

    /** And goes on while it stays this far above it. */
    private fun keepThreshold() = maxOf(floor * over(mic.keep, LEAST_KEEP), mic.minKeep)

    /** A bar's multiple over the room. The Mic setting's is for the watch's own quiet room; a room
     * louder than that (a fan, the AC) does not make the owner louder by as much, so each doubling
     * of the room past it asks ~3 dB more of him rather than 6, down to [least] (a bar set lower
     * than that, High's keep or a tuned one, is never raised). With the full
     * multiple over a fan, his voice at arm's length sat right at the bar and the talk went in and
     * out (owner, 2027-01-01: *"it doesn't know if it should be listening or not"*; cupping the
     * watch, which shuts the fan out, fixed it). A steady room barely moves from frame to frame, so
     * a bar this close over it is still never reached by the room alone. */
    private fun over(multiple: Double, least: Double): Double =
        if (floor <= QUIET_ROOM) multiple else maxOf(minOf(multiple, least), multiple * sqrt(QUIET_ROOM / floor))

    /** The room's level falls fast to a quieter frame. It follows the room's own small drift up
     * quickly, and anything louder only slowly: a voice under the bar to begin used to be learned as
     * the room within a second, which raised the bar over the owner as he spoke. A fan that comes on
     * is still learned, over some seconds, speech or not. */
    private fun learn(rms: Double) {
        floor = when {
            rms < floor -> floor + (rms - floor) * 0.3
            rms < floor * DRIFT -> floor + (rms - floor) * 0.02
            // By a share of itself, not of the gap: a loud voice must not lift it faster than a soft one.
            else -> floor * SLOW_RISE
        }.coerceAtLeast(MIN_FLOOR)
    }

    /** The frame's loudness with what is under a voice taken off: a one-pole high-pass near 100 Hz,
     * carried from frame to frame. Only the measure is filtered; what is sent is as the mic gave it. */
    private fun level(frame: ShortArray): Double {
        if (frame.isEmpty()) return 0.0
        var sum = 0.0
        for (s in frame) {
            val x = s.toDouble()
            lastOut = HIGH_PASS * (lastOut + x - lastIn)
            lastIn = x
            sum += lastOut * lastOut
        }
        return sqrt(sum / frame.size)
    }

    companion object {
        const val RATE = 16_000
        const val FRAME = 320
        private const val INITIAL_FLOOR = 200.0
        private const val MIN_FLOOR = 30.0
        private const val DRIFT = 1.25
        private const val SLOW_RISE = 1.003
        private const val HIGH_PASS = 0.96
        // The watch's own mic with nobody speaking in a quiet room: 150 to 160 (2026-12-24). The
        // Mic settings' multiples were set over it.
        private const val QUIET_ROOM = 160.0
        // The least a bar sits over a loud room: the keep over [DRIFT], so the room's own small
        // drift never holds a talk open, and the begin a step over the keep.
        private const val LEAST_KEEP = 1.3
        private const val LEAST_BEGIN = 1.45

        /** GrowBot's adaptive hold, in frames: speech again within 2.5 s of a pause that ended it adds
         * 0.7 s to the next pause, up to 2.8 s; a clean turn takes 0.35 s back off. It starts from
         * the watch's own 0.8 s and not GrowBot's 1.5 s, since the owner likes how soon it answers
         * (2026-12-24) and what he adds after a pause is taken in by the talk ([Ear.more]). */
        const val HOLD_FRAMES = 40
        const val HOLD_MAX_FRAMES = 140
        private const val HOLD_GROW_FRAMES = 35
        private const val HOLD_EASE_FRAMES = 17
        private const val RESTART_FRAMES = 125

        fun rms(frame: ShortArray): Double {
            if (frame.isEmpty()) return 0.0
            var sum = 0.0
            for (s in frame) sum += s.toDouble() * s
            return sqrt(sum / frame.size)
        }
    }
}
