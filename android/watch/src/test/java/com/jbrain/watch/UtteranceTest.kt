package com.jbrain.watch

import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class UtteranceTest {
    private fun drain(read: () -> ByteArray?) = generateSequence { read() }.toList()

    @Test
    fun `speech is little-endian 16-bit, as the box takes it`() {
        assertArrayEquals(byteArrayOf(0x34, 0x12, 0xff.toByte(), 0xff.toByte()), Utterance.pcm(shortArrayOf(0x1234, -1)))
    }

    @Test
    fun `a second try reads it all again from the start`() {
        val u = Utterance()
        u.add(shortArrayOf(1))
        u.add(shortArrayOf(2))
        u.finish()
        assertEquals(2, drain(u.reader()).size)
        assertEquals(2, drain(u.reader()).size)
    }

    @Test
    fun `a reader waits for speech still being said`() {
        val u = Utterance()
        u.add(shortArrayOf(1))
        val read = u.reader()
        val all = CompletableFuture.supplyAsync { drain(read).size }
        Thread.sleep(50)
        u.add(shortArrayOf(2))
        u.finish()
        assertEquals(2, all.get(2, TimeUnit.SECONDS))
    }

    @Test
    fun `a dropped one stops its reader at once`() {
        val u = Utterance()
        u.add(shortArrayOf(1))
        val read = u.reader()
        u.drop()
        assertNull(read())
        u.add(shortArrayOf(2))
        assertNull(u.reader()())
    }

    @Test
    fun `a reader stops waiting on speech nobody finishes`() {
        val u = Utterance(idleMs = 50)
        u.add(shortArrayOf(1))
        val all = CompletableFuture.supplyAsync { drain(u.reader()).size }
        assertEquals(1, all.get(2, TimeUnit.SECONDS))
        assertEquals(true, u.isDropped)
    }

    @Test
    fun `speech that keeps coming is waited for past the bound`() {
        val u = Utterance(idleMs = 200)
        val all = CompletableFuture.supplyAsync { drain(u.reader()).size }
        repeat(5) {
            Thread.sleep(60)
            u.add(shortArrayOf(1))
        }
        u.finish()
        assertEquals(5, all.get(2, TimeUnit.SECONDS))
    }

    @Test
    fun `speech is sent louder by the mic setting's gain, held at full scale and never wrapped`() {
        val pcm = Utterance.pcm(shortArrayOf(100, -100, 20_000, -20_000), gain = 2)
        fun sample(i: Int) = ((pcm[2 * i + 1].toInt() shl 8) or (pcm[2 * i].toInt() and 0xff)).toShort()
        assertEquals(listOf<Short>(200, -200, Short.MAX_VALUE, Short.MIN_VALUE), List(4, ::sample))
    }

    @Test
    fun `what is carried on starts with all that was said`() {
        val first = Utterance().apply { add(ShortArray(1) { 1 }); add(ShortArray(1) { 2 }); finish() }
        val next = Utterance()
        first.carryInto(next)
        next.add(ShortArray(1) { 3 })
        next.finish()
        assertEquals(3, next.size)
        val read = next.reader()
        assertEquals(listOf<Byte>(1, 2, 3), List(3) { read()!![0] })
    }
}
