package com.jbrain.app

import com.jbrain.boxlink.Http
import java.io.File
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TileHearingTest {
    private fun tempFile() = File.createTempFile("tiles", ".ndjson").apply { delete(); deleteOnExit() }

    private val heard = TileHearing("0200aabbccddeeff0011", -71, 1_800_000_000L, 35.2, -80.8, 9.0, 1_799_999_990L)

    @Test
    fun `a hearing round-trips, and the batch is what the box reads`() {
        assertEquals(heard, TileHearing.fromJson(heard.toJson()))
        val bare = TileHearing("02", null, 5)
        assertEquals(bare, TileHearing.fromJson(bare.toJson()))
        assertFalse(JSONObject(bare.toJson()).has("lat"))
        val body = JSONObject(TileHearing.batchJson(listOf(heard)))
        val one = body.getJSONArray("heard").getJSONObject(0)
        assertEquals("0200aabbccddeeff0011", one.getString("service_data"))
        assertEquals(1_799_999_990L, one.getLong("fix_tst"))
        assertEquals(9.0, one.getDouble("accuracy_m"), 0.0)
        assertNull(TileHearing.fromJson("{not json"))
    }

    @Test
    fun `hex is lower case, two digits a byte`() {
        assertEquals("0200ff0a", TileHearing.hex(byteArrayOf(2, 0, -1, 10)))
    }

    @Test
    fun `the same advert is kept once a minute`() {
        val t = TileThrottle()
        assertTrue(t.keep("a", 100))
        assertFalse(t.keep("a", 159))
        assertTrue(t.keep("b", 120))
        assertTrue(t.keep("a", 160))
    }

    @Test
    fun `the queue keeps the newest, skips a corrupt line, and drains in order`() {
        val f = tempFile()
        val q = TileQueue(f, capacity = 3)
        repeat(5) { q.add(heard.copy(tst = it.toLong())) }
        assertEquals(listOf(2L, 3L, 4L), q.peek(10).map { it.tst })
        f.appendText("garbage\n")
        assertEquals(3, q.peek(10).size)
        assertEquals(3, q.size())
        q.drop(2)
        assertEquals(listOf(4L), TileQueue(f).peek(10).map { it.tst })
        q.clear()
        assertEquals(0, q.size())
    }

    @Test
    fun `tiles go after the fixes, and leave the queue once the box has them`() {
        val q = TileQueue(tempFile()).apply { add(heard) }
        val calls = mutableListOf<String>()
        Uplink.sendTiles(q) { m, p, _ -> calls += "$m $p"; Http.Answer(503, "") }
        assertEquals(1, q.size())
        Uplink.sendTiles(q) { m, p, _ -> calls += "$m $p"; Http.Answer(200, """{"stored":1,"dropped":0}""") }
        assertEquals(0, q.size())
        assertEquals(listOf("POST /api/locations/app/tiles", "POST /api/locations/app/tiles"), calls)
        // Nothing waiting: no call at all.
        Uplink.sendTiles(q) { _, _, _ -> error("no call expected") }
    }
}
