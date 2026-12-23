package com.jbrain.watch

import java.io.IOException
import java.io.InputStream

/** One record of the box's answer to a turn: the desk panel's JT2 stream
 * (`backend/src/jbrain/api/panel_stream.py`, where the format is written down). */
sealed interface Jt2 {
    data class Heard(val text: String) : Jt2
    data class Status(val text: String) : Jt2
    data object Alive : Jt2
    data class Answer(val text: String, val speech: Boolean, val cut: Boolean) : Jt2
    class Pcm(val bytes: ByteArray) : Jt2
    data class End(val code: Int, val why: String) : Jt2
    data class StepStart(val index: Int, val label: String) : Jt2
    data class StepDone(val index: Int, val ok: Boolean) : Jt2

    /** The PCM records that follow, [bytes] of them, say the answer from [from] to [to] thousandths. */
    data class Spoken(val from: Int, val to: Int, val bytes: Long) : Jt2
    data class Ids(val asked: Long, val answer: Long) : Jt2

    /** A reminder the turn set, [at] in unix seconds, [chip] as it reads in the owner's zone. A box
     * from before the reply fields never sends one, and the talk goes on without the chip. */
    data class Reminder(val at: Long, val chip: String) : Jt2

    companion object {
        const val END_OK = 0
        const val END_NOTHING = 1
        const val END_FAILED = 2
    }
}

/** Reads JT2 off [input] a record at a time, as it arrives. A type it does not know is skipped, as
 * the format asks, so a newer box never breaks an older watch. */
class Jt2Reader(private val input: InputStream) {
    private var started = false

    /** The next record, or null where the body ends. A body that ends without [Jt2.End] was cut off,
     * which is for the caller to see; a body cut inside a record is an error. */
    fun next(): Jt2? {
        if (!started) {
            started = true
            val magic = input.readNBytes(MAGIC.size)
            if (!magic.contentEquals(MAGIC)) throw IOException("not JT2")
        }
        while (true) {
            val type = input.read()
            if (type < 0) return null
            val size = u8() or (u8() shl 8)
            if (size > MAX_RECORD) throw IOException("record of $size bytes")
            val p = input.readNBytes(size)
            if (p.size < size) throw IOException("cut off inside a record")
            parse(type, p)?.let { return it }
        }
    }

    private fun u8(): Int = input.read().also { if (it < 0) throw IOException("cut off inside a record") }

    private fun parse(type: Int, p: ByteArray): Jt2? = when (type) {
        HEARD -> Jt2.Heard(p.decodeToString())
        STATUS -> Jt2.Status(p.decodeToString())
        ALIVE -> Jt2.Alive
        ANSWER -> need(p, 1) { Jt2.Answer(p.decodeToString(1), speech = p[0].toInt() and 1 != 0, cut = p[0].toInt() and 2 != 0) }
        PCM -> Jt2.Pcm(p.copyOf(p.size - p.size % 2))
        END -> need(p, 1) { Jt2.End(p[0].toInt() and 0xff, p.decodeToString(1)) }
        STEP_START -> need(p, 1) { Jt2.StepStart(p[0].toInt() and 0xff, p.decodeToString(1)) }
        STEP_DONE -> need(p, 2) { Jt2.StepDone(p[0].toInt() and 0xff, p[1].toInt() != 0) }
        SPOKEN -> need(p, 8) { Jt2.Spoken(le(p, 0, 2).toInt(), le(p, 2, 2).toInt(), le(p, 4, 4)) }
        IDS -> need(p, 16) { Jt2.Ids(le(p, 0, 8), le(p, 8, 8)) }
        REMINDER -> need(p, 8) { Jt2.Reminder(le(p, 0, 8), p.decodeToString(8)) }
        else -> null
    }

    private inline fun need(p: ByteArray, n: Int, make: () -> Jt2): Jt2 =
        if (p.size < n) throw IOException("record too short") else make()

    private fun le(p: ByteArray, at: Int, n: Int): Long =
        (n - 1 downTo 0).fold(0L) { v, i -> (v shl 8) or (p[at + i].toLong() and 0xff) }

    private fun ByteArray.decodeToString(from: Int): String = copyOfRange(from, size).decodeToString()

    companion object {
        val MAGIC = "JT2".toByteArray()
        const val MAX_RECORD = 4096
        private const val HEARD = 0x01
        private const val STATUS = 0x02
        private const val ALIVE = 0x03
        private const val ANSWER = 0x04
        private const val PCM = 0x05
        private const val END = 0x06
        private const val STEP_START = 0x07
        private const val STEP_DONE = 0x08
        private const val SPOKEN = 0x09
        private const val IDS = 0x0A
        private const val REMINDER = 0x0B
    }
}
