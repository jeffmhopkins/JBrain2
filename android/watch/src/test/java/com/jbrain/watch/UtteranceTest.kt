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
}
