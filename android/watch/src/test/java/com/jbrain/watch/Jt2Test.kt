package com.jbrain.watch

import java.io.ByteArrayOutputStream
import java.io.IOException
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class Jt2Test {
    /** A record as `panel_stream.record` writes it. */
    private fun record(type: Int, payload: ByteArray = ByteArray(0)) =
        byteArrayOf(type.toByte(), payload.size.toByte(), (payload.size shr 8).toByte()) + payload

    private fun le(v: Long, n: Int) = ByteArray(n) { (v shr (8 * it)).toByte() }

    private fun read(vararg parts: ByteArray): List<Jt2> {
        val out = ByteArrayOutputStream()
        out.write("JT2".toByteArray())
        parts.forEach(out::write)
        val reader = Jt2Reader(out.toByteArray().inputStream())
        return generateSequence { reader.next() }.toList()
    }

    @Test
    fun `reads a whole turn as the box sends it`() {
        val pcm = ByteArray(10) { it.toByte() }
        val got = read(
            record(0x01, "what time is it".toByteArray()),
            record(0x02, "Thinking…".toByteArray()),
            record(0x07, byteArrayOf(0) + "web_search · tide".toByteArray()),
            record(0x08, byteArrayOf(0, 1)),
            record(0x03),
            record(0x0B, le(1_767_000_000, 8) + "6:00 PM · call Mum".toByteArray()),
            record(0x04, byteArrayOf(1) + "It is ten.".toByteArray()),
            record(0x09, le(0, 2) + le(1000, 2) + le(10, 4)),
            record(0x05, pcm),
            record(0x0A, le(7, 8) + le(8, 8)),
            record(0x06, byteArrayOf(0)),
        )
        assertEquals(Jt2.Heard("what time is it"), got[0])
        assertEquals(Jt2.Status("Thinking…"), got[1])
        assertEquals(Jt2.StepStart(0, "web_search · tide"), got[2])
        assertEquals(Jt2.StepDone(0, true), got[3])
        assertEquals(Jt2.Alive, got[4])
        assertEquals(Jt2.Reminder(1_767_000_000, "6:00 PM · call Mum"), got[5])
        assertEquals(Jt2.Answer("It is ten.", speech = true, cut = false), got[6])
        assertEquals(Jt2.Spoken(0, 1000, 10), got[7])
        assertArrayEquals(pcm, (got[8] as Jt2.Pcm).bytes)
        assertEquals(Jt2.Ids(7, 8), got[9])
        assertEquals(Jt2.End(Jt2.END_OK, ""), got[10])
        assertEquals(11, got.size)
    }

    @Test
    fun `skips a type it does not know, as the format asks`() {
        val got = read(record(0x7F, "from a newer box".toByteArray()), record(0x06, byteArrayOf(1)))
        assertEquals(listOf(Jt2.End(Jt2.END_NOTHING, "")), got)
    }

    @Test
    fun `a stream without END just ends, for the caller to see it was cut off`() {
        assertEquals(listOf(Jt2.Heard("hi")), read(record(0x01, "hi".toByteArray())))
    }

    @Test
    fun `an answer flags speech and a cut`() {
        assertEquals(Jt2.Answer("x", speech = false, cut = true), read(record(0x04, byteArrayOf(2) + "x".toByteArray())).single())
    }

    @Test
    fun `refuses what is not JT2, a record cut short and one too long`() {
        assertThrows(IOException::class.java) { Jt2Reader("JT1".toByteArray().inputStream()).next() }
        assertThrows(IOException::class.java) { read(record(0x01, "hello".toByteArray()).copyOf(5)) }
        val long = byteArrayOf(0x01, 0x01, 0x10) + ByteArray(4097)
        assertThrows(IOException::class.java) { read(long) }
        assertThrows(IOException::class.java) { read(record(0x08, byteArrayOf(0))) }
    }

    @Test
    fun `an odd PCM byte is dropped`() {
        assertEquals(2, (read(record(0x05, byteArrayOf(1, 2, 3))).single() as Jt2.Pcm).bytes.size)
        assertTrue(read().isEmpty())
        assertNull(Jt2Reader("JT2".toByteArray().inputStream()).next())
    }
}
