package com.jbrain.boxlink

import java.io.IOException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class HttpTest {
    private fun read(text: String, max: Int = 1024) = Http.read(text.byteInputStream(Charsets.ISO_8859_1), max)

    @Test
    fun `a request names the box and says how long its body is`() {
        val text = Http.request("POST", "owner.example", "/api/x", "{\"a\":1}").decodeToString()
        assertTrue(text.startsWith("POST /api/x HTTP/1.1\r\nHost: owner.example\r\n"))
        assertTrue("Content-Length: 7\r\n" in text)
        assertTrue(text.endsWith("\r\n\r\n{\"a\":1}"))
        assertTrue("Content-Length" !in Http.request("GET", "h", "/", null).decodeToString())
    }

    @Test
    fun `reads an answer by its length, in chunks, or to the end`() {
        assertEquals("hi", read("HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi").body)
        val chunked = read("HTTP/1.1 201 Created\r\ntransfer-encoding: chunked\r\n\r\n2\r\nhe\r\n3;x\r\nllo\r\n0\r\n\r\n")
        assertEquals(201, chunked.status)
        assertEquals("hello", chunked.body)
        assertEquals("to end", read("HTTP/1.1 422 Unprocessable\r\n\r\nto end").body)
    }

    @Test
    fun `an answer too long, cut short or not HTTP is an error`() {
        assertThrows(IOException::class.java) { read("HTTP/1.1 200 OK\r\nContent-Length: 9999\r\n\r\nx", max = 10) }
        assertThrows(IOException::class.java) { read("HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nab") }
        assertThrows(IOException::class.java) { read("HTTP/1.1 200 OK\r\n\r\n" + "x".repeat(20), max = 10) }
        assertThrows(IOException::class.java) { read("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nff\r\n" + "x".repeat(255), max = 10) }
        assertThrows(IOException::class.java) { read("SSH-2.0\r\n\r\n") }
        assertThrows(IOException::class.java) { read("HTTP/1.1 200 OK\r\nContent-Length: -1\r\n\r\n") }
        assertThrows(IOException::class.java) { read("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n-1\r\n") }
    }
}
