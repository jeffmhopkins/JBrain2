package com.jbrain.watch

/** One thing the owner said, kept as it is heard. The line to the box may not be up yet, or may
 * drop and be dialed again, so each try reads it from the start and then waits for the rest:
 * the speech is held until a connection is ready, and nothing heard is lost to a new road. */
class Utterance(private val idleMs: Long = IDLE_MS, private val gain: Int = 1) {
    private val frames = mutableListOf<ByteArray>()
    private var done = false
    private var dropped = false

    @Synchronized
    fun add(frame: ShortArray) {
        if (done) return
        frames += pcm(frame, gain)
        (this as Object).notifyAll()
    }

    /** All of it is in. */
    @Synchronized
    fun finish() {
        done = true
        (this as Object).notifyAll()
    }

    /** Not worth sending after all: whoever is reading stops. */
    @Synchronized
    fun drop() {
        dropped = true
        done = true
        (this as Object).notifyAll()
    }

    /** What was said goes on: [next] starts with all of this, for a turn that asks it whole. */
    @Synchronized
    fun carryInto(next: Utterance) {
        synchronized(next) { next.frames += frames }
    }

    /** How long it is so far, in 20 ms frames as the mic gives them. */
    @get:Synchronized
    val size: Int get() = frames.size

    @get:Synchronized
    val isDropped: Boolean get() = dropped

    /** Every frame from the first, waiting for each that is still to come; null once all are read, or
     * at once if it was dropped. A mic delivers a frame every 20 ms, so [idleMs] with none is speech
     * nobody is finishing (a talk torn down under it): it is dropped rather than waited on forever. */
    fun reader(): () -> ByteArray? {
        var next = 0
        return {
            synchronized(this) {
                var waited = 0L
                while (!dropped && next >= frames.size && !done) {
                    if (waited >= idleMs) {
                        dropped = true
                        done = true
                        break
                    }
                    val from = System.nanoTime()
                    (this as Object).wait(idleMs - waited)
                    waited += (System.nanoTime() - from) / 1_000_000
                }
                if (dropped || next >= frames.size) null else frames[next++]
            }
        }
    }

    companion object {
        const val IDLE_MS = 10_000L

        /** Signed 16-bit little-endian, as the box takes it, [gain] times as loud. A sample that
         * would pass full scale is held at it, never wrapped round into a crack. */
        fun pcm(frame: ShortArray, gain: Int = 1): ByteArray {
            val out = ByteArray(frame.size * 2)
            for (i in frame.indices) {
                val s = (frame[i] * gain).coerceIn(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt())
                out[2 * i] = s.toByte()
                out[2 * i + 1] = (s shr 8).toByte()
            }
            return out
        }
    }
}
