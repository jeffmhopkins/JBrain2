package com.jbrain.app.dictate

import java.io.ByteArrayInputStream
import java.io.Closeable
import java.io.IOException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LiveWordsTest {
    private val shown = mutableListOf<String>()
    private fun words(open: (String) -> Pair<java.io.InputStream, Closeable> = { throw IOException() }) =
        LiveWords(open) { synchronized(shown) { shown += it } }

    @Test
    fun `each phrase's upload is tagged with the listening and its own number`() {
        val live = words()
        assertTrue(live.id.matches(Regex("[0-9a-f]{32}")))
        assertEquals(0, live.next())
        assertEquals(1, live.next())
        assertEquals("listen=${live.id}&n=1", live.tag(1))
    }

    @Test
    fun `a phrase's words show as they change and go when it is done`() {
        val live = words()
        assertTrue(live.heard("""{"live": true}"""))
        live.heard("""{"n": 0, "text": "Hel"}""")
        live.heard("""{"n": 0, "text": "Hello there"}""")
        live.heard("""{"n": 0, "done": true}""")
        assertEquals(listOf("Hel", "Hello there", ""), shown)
    }

    @Test
    fun `the trail's line counts what the box sent to show`() {
        val live = words()
        assertEquals(null, live.boxLive)
        live.heard("""{"live": true}""")
        live.heard("""{"n": 0, "text": "Hel"}""")
        live.heard("""{"n": 0, "text": "Hello"}""")
        assertEquals(true, live.boxLive)
        assertEquals(2, live.shown)
        assertEquals(null, live.openMs)
    }

    @Test
    fun `words for a phrase already done never come back`() {
        val live = words()
        live.heard("""{"n": 2, "done": true}""")
        live.heard("""{"n": 2, "text": "late"}""")
        assertEquals(emptyList<String>(), shown)
    }

    @Test
    fun `an earlier phrase finishing does not take the next one's words away`() {
        val live = words()
        live.heard("""{"n": 1, "text": "second"}""")
        live.heard("""{"n": 0, "done": true}""")
        assertEquals(listOf("second"), shown)
    }

    @Test
    fun `a box that hears after each pause ends the stream at once`() {
        assertFalse(words().heard("""{"live": false}"""))
    }

    @Test
    fun `junk is passed over`() {
        val live = words()
        assertTrue(live.heard("not json"))
        assertTrue(live.heard("""{"text": "no number"}"""))
        assertTrue(live.heard("""{"n": 0, "text": ""}"""))
        assertEquals(emptyList<String>(), shown)
    }

    @Test
    fun `clearing or stopping takes away what shows, once`() {
        val live = words()
        live.clear()
        live.heard("""{"n": 0, "text": "Hi"}""")
        live.clear()
        live.clear()
        live.heard("""{"n": 1, "text": "Again"}""")
        live.stop()
        live.heard("""{"n": 1, "text": "After"}""")
        assertEquals(listOf("Hi", "", "Again", ""), shown)
    }

    @Test
    fun `the stream is read off the box's own route and let go when listening stops`() {
        val asked = mutableListOf<String>()
        val closed = CountDownLatch(1)
        val body = "data: {\"live\": true}\n\ndata: {\"n\": 0, \"text\": \"Hey\"}\n\n"
        val live = words { path ->
            asked += path
            ByteArrayInputStream(body.toByteArray()) to Closeable { closed.countDown() }
        }.start()
        assertTrue(closed.await(5, TimeUnit.SECONDS))
        assertEquals(listOf("${LiveWords.PATH}?listen=${live.id}"), asked)
        assertEquals(listOf("Hey"), synchronized(shown) { shown.toList() })
    }

    @Test
    fun `a stream that can't be opened costs nothing but the live words`() {
        val live = words { throw IOException("no road") }.start()
        live.stop()
        assertEquals(emptyList<String>(), shown)
    }

    @Test
    fun `a phrase whose upload ended shows no late live words, and no other phrase is touched`() {
        val live = words()
        live.heard("""{"n": 1, "text": "second"}""")
        live.landed(0)
        live.heard("""{"n": 0, "text": "first late"}""")
        live.landed(1)
        live.landed(1) // twice: no harm
        live.heard("""{"n": 1, "text": "second late"}""")
        assertEquals(listOf("second", ""), shown)
    }
}
