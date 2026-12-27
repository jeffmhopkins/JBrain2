package com.jbrain.app.health

import com.jbrain.app.NativeBridge
import com.jbrain.app.health.HealthBridge.Availability
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZoneOffset
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HealthBridgeTest {
    private class Fake : HealthBridge.Source {
        var available = Availability.READY
        var granted = false
        var grants = true
        var requests = 0
        var asked: Pair<LocalDate, LocalDate>? = null
        var days: Map<LocalDate, Double> = emptyMap()
        var worn: Set<LocalDate>? = null
        var unreadable = false

        override fun availability() = available
        override fun granted() = granted
        override fun request(): Boolean {
            requests++
            granted = grants
            return grants
        }
        override fun daily(from: LocalDate, to: LocalDate): Map<LocalDate, Double> {
            asked = from to to
            return days
        }
        override fun recorded(from: LocalDate, to: LocalDate): Set<LocalDate> {
            if (unreadable) throw SecurityException("no read")
            return worn ?: days.keys
        }
    }

    private val today = LocalDate.of(2026, 12, 26)
    private val fake = Fake()
    private val bridge = HealthBridge(fake) { today }

    private fun range(from: String, to: String) = JSONObject().put("from", from).put("to", to)

    @Test
    fun `status says whether Health Connect is there and granted`() {
        val first = bridge.handle("health.status", JSONObject())
        assertTrue(first.getBoolean("ok"))
        assertEquals("ready", first.getString("available"))
        assertFalse(first.getBoolean("granted"))
        fake.granted = true
        assertTrue(bridge.handle("health.status", JSONObject()).getBoolean("granted"))
        fake.available = Availability.NOT_INSTALLED
        val gone = bridge.handle("health.status", JSONObject())
        assertEquals("not_installed", gone.getString("available"))
        assertFalse(gone.getBoolean("granted"))
    }

    @Test
    fun `request asks once and not again when already granted`() {
        assertTrue(bridge.handle("health.request", JSONObject()).getBoolean("granted"))
        assertTrue(bridge.handle("health.request", JSONObject()).getBoolean("granted"))
        assertEquals(1, fake.requests)
        fake.granted = false
        fake.grants = false
        assertFalse(bridge.handle("health.request", JSONObject()).getBoolean("granted"))
    }

    @Test
    fun `request is refused when Health Connect needs an update`() {
        fake.available = Availability.UPDATE_REQUIRED
        val answer = bridge.handle("health.request", JSONObject())
        assertFalse(answer.getBoolean("ok"))
        assertEquals("UPDATE_REQUIRED", answer.getString("fix"))
        assertEquals(0, fake.requests)
    }

    @Test
    fun `daily returns each day in order, rounded, dropping what the box would refuse`() {
        fake.granted = true
        fake.days = mapOf(
            LocalDate.of(2026, 12, 25) to 2480.44,
            LocalDate.of(2026, 12, 24) to 2210.0,
            LocalDate.of(2026, 12, 23) to Double.NaN,
            LocalDate.of(2026, 12, 22) to 25_000.0,
            LocalDate.of(2026, 11, 1) to 100.0,
        )
        val answer = bridge.handle("health.daily", range("2026-12-20", "2026-12-26"))
        assertTrue(answer.getBoolean("ok"))
        val days = answer.getJSONArray("days")
        assertEquals(2, days.length())
        assertEquals("2026-12-24", days.getJSONObject(0).getString("date"))
        assertEquals(2210.0, days.getJSONObject(0).getDouble("kcal"), 0.0)
        assertEquals(2480.4, days.getJSONObject(1).getDouble("kcal"), 0.0)
        assertEquals(LocalDate.of(2026, 12, 20) to today, fake.asked)
    }

    @Test
    fun `a day with no watch record is Health Connect's resting estimate and is left out`() {
        fake.granted = true
        fake.days = mapOf(
            LocalDate.of(2026, 12, 24) to 1650.0,
            LocalDate.of(2026, 12, 25) to 2480.0,
            LocalDate.of(2026, 12, 26) to 900.0,
        )
        // The watch was off on the 24th: Health Connect still pads that day with resting energy.
        fake.worn = setOf(LocalDate.of(2026, 12, 25), LocalDate.of(2026, 12, 26))
        val days = bridge.handle("health.daily", range("2026-12-20", "2026-12-26")).getJSONArray("days")
        assertEquals(listOf("2026-12-25", "2026-12-26"), (0 until days.length()).map { days.getJSONObject(it).getString("date") })
        fake.worn = emptySet()
        assertEquals(0, bridge.handle("health.daily", range("2026-12-20", "2026-12-26")).getJSONArray("days").length())
    }

    @Test
    fun `a sync that cannot read the records sends nothing rather than unverified days`() {
        fake.granted = true
        fake.days = mapOf(LocalDate.of(2026, 12, 25) to 2480.0)
        fake.unreadable = true
        val answer = bridge.handle("health.daily", range("2026-12-20", "2026-12-26"))
        assertFalse(answer.getBoolean("ok"))
        assertEquals(HealthBridge.UNVERIFIED, answer.getString("fix"))
    }

    @Test
    fun `records are bucketed by their own local start day, the app's and the platform's left out`() {
        val utc = ZoneId.of("UTC")
        val la = ZoneOffset.ofHours(-8)
        val starts = listOf(
            // 23:30 in Los Angeles on the 24th is the 25th in UTC: its own offset decides.
            HealthBridge.Start("com.google.android.apps.fitness", Instant.parse("2026-12-25T07:30:00Z"), la),
            HealthBridge.Start("com.google.android.apps.fitness", Instant.parse("2026-12-26T10:00:00Z"), null),
            HealthBridge.Start("android", Instant.parse("2026-12-23T10:00:00Z"), null),
            HealthBridge.Start("com.jbrain.app", Instant.parse("2026-12-22T10:00:00Z"), null),
        )
        assertEquals(
            setOf(LocalDate.of(2026, 12, 24), LocalDate.of(2026, 12, 26)),
            HealthBridge.wornDays(starts, setOf("android", "com.jbrain.app"), utc),
        )
    }

    @Test
    fun `daily is refused without the grant or with a bad range`() {
        assertEquals("NOT_GRANTED", bridge.handle("health.daily", range("2026-12-20", "2026-12-26")).getString("fix"))
        fake.granted = true
        for (bad in listOf(
            range("2026-12-26", "2026-12-20"),
            range("yesterday", "2026-12-26"),
            JSONObject(),
            range("2025-01-01", "2026-12-26"),
            range("2026-12-20", "2026-12-30"),
        )) {
            assertEquals(HealthBridge.BAD_RANGE, bridge.handle("health.daily", bad).getString("fix"))
        }
        assertNull(fake.asked)
        // Tomorrow is allowed: a phone a little ahead of the page is the same day to the owner.
        assertTrue(bridge.handle("health.daily", range("2026-12-27", "2026-12-27")).getBoolean("ok"))
        // 400 days, today included, is the longest span.
        assertTrue(bridge.handle("health.daily", range("2025-11-22", "2026-12-26")).getBoolean("ok"))
    }

    @Test
    fun `an unknown call is named so`() {
        assertEquals(HealthBridge.UNKNOWN, bridge.handle("health.write", JSONObject()).getString("fix"))
    }

    @Test
    fun `the bridge advertises it beside the watch`() {
        assertTrue(HealthBridge.CAPABILITY in NativeBridge.CAPABILITIES)
    }
}
