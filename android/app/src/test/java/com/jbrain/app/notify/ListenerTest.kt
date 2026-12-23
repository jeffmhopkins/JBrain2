package com.jbrain.app.notify

import java.io.ByteArrayInputStream
import java.io.Closeable
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class ListenerTest {
    private class Sent(val method: String, val path: String, val headers: Map<String, String>, val body: String?)

    /** A box that answers each request from a queue, keyed by path. */
    private class FakeBox : BoxSend {
        val sent: MutableList<Sent> = Collections.synchronizedList(mutableListOf())
        val answers = mutableMapOf<String, ArrayDeque<() -> BoxLink.Response>>()
        val acked = CountDownLatch(1)

        fun on(path: String, answer: () -> BoxLink.Response) {
            answers.getOrPut(path) { ArrayDeque() }.add(answer)
        }

        var onHeld: (Closeable) -> Unit = {}

        override fun send(
            method: String,
            path: String,
            headers: Map<String, String>,
            body: ByteArray?,
            readTimeoutMs: Int,
            held: (Closeable) -> Unit,
        ): BoxLink.Response {
            held(Closeable {})
            onHeld(Closeable {})
            sent += Sent(method, path, headers, body?.decodeToString())
            if (path == Listener.ACK) acked.countDown()
            return answers[path]?.removeFirstOrNull()?.invoke() ?: answer(204)
        }
    }

    private class Mark(override var seq: Long = 0) : Listener.Mark

    private companion object {
        fun answer(status: Int, body: String = "", vararg headers: Pair<String, String>) = BoxLink.Response(
            status,
            headers.groupBy({ it.first.lowercase() }, { it.second }),
            ByteArrayInputStream(body.toByteArray()),
            Closeable {},
        )

        fun signedIn() = answer(204, "", "Set-Cookie" to "jb_session=abc; HttpOnly; Path=/", "Set-Cookie" to "x=1")

        fun event(seq: Long, title: String) =
            "id: $seq\ndata: " + JSONObject().put("title", title).put("channel", "replies").put("seq", seq).put("id", "n$seq") + "\n\n"
    }

    @Test
    fun `signs in, streams, posts each note and acks where it got to`() {
        val box = FakeBox()
        box.on(Listener.SESSION, ::signedIn)
        box.on(Listener.STREAM) { answer(200, ": hi\n\n" + event(4, "a") + event(5, "b")) }
        val mark = Mark()
        val posted = mutableListOf<String>()
        val listener = Listener(box, mark, { posted.add(it.title) }, ackAfterMs = 10)

        assertTrue(listener.once())

        assertEquals(listOf("a", "b"), posted)
        assertEquals(5L, mark.seq)
        val stream = box.sent.first { it.path == Listener.STREAM }
        assertEquals("jb_session=abc; x=1", stream.headers["Cookie"])
        assertNull("a phone with no mark lets the box's cursor decide", stream.headers["Last-Event-ID"])
        assertTrue(box.acked.await(5, TimeUnit.SECONDS))
        val ack = box.sent.first { it.path == Listener.ACK }
        assertEquals(5L, JSONObject(ack.body!!).getLong("seq"))
        assertEquals("jb_session=abc; x=1", ack.headers["Cookie"])
        listener.close()
    }

    @Test
    fun `the trail hears the sign-in, the stream's answer and how long it held`() {
        val box = FakeBox()
        box.on(Listener.SESSION, ::signedIn)
        box.on(Listener.STREAM) { answer(200, event(4, "a")) }
        val trail = Collections.synchronizedList(mutableListOf<Pair<String, Map<String, Any?>>>())
        val log = { e: String, f: Map<String, Any?> -> trail += e to f; Unit }
        val listener = Listener(box, Mark(), { true }, session = BoxSession(box, log), log = log, ackAfterMs = 10)

        assertTrue(listener.once())

        assertEquals(listOf("session.mint", "stream.answer", "stream.ended"), trail.map { it.first })
        assertEquals(204, trail[0].second["status"])
        assertEquals(200, trail[1].second["status"])
        assertEquals(1, trail[2].second["notes"])
        assertTrue((trail[2].second["held_ms"] as Long) >= 0)
        listener.close()
    }

    @Test
    fun `a burst is one ack, for the last`() {
        val box = FakeBox()
        box.on(Listener.SESSION, ::signedIn)
        box.on(Listener.STREAM) { answer(200, (1L..50L).joinToString("") { event(it, "n$it") }) }
        val listener = Listener(box, Mark(), { true }, ackAfterMs = 200)
        listener.once()
        assertTrue(box.acked.await(5, TimeUnit.SECONDS))
        Thread.sleep(300)
        val acks = box.sent.filter { it.path == Listener.ACK }
        assertEquals(1, acks.size)
        assertEquals(50L, JSONObject(acks.single().body!!).getLong("seq"))
        listener.close()
    }

    @Test
    fun `a reconnect says where this phone got to and keeps its session`() {
        val box = FakeBox()
        box.on(Listener.SESSION, ::signedIn)
        box.on(Listener.STREAM) { answer(200, event(9, "a")) }
        box.on(Listener.STREAM) { answer(200, "") }
        val listener = Listener(box, Mark(), { true }, ackAfterMs = 10)
        listener.once()
        listener.once()
        val streams = box.sent.filter { it.path == Listener.STREAM }
        assertEquals("9", streams[1].headers["Last-Event-ID"])
        assertEquals(1, box.sent.count { it.path == Listener.SESSION })
        listener.close()
    }

    @Test
    fun `a lapsed session signs in again on the next pass`() {
        val box = FakeBox()
        box.on(Listener.SESSION, ::signedIn)
        box.on(Listener.SESSION, ::signedIn)
        box.on(Listener.STREAM) { answer(401) }
        box.on(Listener.STREAM) { answer(200, "") }
        val listener = Listener(box, Mark(), { true })
        assertTrue(listener.once())
        assertTrue(listener.once())
        assertEquals(2, box.sent.count { it.path == Listener.SESSION })
        listener.close()
    }

    @Test
    fun `a box mid-update is a line to try again, not a refusal`() {
        val box = FakeBox()
        box.on(Listener.SESSION) { answer(502) }
        val listener = Listener(box, Mark(), { true })
        val failed = assertThrows(java.io.IOException::class.java) { listener.once() }
        assertFalse(failed is BoxSession.Refused)
        box.on(Listener.SESSION) { answer(204, "", "Set-Cookie" to "s=1; Path=/") }
        box.on(Listener.STREAM) { answer(503) }
        val again = assertThrows(java.io.IOException::class.java) { listener.once() }
        assertFalse(again is BoxSession.Refused)
        listener.close()
    }

    @Test
    fun `a phone the box won't let in is refused, with no stream asked for`() {
        val box = FakeBox()
        box.on(Listener.SESSION) { answer(403) }
        val listener = Listener(box, Mark(), { true })
        val refused = assertThrows(BoxSession.Refused::class.java) { listener.once() }
        assertEquals(403, refused.status)
        assertFalse(box.sent.any { it.path == Listener.STREAM })
        listener.close()
    }

    @Test
    fun `a broken event is skipped, not fatal`() {
        val box = FakeBox()
        box.on(Listener.SESSION, ::signedIn)
        box.on(Listener.STREAM) { answer(200, "data: {nope\n\n" + event(3, "ok")) }
        val posted = mutableListOf<String>()
        val listener = Listener(box, Mark(), { posted.add(it.title) })
        listener.once()
        assertEquals(listOf("ok"), posted)
        listener.close()
    }

    @Test
    fun `with nothing able to show, the stream stops and nothing is marked or acked`() {
        val box = FakeBox()
        box.on(Listener.SESSION, ::signedIn)
        box.on(Listener.STREAM) { answer(200, event(1, "a") + event(2, "b")) }
        val mark = Mark()
        var shown = 0
        val listener = Listener(box, mark, { shown++; false }, ackAfterMs = 10)
        listener.once()
        assertEquals(1, shown)
        assertEquals(0L, mark.seq)
        Thread.sleep(100)
        assertFalse(box.sent.any { it.path == Listener.ACK })
        listener.close()
    }

    @Test
    fun `a note that fails to show still moves the mark on`() {
        val box = FakeBox()
        box.on(Listener.SESSION, ::signedIn)
        box.on(Listener.STREAM) { answer(200, event(1, "boom") + event(2, "ok")) }
        val mark = Mark()
        val posted = mutableListOf<String>()
        val listener = Listener(box, mark, { if (it.title == "boom") error("no") else posted.add(it.title) })
        listener.once()
        assertEquals(listOf("ok"), posted)
        assertEquals(2L, mark.seq)
        listener.close()
    }

    @Test
    fun `closed mid-connect, the stream it was opening is never read`() {
        val box = FakeBox()
        box.on(Listener.SESSION, ::signedIn)
        box.on(Listener.STREAM) { answer(200, event(1, "late")) }
        val posted = mutableListOf<String>()
        lateinit var listener: Listener
        listener = Listener(box, Mark(), { posted.add(it.title) })
        box.onHeld = { listener.close() }
        listener.once()
        assertTrue(posted.isEmpty())
        assertFalse(listener.once())
    }
}
