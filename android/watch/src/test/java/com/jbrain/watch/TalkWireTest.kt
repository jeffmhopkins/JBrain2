package com.jbrain.watch

import java.io.IOException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class TalkWireTest {
    @Test
    fun `a turn is chunked raw PCM to the voice route, carrying the talk on`() {
        val head = TalkWire.head("abc_DEF-123").decodeToString()
        assertTrue(head.startsWith("POST /api/watch/talk?talk=abc_DEF-123&steps=1 HTTP/1.1\r\n"))
        // The box refuses anything else (watch_talk._from_the_watch), and a page's request with an Origin.
        assertTrue("Content-Type: audio/L16;rate=16000;channels=1\r\n" in head)
        assertTrue("Transfer-Encoding: chunked\r\n" in head)
        assertTrue("Host: owner.jbrain.home.arpa\r\n" in head)
        assertTrue("Origin" !in head && "Sec-Fetch" !in head)
        assertTrue(head.endsWith("\r\n\r\n"))
    }

    @Test
    fun `a talk id that is not the box's own is never sent`() {
        assertTrue(TalkWire.head(null).decodeToString().startsWith("POST /api/watch/talk?steps=1 "))
        assertTrue(TalkWire.head("a b\r\nX: y").decodeToString().startsWith("POST /api/watch/talk?steps=1 "))
        assertNull(TalkWire.endPath("../x"))
        assertEquals("/api/watch/talk/abc", TalkWire.endPath("abc"))
    }

    @Test
    fun `chunks are sized in hex and the speech ends with an empty one`() {
        assertEquals("a\r\n0123456789\r\n", TalkWire.chunk("0123456789".toByteArray()).decodeToString())
        assertEquals("0\r\n\r\n", TalkWire.LAST.decodeToString())
    }

    @Test
    fun `reads the answer's head and its chunked body as one stream`() {
        val answer = "HTTP/1.1 200 OK\r\nX-Talk-Id: t1\r\nTransfer-Encoding: chunked\r\n\r\n" +
            "3\r\nJT2\r\n5;x=y\r\nhello\r\n0\r\n\r\n"
        val input = answer.byteInputStream()
        val head = TalkWire.readHead(input)
        assertEquals(200, head.status)
        assertEquals("t1", head.header("X-Talk-Id"))
        assertEquals("JT2hello", TalkWire.body(input, head).readBytes().decodeToString())
    }

    @Test
    fun `a body of known length ends there, and one without either runs to the close`() {
        val input = "HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nJT2more".byteInputStream()
        assertEquals("JT2", TalkWire.body(input, TalkWire.readHead(input)).readBytes().decodeToString())
        val plain = "HTTP/1.1 204 No Content\r\n\r\n".byteInputStream()
        assertEquals(204, TalkWire.readHead(plain).status)
    }

    @Test
    fun `a broken answer is an error`() {
        assertThrows(IOException::class.java) { TalkWire.readHead("garbage".byteInputStream()) }
        val input = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n".byteInputStream()
        val head = TalkWire.readHead(input)
        assertThrows(IOException::class.java) { TalkWire.body(input, head).readBytes() }
        val cut = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n9\r\nJT2".byteInputStream()
        val cutHead = TalkWire.readHead(cut)
        assertThrows(IOException::class.java) { TalkWire.body(cut, cutHead).readBytes() }
    }

    @Test
    fun `a refusal before the speech is read is the box's answer, not a lost road`() {
        val input = "HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n".byteInputStream()
        val head = TalkWire.answer(input) { throw IOException("broken pipe") }
        assertEquals(403, head?.status)
    }

    @Test
    fun `an upload that failed with no answer is the road's failure`() {
        val failed = IOException("reset")
        val thrown = assertThrows(IOException::class.java) { TalkWire.answer("".byteInputStream()) { throw failed } }
        assertEquals(failed, thrown)
    }

    @Test
    fun `the answer is read once all the speech is up, and not for speech dropped`() {
        val input = "HTTP/1.1 204 No Content\r\n\r\n".byteInputStream()
        assertEquals(204, TalkWire.answer(input) { true }?.status)
        assertNull(TalkWire.answer("".byteInputStream()) { false })
    }

    @Test
    fun `the report carries numbers and a one-word reason only`() {
        assertEquals(
            "/api/watch/talk/report?why=offwristmore&began=5&played_ms=0",
            TalkWire.reportPath("off wrist & more", linkedMapOf("began" to 5L, "played_ms" to -3L)),
        )
    }

    @Test
    fun `spoken replies off asks the box for the words alone`() {
        assertTrue(String(TalkWire.head("abc", voice = false)).startsWith("POST /api/watch/talk?talk=abc&steps=1&voice=0 "))
        assertTrue(String(TalkWire.head(null)).startsWith("POST /api/watch/talk?steps=1 "))
    }
}
