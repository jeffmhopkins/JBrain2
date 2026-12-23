package com.jbrain.watch

/** One thing the owner said, kept as it is heard. The line to the box may not be up yet, or may
 * drop and be dialed again, so each try reads it from the start and then waits for the rest:
 * the speech is held until a connection is ready, and nothing heard is lost to a new road. */
class Utterance(private val idleMs: Long = IDLE_MS) {
    private val frames = mutableListOf<ByteArray>()
    private var done = false
    private var dropped = false

    @Synchronized
    fun add(frame: ShortArray) {
        if (done) return
        frames += pcm(frame)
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

        /** Signed 16-bit little-endian, as the box takes it. */
        fun pcm(frame: ShortArray): ByteArray {
            val out = ByteArray(frame.size * 2)
            for (i in frame.indices) {
                out[2 * i] = frame[i].toInt().toByte()
                out[2 * i + 1] = (frame[i].toInt() shr 8).toByte()
            }
            return out
        }
    }
}
