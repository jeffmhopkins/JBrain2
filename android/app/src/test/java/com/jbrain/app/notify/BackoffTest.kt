package com.jbrain.app.notify

import org.junit.Assert.assertEquals
import org.junit.Test

class BackoffTest {
    @Test
    fun `doubles to a ceiling and starts over once the line held`() {
        val b = Backoff()
        assertEquals(listOf(2_000L, 4_000L, 8_000L), List(3) { b.next() })
        repeat(20) { b.next() }
        assertEquals(Backoff.MAX_MS, b.next())
        b.reset()
        assertEquals(Backoff.MIN_MS, b.next())
    }

    @Test
    fun `a refusal waits at least a minute`() {
        val b = Backoff()
        b.refused()
        assertEquals(Backoff.REFUSED_MS, b.next())
    }
}
