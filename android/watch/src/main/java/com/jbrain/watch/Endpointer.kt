package com.jbrain.watch

import kotlin.math.sqrt

/** Finds where the owner starts and stops speaking, on the watch, so only speech goes to the box.
 *
 * By loudness against the room: a frame well above the quiet it has learned is speech. Silero, which
 * GrowBot's page runs, would want ONNX Runtime on the watch (megabytes of native code) for a first
 * version that only has to tell a voice close to the mic from a quiet room; this is a few dozen lines
 * and can be swapped behind the same [feed] later. Frames are [FRAME] samples, 20 ms at 16 kHz.
 *
 * Two bars, as speech detectors keep: a higher one to begin, so the room's own noises rarely start a
 * turn, and a lower one to stay in speech, so the softer syllables of a sentence said at arm's length
 * do not count as silence. With one high bar the watch heard the owner only when he spoke loudly
 * (2026-12-24: three of five things said dropped as too short). */
class Endpointer(
    private val startFrames: Int = 3,
    private val endFrames: Int = 40,
    private val preRollFrames: Int = 15,
    private val minSpeechFrames: Int = 6,
    private val maxFrames: Int = 55 * 50,
    private val maxSoftFrames: Int = 100,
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

    fun reset() {
        before.clear()
        loud = 0
        speaking = false
        voiced = 0
        silent = 0
        sinceStrong = 0
        length = 0
    }

    fun feed(frame: ShortArray): Out {
        val rms = rms(frame)
        peak = maxOf(peak, rms)
        val strong = rms > startThreshold()
        val voice = strong || (speaking && rms > keepThreshold())
        learn(rms, voice)
        if (speaking && voice) {
            voicedSum += rms
            voicedCount++
        }
        level = ((rms - floor) / (floor * 9 + 1)).toFloat().coerceIn(0f, 1f)
        if (!speaking) {
            loud = if (voice) loud + 1 else 0
            before.addLast(frame)
            if (before.size > preRollFrames + startFrames) before.removeFirst()
            if (loud < startFrames) return Out.Quiet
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
        if (silent >= endFrames || sinceStrong >= maxSoftFrames || length >= maxFrames) {
            val short = voiced < minSpeechFrames
            if (short) shorts++
            reset()
            return Out.Ended(short)
        }
        return Out.Speech(frame)
    }

    /** Speech begins this far above the room, about 10 dB, and never so low that hiss counts. */
    private fun startThreshold() = maxOf(floor * 3.2, MIN_START_RMS)

    /** And goes on while it stays about 5 dB above it. */
    private fun keepThreshold() = maxOf(floor * 1.8, MIN_KEEP_RMS)

    /** The room's level falls fast to a quieter frame and rises only slowly, and not on speech. */
    private fun learn(rms: Double, voice: Boolean) {
        floor = when {
            rms < floor -> floor + (rms - floor) * 0.3
            !voice -> floor + (rms - floor) * 0.02
            else -> floor
        }.coerceAtLeast(MIN_FLOOR)
    }

    companion object {
        const val RATE = 16_000
        const val FRAME = 320
        private const val INITIAL_FLOOR = 200.0
        private const val MIN_FLOOR = 30.0
        private const val MIN_START_RMS = 180.0
        private const val MIN_KEEP_RMS = 110.0

        fun rms(frame: ShortArray): Double {
            if (frame.isEmpty()) return 0.0
            var sum = 0.0
            for (s in frame) sum += s.toDouble() * s
            return sqrt(sum / frame.size)
        }
    }
}
