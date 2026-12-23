package com.jbrain.app

import com.jbrain.boxlink.Http
import java.io.File
import java.io.IOException
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TrailTest {
    private fun tempFile() = File.createTempFile("trail", ".ndjson").apply { delete(); deleteOnExit() }

    private class Box(var status: Int = 204) {
        val bodies = mutableListOf<JSONObject>()
        var down = false

        fun call(method: String, path: String, body: String?): Http.Answer {
            if (down) throw IOException("no route")
            assertEquals("POST", method)
            assertEquals(Trail.PATH, path)
            bodies += JSONObject(body!!)
            return Http.Answer(status, "")
        }
    }

    @Test
    fun aLineIsAnEventWithAFewPlainFields() {
        val trail = Trail(FileLines(tempFile()), clock = { 1_000L })
        trail.note("notify.start", "why" to "opened", "paired" to true, "ms" to 5L, "road" to null)
        val box = Box()
        assertTrue(trail.ship(7, box::call))
        val sent = box.bodies.single()
        assertEquals(7, sent.getInt("app_version"))
        val line = sent.getJSONArray("lines").getJSONObject(0)
        assertEquals("notify.start", line.getString("event"))
        assertEquals(1_000L, line.getLong("at"))
        assertEquals(1L, line.getLong("seq"))
        val fields = line.getJSONObject("fields")
        assertEquals("opened", fields.getString("why"))
        assertTrue(fields.getBoolean("paired"))
        assertEquals(5L, fields.getLong("ms"))
        assertTrue(fields.isNull("road"))
    }

    @Test
    fun aFailureSaysItsKindAndAScrubbedMessage() {
        val trail = Trail(FileLines(tempFile()))
        val secret = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
        trail.failed("notify.cut", IOException("refused https://tunnel.example/$secret?x=1 after $secret"))
        val box = Box()
        trail.ship(1, box::call)
        val fields = box.bodies.single().getJSONArray("lines").getJSONObject(0).getJSONObject("fields")
        assertEquals("IOException", fields.getString("error"))
        assertEquals("refused <link> after <token>", fields.getString("message"))
    }

    @Test
    fun scrubKeepsWhatAReaderNeeds() {
        assertEquals("stream answered 502", Trail.scrub("stream answered 502"))
        assertEquals("192.168.1.20:8443 timed out", Trail.scrub("192.168.1.20:8443 timed out"))
        assertEquals("Unable to resolve host \"<host>\"", Trail.scrub("Unable to resolve host \"box.example.org\""))
        assertEquals("java.net.SocketTimeoutException: timeout", Trail.scrub("java.net.SocketTimeoutException: timeout"))
        assertEquals("<host>:8443 refused", Trail.scrub("box.example.org:8443 refused"))
        assertEquals(Trail.MAX_TEXT, Trail.scrub("ab ".repeat(500)).length)
    }

    @Test
    fun linesWaitOnThePhoneUntilTheBoxHasThem() {
        val file = tempFile()
        val trail = Trail(FileLines(file))
        trail.note("a")
        trail.note("b")
        val box = Box().apply { down = true }
        assertFalse(trail.ship(1, box::call))
        box.status = 503
        box.down = false
        assertFalse(trail.ship(1, box::call))
        // A restart keeps them.
        val again = Trail(FileLines(file))
        box.status = 204
        assertTrue(again.ship(1, box::call))
        assertEquals(listOf("a", "b"), box.bodies.last().getJSONArray("lines").let { a -> (0 until a.length()).map { a.getJSONObject(it).getString("event") } })
        // And once sent they are gone, from the file too.
        assertEquals(0, FileLines(file).size())
        box.bodies.clear()
        assertTrue(again.ship(1, box::call))
        assertTrue(box.bodies.isEmpty())
    }

    @Test
    fun aBatchTheBoxWillNeverTakeDoesNotWedgeTheRest() {
        val trail = Trail(FileLines(tempFile()))
        trail.note("a")
        val box = Box(status = 422)
        assertTrue(trail.ship(1, box::call))
        box.status = 204
        trail.note("b")
        assertTrue(trail.ship(1, box::call))
        assertEquals("b", box.bodies.last().getJSONArray("lines").getJSONObject(0).getString("event"))
        assertEquals(1, box.bodies.last().getInt("lost"))
    }

    @Test
    fun aLongBacklogGoesInBatchesAndAFewAtATime() {
        val trail = Trail(FileLines(tempFile()))
        repeat(Trail.BATCH * Trail.BATCHES + 5) { trail.note("e") }
        val box = Box()
        assertFalse(trail.ship(1, box::call))
        assertEquals(Trail.BATCHES, box.bodies.size)
        assertTrue(box.bodies.all { it.getJSONArray("lines").length() == Trail.BATCH })
        assertTrue(trail.ship(1, box::call))
        assertEquals(5, box.bodies.last().getJSONArray("lines").length())
    }

    @Test
    fun theCapDropsTheOldestAndTheBoxIsToldHowMany() {
        val trail = Trail(FileLines(tempFile(), capacity = 10))
        repeat(11) { trail.note("e$it") }
        val box = Box()
        trail.ship(1, box::call)
        val sent = box.bodies.single()
        val events = sent.getJSONArray("lines").let { a -> (0 until a.length()).map { a.getJSONObject(it).getString("event") } }
        // Trimmed to under the cap at once, so the file is rewritten seldom.
        assertEquals((2..10).map { "e$it" }, events)
        assertEquals(2, sent.getInt("lost"))
        trail.note("next")
        trail.ship(1, box::call)
        assertEquals(0, box.bodies.last().getInt("lost"))
    }

    @Test
    fun aTrimWhileABatchIsOnItsWayDropsOnlyWhatWasSent() {
        lateinit var trail: Trail
        trail = Trail(FileLines(tempFile(), capacity = 10))
        repeat(10) { trail.note("old$it") }
        var sent = emptyList<String>()
        val ok = trail.ship(1) { _, _, body ->
            sent = JSONObject(body!!).getJSONArray("lines").let { a -> (0 until a.length()).map { a.getJSONObject(it).getString("event") } }
            // Over the cap mid-send: the two oldest are trimmed, so the front is no longer the batch.
            trail.note("new")
            Http.Answer(204, "")
        }
        assertTrue(ok)
        assertEquals(10, sent.size)
        val box = Box()
        trail.ship(1, box::call)
        val left = box.bodies.single().getJSONArray("lines")
        assertEquals("new", left.getJSONObject(0).getString("event"))
        assertEquals(1, left.length())
        // The two trimmed were in the batch the box took: nothing was lost.
        assertEquals(0, box.bodies.single().getInt("lost"))
    }

    @Test
    fun manyFieldsAreCutToTheFirstFew() {
        val trail = Trail(FileLines(tempFile()))
        trail.note("e", *(0 until 30).map { "k$it" to it }.toTypedArray())
        val box = Box()
        trail.ship(1, box::call)
        val fields = box.bodies.single().getJSONArray("lines").getJSONObject(0).getJSONObject("fields")
        assertEquals(Trail.MAX_FIELDS, fields.length())
    }
}
