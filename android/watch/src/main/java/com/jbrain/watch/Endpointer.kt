package com.jbrain.watch

import kotlin.math.sqrt

/** Finds where the owner starts and stops speaking, on the watch, so only speech goes to the box.
 *
 * By loudness against the room: a frame well above the quiet it has learned is speech. Silero, which
 * GrowBot's page runs, would want ONNX Runtime on the watch (megabytes of native code) for a first
 * version that only has to tell a voice close to the mic from a quiet room; this is a few dozen lines
 * and can be swapped behind the same [feed] later. Frames are [FRAME] samples, 20 ms at 16 kHz. */
class Endpointer(
    private val startFrames: Int = 3,
    private val endFrames: Int = 40,
    private val preRollFrames: Int = 15,
    private val minSpeechFrames: Int = 10,
    private val maxFrames: Int = 55 * 50,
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
    private var length = 0

    /** How loud the last frame was against the room, 0 to 1, for the meter. */
    var level = 0f
        private set

    fun reset() {
        before.clear()
        loud = 0
        speaking = false
        voiced = 0
        silent = 0
        length = 0
    }

    fun feed(frame: ShortArray): Out {
        val rms = rms(frame)
        val voice = rms > threshold()
        learn(rms, voice)
        level = ((rms - floor) / (floor * 9 + 1)).toFloat().coerceIn(0f, 1f)
        if (!speaking) {
            loud = if (voice) loud + 1 else 0
            before.addLast(frame)
            if (before.size > preRollFrames + startFrames) before.removeFirst()
            if (loud < startFrames) return Out.Quiet
            speaking = true
            voiced = loud
            silent = 0
            length = before.size
            return Out.Began(before.toList()).also { before.clear() }
        }
        length++
        if (voice) {
            voiced++
            silent = 0
        } else {
            silent++
        }
        // The box takes a minute at most; a voice that long is a mic left in a noisy room.
        if (silent >= endFrames || length >= maxFrames) {
            val short = voiced < minSpeechFrames
            reset()
            return Out.Ended(short)
        }
        return Out.Speech(frame)
    }

    /** Speech is this far above the room: about 10 dB, and never so low that hiss counts. */
    private fun threshold() = maxOf(floor * 3.2, MIN_SPEECH_RMS)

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
        private const val MIN_SPEECH_RMS = 400.0

        fun rms(frame: ShortArray): Double {
            if (frame.isEmpty()) return 0.0
            var sum = 0.0
            for (s in frame) sum += s.toDouble() * s
            return sqrt(sum / frame.size)
        }
    }
}
