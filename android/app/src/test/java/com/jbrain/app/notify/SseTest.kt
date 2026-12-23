package com.jbrain.app.notify

import java.io.ByteArrayInputStream
import java.io.IOException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

class SseTest {
    private fun sse(s: String) = Sse(ByteArrayInputStream(s.toByteArray()))

    @Test
    fun `reads ids and data and skips keepalives`() {
        val events = sse(": keepalive\n\nid: 7\ndata: {\"a\":1}\n\ndata: one\r\ndata: two\r\n\r\n")
        assertEquals(Sse.Event("7", "{\"a\":1}"), events.next())
        assertEquals(Sse.Event(null, "one\ntwo"), events.next())
        assertNull(events.next())
    }

    @Test
    fun `keeps text in any language`() {
        assertEquals("café ✓", sse("data: café ✓\n\n").next()?.data)
    }

    @Test
    fun `a huge event is refused`() {
        assertThrows(IOException::class.java) { sse("data: " + "x".repeat(70_000) + "\n\n").next() }
    }
}
