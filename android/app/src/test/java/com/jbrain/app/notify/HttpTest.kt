package com.jbrain.app.notify

import java.io.ByteArrayInputStream
import java.io.EOFException
import java.io.IOException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class HttpTest {
    private fun bytes(s: String) = ByteArrayInputStream(s.toByteArray())

    @Test
    fun `a request names the box and closes after one answer`() {
        val wire = Http.request("POST", "/api/x", "owner.jbrain.home.arpa", mapOf("Cookie" to "a=b"), "{}".toByteArray())
            .decodeToString()
        assertEquals(
            "POST /api/x HTTP/1.1\r\nHost: owner.jbrain.home.arpa\r\nConnection: close\r\nCookie: a=b\r\n" +
                "Content-Length: 2\r\n\r\n{}",
            wire,
        )
    }

    @Test
    fun `nothing can be smuggled into the head`() {
        assertThrows(IllegalArgumentException::class.java) { Http.request("GET", "/a b", "h", emptyMap(), null) }
        assertThrows(IllegalArgumentException::class.java) { Http.request("GET", "/a\r\nX: y", "h", emptyMap(), null) }
        assertThrows(IllegalArgumentException::class.java) {
            Http.request("GET", "/", "h", mapOf("Cookie" to "a\r\nX: y"), null)
        }
        assertThrows(IllegalArgumentException::class.java) { Http.request("GET", "x", "h", emptyMap(), null) }
    }

    @Test
    fun `reads the status and every value of a header`() {
        val (status, headers) = Http.head(bytes("HTTP/1.1 204 No Content\r\nSet-Cookie: a=1; Path=/\r\nset-cookie: b=2\r\n\r\n"))
        assertEquals(204, status)
        assertEquals(listOf("a=1; Path=/", "b=2"), headers["set-cookie"])
    }

    @Test
    fun `a chunked body is put back together`() {
        val input = bytes("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n7;x=y\r\n, world\r\n0\r\n\r\n")
        val (_, headers) = Http.head(input)
        assertEquals("hello, world", Http.body(input, headers).readBytes().decodeToString())
    }

    @Test
    fun `a sized body stops at its length`() {
        val input = bytes("HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabcdef")
        val (_, headers) = Http.head(input)
        assertEquals("abc", Http.body(input, headers).readBytes().decodeToString())
    }

    @Test
    fun `a cut or malformed answer is an error, not a short read`() {
        assertThrows(IOException::class.java) { Http.head(bytes("SSH-2.0\r\n\r\n")) }
        val cut = bytes("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\na\r\nhel")
        val (_, headers) = Http.head(cut)
        assertThrows(EOFException::class.java) { Http.body(cut, headers).readBytes() }
        val bad = bytes("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n")
        val (_, h2) = Http.head(bad)
        assertThrows(IOException::class.java) { Http.body(bad, h2).readBytes() }
        assertTrue(runCatching { Http.line(bytes("x".repeat(9000) + "\n")) }.exceptionOrNull() is IOException)
    }
}
