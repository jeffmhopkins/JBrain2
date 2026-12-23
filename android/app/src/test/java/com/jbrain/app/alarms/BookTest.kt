package com.jbrain.app.alarms

import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.time.ZonedDateTime
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BookTest {
    private val ny = ZoneId.of("America/New_York")

    // Tue 22 Dec 2026, 11:18 PM in New York.
    private val now = ZonedDateTime.of(2026, 12, 22, 23, 18, 0, 0, ny).toInstant()

    private fun at(day: Int, h: Int, m: Int) = ZonedDateTime.of(2026, 12, day, h, m, 0, 0, ny).toInstant()

    private fun alarm(id: String = "a", minute: Int = 390, days: Int = 0, enabled: Boolean = true, version: Long = 1) =
        Alarm(id, "alarm", "Wake up", minute, days, "America/New_York", 0, null, "beacon", 10, enabled, null, version, false)

    private fun timer(id: String = "t", fireAt: Instant) =
        Alarm(id, "timer", "Pasta", 0, 0, "America/New_York", 600, fireAt, "beacon", 10, true, null, 1, false)

    private fun book(saved: StringBuilder = StringBuilder()) =
        Book({ saved.toString().ifEmpty { null } }, { saved.setLength(0); saved.append(it) })

    @Test
    fun `a one-off rings at its next time and once only`() {
        val b = book()
        b.apply(listOf(alarm()), 1)
        assertEquals(at(23, 6, 30), b.next("a", now))
        b.rang("a", at(23, 6, 30))
        assertNull(b.next("a", at(23, 6, 31)))
    }

    @Test
    fun `weekdays skip the weekend, and a repeat rings again the next day`() {
        val b = book()
        b.apply(listOf(alarm(days = 0b0011111)), 1) // Mon-Fri
        val fri = at(25, 6, 30)
        b.rang("a", fri)
        assertEquals(at(28, 6, 30), b.next("a", fri)) // Monday 28th
    }

    @Test
    fun `a snooze wins until it passes, and a new time clears what rang`() {
        val b = book()
        b.apply(listOf(alarm(days = 127)), 1)
        b.rang("a", at(23, 6, 30))
        b.snooze("a", at(23, 6, 40))
        assertEquals(at(23, 6, 40), b.next("a", at(23, 6, 31)))
        b.apply(listOf(alarm(minute = 420, days = 127, version = 2)), 2)
        assertEquals(at(23, 7, 0), b.next("a", at(23, 6, 31)))
    }

    @Test
    fun `switched off nothing rings, and switched back on, a one-off is a new promise`() {
        val b = book()
        b.apply(listOf(alarm()), 1)
        b.rang("a", at(23, 6, 30))
        b.apply(listOf(alarm(enabled = false, version = 2)), 2)
        assertNull(b.next("a", at(23, 7, 0)))
        b.apply(listOf(alarm(enabled = true, version = 3)), 3)
        assertEquals(at(24, 6, 30), b.next("a", at(23, 7, 0)))
    }

    @Test
    fun `a deleted row goes, and the version only grows`() {
        val b = book()
        b.apply(listOf(alarm()), 5)
        b.apply(listOf(alarm().copy(deleted = true, version = 6)), 6)
        assertTrue(b.all().isEmpty())
        b.apply(emptyList(), 3)
        assertEquals(6L, b.version)
    }

    @Test
    fun `timers ring at their end, once, and late only within the grace`() {
        val b = book()
        val grace = Duration.ofMinutes(10)
        b.apply(listOf(timer(fireAt = now + Duration.ofMinutes(10))), 1, now)
        assertEquals(now + Duration.ofMinutes(10), b.next("t", now))
        val soon = now + Duration.ofMinutes(12)
        val late = b.late(soon)
        assertEquals(listOf("t"), late.map { it.alarm.id })
        assertFalse(b.missed(late.single(), soon, grace))
        assertTrue(b.missed(b.late(now + Duration.ofMinutes(25)).single(), now + Duration.ofMinutes(25), grace))
        b.rang("t", now + Duration.ofMinutes(10))
        assertNull(b.next("t", now))
        assertTrue(b.late(soon).isEmpty())
    }

    @Test
    fun `a one-off due while the phone was off is late, and missed past the grace`() {
        val b = book()
        val due = at(23, 6, 30)
        b.apply(listOf(alarm().copy(ringAt = due)), 1, now)
        assertEquals(due, b.next("a", now))
        // Off all night, on at 6:35 and at 9:00.
        val early = b.late(at(23, 6, 35)).single()
        assertEquals(due, early.due)
        assertFalse(b.missed(early, at(23, 6, 35), Duration.ofMinutes(10)))
        assertTrue(b.missed(b.late(at(23, 9, 0)).single(), at(23, 9, 0), Duration.ofMinutes(10)))
        // Not tomorrow at the same time: a one-off is one moment.
        assertNull(b.next("a", at(23, 9, 0)))
    }

    @Test
    fun `what came due before the phone knew of it is not late`() {
        val b = book()
        b.apply(listOf(alarm(days = 127)), 1, at(23, 7, 0)) // learned of at 7:00, after today's 6:30
        assertTrue(b.late(at(23, 7, 1)).isEmpty())
        assertEquals(listOf("a"), b.late(at(24, 6, 33)).map { it.alarm.id })
    }

    @Test
    fun `a ring once begun is not late again`() {
        val b = book()
        b.apply(listOf(alarm(days = 127)), 1, now)
        b.rang("a", at(23, 6, 30))
        assertTrue(b.late(at(23, 6, 32)).isEmpty())
    }

    @Test
    fun `a snooze is late when its time passes unrung, and stop ends only a standing one`() {
        val b = book()
        b.apply(listOf(alarm(days = 127)), 1, now)
        b.rang("a", at(23, 6, 30))
        b.snooze("a", at(23, 6, 40))
        assertEquals(at(23, 6, 40), b.snoozedUntil("a"))
        assertEquals(at(23, 6, 40), b.late(at(23, 6, 45)).single().due)
        b.rang("a", at(23, 6, 40))
        assertNull(b.snoozedUntil("a"))
    }

    @Test
    fun `a new pairing or a restored box starts the book over`() {
        val saved = StringBuilder()
        val b = book(saved)
        b.reset("phone-1")
        b.apply(listOf(alarm()), 7, now)
        b.tell("a", "rang", now)
        b.reset("phone-2")
        assertEquals(0L, b.version)
        assertTrue(b.all().isEmpty() && b.pending().isEmpty())
        assertEquals("phone-2", book(saved).owner)
    }

    @Test
    fun `everything survives a restart, events still to tell included`() {
        val saved = StringBuilder()
        val b = book(saved)
        b.apply(listOf(alarm(days = 127)), 4)
        b.rang("a", at(23, 6, 30))
        b.snooze("a", at(23, 6, 40))
        b.tell("a", "snoozed", at(23, 6, 30))
        val again = book(saved)
        assertEquals(4L, again.version)
        assertEquals(at(23, 6, 40), again.next("a", at(23, 6, 31)))
        assertEquals(listOf(Book.Pending("a", "snoozed", at(23, 6, 30))), again.pending())
        again.told(again.pending().single())
        assertTrue(book(saved).pending().isEmpty())
    }

    @Test
    fun `a corrupt store starts empty rather than crashing`() {
        val b = Book({ "{not json" }, {})
        assertTrue(b.all().isEmpty())
    }

    @Test
    fun `reads the box's sync row`() {
        val row = JSONObject(
            """{"id":"5d1","kind":"timer","label":"Pizza","minute":null,"days":0,"zone":"America/New_York",
               "duration_s":720,"fire_at":"2026-12-23T04:30:00+00:00","sound":"chime","snooze_min":10,
               "enabled":true,"session_id":null,"last_event":null,"last_event_at":null,"version":9,"deleted":false}""",
        )
        val a = Alarm.parse(row)!!
        assertTrue(a.timer)
        assertEquals(Instant.parse("2026-12-23T04:30:00Z"), a.fireAt)
        assertNull(a.sessionId)
        assertNull(a.ringAt)
        assertEquals(a, Alarm.parse(a.toJson()))
        val once = Alarm.parse(JSONObject("""{"id":"o","kind":"alarm","minute":390,"days":0,"ring_at":"2026-12-23T11:30:00+00:00"}"""))!!
        assertEquals(Instant.parse("2026-12-23T11:30:00Z"), once.ringAt)
        assertEquals(once, Alarm.parse(once.toJson()))
        assertNull(Alarm.parse(JSONObject("""{"id":"x","fire_at":"yesterday","kind":"timer"}""")))
    }

    @Test
    fun `spring forward rings at the shifted instant`() {
        val a = alarm(minute = 150, days = 0) // 2:30 AM, skipped on 14 March 2027
        val before = ZonedDateTime.of(2027, 3, 14, 1, 0, 0, 0, ny).toInstant()
        assertEquals(ZonedDateTime.of(2027, 3, 14, 3, 30, 0, 0, ny).toInstant(), a.nextRing(before))
    }

    @Test
    fun `a new zone is a new promise, and a begun ring is done`() {
        val b = book()
        b.apply(listOf(alarm(days = 127)), 1, now)
        b.rang("a", at(23, 7, 0))
        assertTrue(b.done("a", at(23, 6, 30)))
        assertFalse(b.done("a", at(24, 6, 30)))
        // Moved to Los Angeles at 9:30 New York: 6:30 there is still ahead, nothing is late.
        b.apply(listOf(alarm(days = 127, version = 2).copy(zone = "America/Los_Angeles")), 2, at(23, 9, 30))
        assertFalse(b.done("a", at(23, 6, 30)))
        assertTrue(b.late(at(23, 9, 31)).isEmpty())
    }

    @Test
    fun `a timer pops up instead of ringing, and only once`() {
        val end = now + Duration.ofMinutes(2)
        assertTrue(alarm().rings)
        assertFalse(timer(fireAt = end).rings)
        // The pop-up marks it handled as a ring does, so a second call from the system shows nothing.
        val b = book()
        b.apply(listOf(timer(fireAt = end)), 1)
        assertFalse(b.done("t", end))
        b.rang("t", end)
        assertTrue(b.done("t", end))
        assertNull(b.next("t", end))
    }
}
