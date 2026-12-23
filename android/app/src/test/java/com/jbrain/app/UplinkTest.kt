package com.jbrain.app

import com.jbrain.boxlink.Http
import java.io.IOException
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class UplinkTest {
    private class MemoryQueue : FixQueue {
        val items = ArrayDeque<LocationReport>()
        override fun enqueue(report: LocationReport) = items.addLast(report)
        override fun peek() = items.firstOrNull()
        override fun peekBatch(max: Int) = items.take(max)
        override fun removeFirst(count: Int) = repeat(count.coerceAtMost(items.size)) { items.removeFirst() }
        override fun size() = items.size
        override fun clear() = items.clear()
    }

    private class Memory(override var sharing: Sharing = Sharing.DEFAULT, override var pending: Sharing? = null) : TrackState

    private val status = Status("on", backgroundOk = true, preciseOk = true, batterySaver = false, queued = 0, appVersion = 7)

    private fun queueOf(n: Int) = MemoryQueue().apply { repeat(n) { enqueue(LocationReport(35.2271, -80.8431, 1_800_000_000L + it)) } }

    private val on = """{"sharing":{"state":"on","until":null,"changed_at":null},"stored":1,"dropped":0}"""

    @Test
    fun `a pause holds until its time, and then it is over`() {
        val pause = Sharing(Sharing.PAUSED, 1_000)
        assertFalse(pause.recording(999))
        assertTrue(pause.recording(1_000))
        assertFalse(Sharing(Sharing.OFF).recording(Long.MAX_VALUE))
        assertTrue(Sharing.DEFAULT.recording(0))
    }

    @Test
    fun `reads the switch from either route's answer, and nothing else`() {
        assertEquals(Sharing.DEFAULT, Uplink.sharing(on))
        val paused = Uplink.sharing("""{"state":"paused","until":"2027-01-01T10:00:00.123+00:00","changed_at":null}""")
        assertEquals(Sharing(Sharing.PAUSED, 1_798_797_600_123L), paused)
        assertNull(Uplink.sharing("""{"state":"maybe"}"""))
        assertNull(Uplink.sharing("<html>"))
    }

    @Test
    fun `a batch carries the fixes and the phone's status`() {
        val o = JSONObject(Uplink.fixes(queueOf(2).items, status))
        assertEquals(2, o.getJSONArray("fixes").length())
        assertEquals(35.2271, o.getJSONArray("fixes").getJSONObject(0).getDouble("lat"), 0.0)
        assertEquals("on", o.getJSONObject("report").getString("tracking"))
        assertEquals(7, o.getJSONObject("report").getInt("app_version"))
        assertTrue(JSONObject(Uplink.change(Sharing.DEFAULT)).isNull("until"))
        assertEquals("1970-01-01T00:00:01Z", JSONObject(Uplink.change(Sharing(Sharing.PAUSED, 1_000))).getString("until"))
    }

    @Test
    fun `fixes leave the queue only once the box has them`() {
        val queue = queueOf(3)
        val calls = mutableListOf<String>()
        val sent = Uplink.flush(queue, Memory(), { status }) { m, p, _ -> calls += "$m $p"; Http.Answer(200, on) }
        assertEquals(Uplink.Outcome.SENT, sent)
        assertEquals(0, queue.size())
        assertEquals(listOf("POST ${Uplink.FIXES}"), calls)

        val kept = queueOf(3)
        assertEquals(Uplink.Outcome.LATER, Uplink.flush(kept, Memory(), { status }) { _, _, _ -> throw IOException("away") })
        assertEquals(3, kept.size())
        assertEquals(Uplink.Outcome.LATER, Uplink.flush(kept, Memory(), { status }) { _, _, _ -> Http.Answer(429, "") })
        assertEquals(3, kept.size())
        // Not just a dropped line: anything that goes wrong waits for the next round.
        assertEquals(Uplink.Outcome.LATER, Uplink.flush(kept, Memory(), { status }) { _, _, _ -> error("no key") })
        assertEquals(3, kept.size())
    }

    @Test
    fun `a backlog drains a little at a time, and a batch the box refuses is dropped`() {
        val queue = queueOf(Uplink.BATCH * 3)
        assertEquals(Uplink.Outcome.MORE, Uplink.flush(queue, Memory(), { status }) { _, _, _ -> Http.Answer(200, on) })
        assertEquals(Uplink.BATCH, queue.size())
        assertEquals(Uplink.Outcome.SENT, Uplink.flush(queue, Memory(), { status }) { _, _, _ -> Http.Answer(422, "") })
        assertEquals(0, queue.size())
    }

    @Test
    fun `an empty queue still reports and brings back the switch`() {
        val state = Memory()
        val paused = """{"sharing":{"state":"paused","until":"2027-01-01T10:00:00+00:00"}}"""
        Uplink.flush(MemoryQueue(), state, { status }) { _, _, body ->
            assertEquals(0, JSONObject(body!!).getJSONArray("fixes").length())
            Http.Answer(200, paused)
        }
        assertEquals(Sharing.PAUSED, state.sharing.state)
    }

    @Test
    fun `the owner's own change goes first, and the box's old word can't undo it`() {
        val mine = Sharing(Sharing.PAUSED, 2_000_000_000_000L)
        val state = Memory(sharing = mine, pending = mine)
        val calls = mutableListOf<String>()
        val away = Uplink.flush(queueOf(1), state, { status }) { m, _, _ -> calls += m; Http.Answer(503, "") }
        assertEquals(Uplink.Outcome.LATER, away)
        assertEquals(listOf("PUT"), calls)
        assertEquals(mine, state.pending)

        Uplink.flush(queueOf(1), state, { status }) { m, _, _ ->
            if (m == "PUT") Http.Answer(200, """{"state":"paused","until":"2033-05-18T03:33:20+00:00"}""") else Http.Answer(200, on)
        }
        assertNull(state.pending)
        assertEquals(Sharing.DEFAULT, state.sharing)

        val refused = Memory(pending = Sharing(Sharing.PAUSED, 1))
        Uplink.flush(MemoryQueue(), refused, { status }) { m, _, _ -> if (m == "PUT") Http.Answer(422, "") else Http.Answer(200, on) }
        assertNull(refused.pending)
    }
}
