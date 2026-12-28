package com.jbrain.app.health

import com.jbrain.app.NativeBridge
import com.jbrain.app.health.HealthBridge.Availability
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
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
        val held = mutableSetOf<String>()
        var offered: Set<String> = HealthBridge.CORE_READS.toSet()
        /** What the owner allows of what Health Connect's screen asks. */
        var allows: (Set<String>) -> Set<String> = { it }
        var requests = 0
        var lastAsk: Set<String> = emptySet()
        var granted: Boolean
            get() = HealthBridge.CALORIES in held
            set(v) {
                if (v) held += HealthBridge.CALORIES else held -= HealthBridge.CALORIES
            }
        var asked: Pair<LocalDate, LocalDate>? = null
        var days: Map<LocalDate, Double> = emptyMap()
        var worn: Set<LocalDate>? = null
        var unreadable = false
        var dailyFails = false
        var nights: List<HealthBridge.Sleep> = emptyList()
        var heart: Map<LocalDate, HealthBridge.Heart> = emptyMap()
        var slicesFrom: LocalDate? = null
        var sleepAsked: Pair<LocalDate, LocalDate>? = null

        override fun availability() = available
        override fun granted(): Set<String> = held.toSet()
        override fun offered() = offered
        override fun request(permissions: Set<String>) {
            requests++
            lastAsk = permissions
            held += allows(permissions)
        }
        override fun daily(from: LocalDate, to: LocalDate): Map<LocalDate, Double> {
            asked = from to to
            if (dailyFails) throw SecurityException("no read")
            return days
        }
        override fun recorded(from: LocalDate, to: LocalDate): Set<LocalDate> {
            if (unreadable) throw SecurityException("no read")
            return worn ?: days.keys
        }
        override fun sleep(from: LocalDate, to: LocalDate): List<HealthBridge.Sleep> {
            if (unreadable) throw SecurityException("no read")
            sleepAsked = from to to
            return nights
        }
        override fun heart(from: LocalDate, to: LocalDate, slicesFrom: LocalDate): Map<LocalDate, HealthBridge.Heart> {
            if (unreadable) throw SecurityException("no read")
            this.slicesFrom = slicesFrom
            return heart
        }
    }

    private val today = LocalDate.of(2026, 12, 26)
    private val fake = Fake()
    private val bridge = HealthBridge(fake, { today }, { ZoneId.of("UTC") })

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
    fun `request asks for every type offered, and not again once all is held`() {
        val first = bridge.handle("health.request", JSONObject())
        assertTrue(first.getBoolean("granted"))
        assertEquals(HealthBridge.ALL, first.getString("scope"))
        assertEquals(HealthBridge.CORE_READS.toSet(), fake.lastAsk)
        assertTrue(bridge.handle("health.request", JSONObject()).getBoolean("granted"))
        assertEquals(1, fake.requests)
        fake.held.clear()
        fake.allows = { emptySet() }
        val refused = bridge.handle("health.request", JSONObject())
        assertFalse(refused.getBoolean("granted"))
        assertEquals(HealthBridge.NONE, refused.getString("scope"))
    }

    @Test
    fun `calories alone is partial, and allowing more asks for the whole set again`() {
        fake.granted = true
        val status = bridge.handle("health.status", JSONObject())
        assertTrue(status.getBoolean("granted"))
        assertEquals(HealthBridge.PARTIAL, status.getString("scope"))
        // The owner allows sleep and steps but not the rest: still partial, calories still enough.
        fake.allows = { asked -> asked.filter { it.endsWith("_SLEEP") || it.endsWith("_STEPS") }.toSet() }
        val more = bridge.handle("health.request", JSONObject())
        assertEquals(1, fake.requests)
        assertEquals(HealthBridge.CORE_READS.toSet(), fake.lastAsk)
        assertEquals(HealthBridge.PARTIAL, more.getString("scope"))
        assertEquals(3, fake.held.size)
        fake.days = mapOf(LocalDate.of(2026, 12, 25) to 2480.0)
        assertTrue(bridge.handle("health.daily", range("2026-12-20", "2026-12-26")).getBoolean("ok"))
    }

    @Test
    fun `history says whether the watch's older days can be read`() {
        fake.granted = true
        assertFalse(bridge.handle("health.status", JSONObject()).getBoolean("history"))
        fake.offered = HealthBridge.CORE_READS.toSet() + HealthBridge.HISTORY
        val asked = bridge.handle("health.request", JSONObject())
        assertTrue(HealthBridge.HISTORY in fake.lastAsk)
        assertTrue(asked.getBoolean("history"))
        assertTrue(bridge.handle("health.status", JSONObject()).getBoolean("history"))
        fake.available = Availability.NOT_INSTALLED
        assertFalse(bridge.handle("health.status", JSONObject()).getBoolean("history"))
    }

    @Test
    fun `a year read in the page's chunks is within the bridge's range`() {
        fake.granted = true
        assertTrue(bridge.handle("health.daily", range("2025-12-27", "2026-02-24")).getBoolean("ok"))
        assertTrue(bridge.handle("health.daily", range("2025-12-27", "2026-12-26")).getBoolean("ok"))
    }

    @Test
    fun `a type the phone does not offer never keeps it partial`() {
        fake.offered = setOf(HealthBridge.CALORIES, "android.permission.health.READ_STEPS")
        fake.held += fake.offered
        assertEquals(HealthBridge.ALL, bridge.handle("health.status", JSONObject()).getString("scope"))
    }

    @Test
    fun `other types without calories is no grant for the Food page`() {
        fake.held += "android.permission.health.READ_SLEEP"
        val status = bridge.handle("health.status", JSONObject())
        assertFalse(status.getBoolean("granted"))
        assertEquals(HealthBridge.NONE, status.getString("scope"))
        assertEquals(HealthBridge.NOT_GRANTED, bridge.handle("health.daily", range("2026-12-20", "2026-12-26")).getString("fix"))
    }

    @Test
    fun `the full set holds reads only, every one of them in the manifest`() {
        assertTrue(HealthBridge.ALL_READS.all { it.startsWith("android.permission.health.READ_") })
        assertFalse(HealthBridge.ALL_READS.any { it.endsWith("_IN_BACKGROUND") })
        assertTrue(HealthBridge.HISTORY in HealthBridge.ALL_READS)
        assertTrue(HealthBridge.CALORIES in HealthBridge.CORE_READS)
        val manifest = java.io.File("src/main/AndroidManifest.xml").readText()
        val declared = Regex("android:name=\"(android\\.permission\\.health\\.[A-Z0-9_]+)\"")
            .findAll(manifest).map { it.groupValues[1] }.toSet()
        assertEquals(HealthBridge.ALL_READS, declared)
        assertEquals(51, declared.size)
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

    private fun night(
        id: String,
        start: String,
        end: String,
        offset: ZoneOffset? = null,
        stages: List<HealthBridge.Stage> = emptyList(),
        origin: String = "com.watch.app",
    ) = HealthBridge.Sleep(id, Instant.parse(start), Instant.parse(end), offset, stages, origin)

    @Test
    fun `status and request say which synced types are held`() {
        fake.granted = true
        fake.held += HealthBridge.RESTING_HEART_RATE
        val types = bridge.handle("health.status", JSONObject()).getJSONObject("types")
        assertTrue(types.getBoolean("burned"))
        assertFalse(types.getBoolean("sleep"))
        assertTrue(types.getBoolean("heart"))
        fake.allows = { emptySet() }
        assertTrue(bridge.handle("health.request", JSONObject()).getJSONObject("types").getBoolean("heart"))
        fake.available = Availability.NOT_INSTALLED
        val gone = bridge.handle("health.status", JSONObject()).getJSONObject("types")
        assertFalse(gone.getBoolean("burned") || gone.getBoolean("sleep") || gone.getBoolean("heart"))
    }

    @Test
    fun `sleep sends each session on the night it ended, in the box's shape`() {
        fake.held += HealthBridge.SLEEP
        fake.nights = listOf(
            // Ended 06:30 in Los Angeles on the 25th, which is already the 25th 14:30 in UTC.
            night(
                "a", "2026-12-25T07:00:00Z", "2026-12-25T14:30:00Z", ZoneOffset.ofHours(-8),
                listOf(
                    HealthBridge.Stage(Instant.parse("2026-12-25T07:00:00Z"), Instant.parse("2026-12-25T09:00:00Z"), 4),
                    HealthBridge.Stage(Instant.parse("2026-12-25T09:00:00Z"), Instant.parse("2026-12-25T10:00:00Z"), 5),
                    HealthBridge.Stage(Instant.parse("2026-12-25T10:00:00Z"), Instant.parse("2026-12-25T10:30:00Z"), 99),
                    HealthBridge.Stage(Instant.parse("2026-12-25T11:00:00Z"), Instant.parse("2026-12-25T11:00:00Z"), 6),
                ),
            ),
            // Ended 23:30 on the 19th in Los Angeles, though the 20th in UTC: outside the window.
            night("early", "2026-12-20T00:00:00Z", "2026-12-20T07:30:00Z", ZoneOffset.ofHours(-8)),
            // A nap with no offset is placed by the phone's zone.
            night("nap", "2026-12-26T13:00:00Z", "2026-12-26T13:40:00Z", origin = ""),
        )
        val answer = bridge.handle("health.sleep", range("2026-12-20", "2026-12-26"))
        assertTrue(answer.getBoolean("ok"))
        val sessions = answer.getJSONArray("sessions")
        assertEquals(2, sessions.length())
        val a = sessions.getJSONObject(0)
        assertEquals("a", a.getString("id"))
        assertEquals("2026-12-25", a.getString("night"))
        assertEquals("2026-12-25T07:00:00Z", a.getString("start"))
        assertEquals("com.watch.app", a.getString("source"))
        val stages = a.getJSONArray("stages")
        // The zero-length stage is dropped; a code Health Connect adds later reads as unknown.
        assertEquals(listOf("light", "deep", "unknown"), (0 until stages.length()).map { stages.getJSONObject(it).getString("stage") })
        val nap = sessions.getJSONObject(1)
        assertEquals("2026-12-26", nap.getString("night"))
        assertFalse(nap.has("source"))
        assertEquals(LocalDate.of(2026, 12, 20) to today, fake.sleepAsked)
    }

    @Test
    fun `sleep leaves out what the box would refuse and caps the stages`() {
        fake.held += HealthBridge.SLEEP
        val start = Instant.parse("2026-12-24T22:00:00Z")
        val many = (0 until 400).map { HealthBridge.Stage(start.plusSeconds(it * 60L), start.plusSeconds(it * 60L + 60), 2) }
        fake.nights = listOf(
            night("long", "2026-12-23T00:00:00Z", "2026-12-25T06:00:00Z"),
            night("backwards", "2026-12-25T06:00:00Z", "2026-12-25T05:00:00Z"),
            night("x".repeat(201), "2026-12-24T22:00:00Z", "2026-12-25T06:00:00Z"),
            night(" ", "2026-12-24T22:00:00Z", "2026-12-25T06:00:00Z"),
            night("capped", "2026-12-24T22:00:00Z", "2026-12-25T06:00:00Z", stages = many, origin = "o".repeat(201)),
        )
        val sessions = bridge.handle("health.sleep", range("2026-12-20", "2026-12-26")).getJSONArray("sessions")
        assertEquals(1, sessions.length())
        val capped = sessions.getJSONObject(0)
        assertEquals(HealthBridge.MAX_STAGES, capped.getJSONArray("stages").length())
        assertFalse(capped.has("source"))
    }

    @Test
    fun `sleep and heart are refused without their grant, on a bad range, or unreadable`() {
        fake.granted = true
        assertEquals(HealthBridge.NOT_GRANTED, bridge.handle("health.sleep", range("2026-12-20", "2026-12-26")).getString("fix"))
        assertEquals(HealthBridge.NOT_GRANTED, bridge.handle("health.heart", range("2026-12-20", "2026-12-26")).getString("fix"))
        fake.held += setOf(HealthBridge.SLEEP, HealthBridge.HEART_RATE)
        assertEquals(HealthBridge.BAD_RANGE, bridge.handle("health.sleep", range("2025-01-01", "2026-12-26")).getString("fix"))
        assertEquals(HealthBridge.BAD_RANGE, bridge.handle("health.heart", JSONObject()).getString("fix"))
        assertNull(fake.sleepAsked)
        fake.unreadable = true
        assertEquals(HealthBridge.UNREADABLE, bridge.handle("health.sleep", range("2026-12-20", "2026-12-26")).getString("fix"))
        assertEquals(HealthBridge.UNREADABLE, bridge.handle("health.heart", range("2026-12-20", "2026-12-26")).getString("fix"))
    }

    @Test
    fun `heart sends each day with readings, rounded, and leaves out a day with none`() {
        fake.held += HealthBridge.HEART_RATE
        fake.heart = mapOf(
            LocalDate.of(2026, 12, 25) to HealthBridge.Heart(57.46, 48.0, 71.0, 152.0),
            LocalDate.of(2026, 12, 24) to HealthBridge.Heart(null, 50.0, null, 300.0),
            LocalDate.of(2026, 12, 23) to HealthBridge.Heart(null, null, null, null),
            LocalDate.of(2026, 12, 22) to HealthBridge.Heart(Double.NaN, 5.0, null, null),
            LocalDate.of(2026, 11, 1) to HealthBridge.Heart(60.0, null, null, null),
        )
        val days = bridge.handle("health.heart", range("2026-12-20", "2026-12-26")).getJSONArray("days")
        assertEquals(2, days.length())
        val first = days.getJSONObject(0)
        assertEquals("2026-12-24", first.getString("date"))
        assertEquals(50.0, first.getDouble("min"), 0.0)
        // A figure no heart beats at is dropped on its own, the day's others kept.
        assertFalse(first.has("max") || first.has("resting"))
        val second = days.getJSONObject(1)
        assertEquals(57.5, second.getDouble("resting"), 0.0)
        assertEquals(152.0, second.getDouble("max"), 0.0)
    }

    @Test
    fun `a routine heart read asks for the recent days' minutes, and all of them only when the page says`() {
        fake.held += HealthBridge.HEART_RATE
        assertTrue(bridge.handle("health.status", JSONObject()).getBoolean("minutes"))
        bridge.handle("health.heart", range("2026-11-27", "2026-12-26"))
        assertEquals(LocalDate.of(2026, 12, 24), fake.slicesFrom)
        bridge.handle("health.heart", range("2026-10-01", "2026-10-07").put("minutes", "all"))
        assertEquals(LocalDate.of(2026, 10, 1), fake.slicesFrom)
        // An older chunk asked for routinely starts its minutes after it ends: it reads none.
        bridge.handle("health.heart", range("2026-10-01", "2026-10-07"))
        assertEquals(LocalDate.of(2026, 12, 24), fake.slicesFrom)
    }

    @Test
    fun `heart sends a day's slices in order, once each, and only when they were read`() {
        fake.held += HealthBridge.HEART_RATE
        val t = java.time.Instant.parse("2026-12-25T03:00:00Z")
        fake.heart = mapOf(
            LocalDate.of(2026, 12, 25) to HealthBridge.Heart(
                null, 48.0, 60.0, 90.0,
                samples = listOf(
                    HealthBridge.Sample(t.plusSeconds(300), 52.6),
                    HealthBridge.Sample(t, 55.0),
                    HealthBridge.Sample(t, 99.0),
                    HealthBridge.Sample(t.plusSeconds(600), 400.0),
                ),
            ),
            LocalDate.of(2026, 12, 24) to HealthBridge.Heart(null, 50.0, 60.0, 80.0),
            // Slices alone still make a day; read and empty, with no figures, does not.
            LocalDate.of(2026, 12, 23) to HealthBridge.Heart(
                null, null, null, null, samples = listOf(HealthBridge.Sample(t.minusSeconds(172_800), 61.0)),
            ),
            LocalDate.of(2026, 12, 22) to HealthBridge.Heart(null, null, null, null, samples = emptyList()),
        )
        val days = bridge.handle("health.heart", range("2026-12-20", "2026-12-26")).getJSONArray("days")
        assertEquals(listOf("2026-12-23", "2026-12-24", "2026-12-25"), (0 until days.length()).map { days.getJSONObject(it).getString("date") })
        assertFalse(days.getJSONObject(1).has("samples"))
        val samples = days.getJSONObject(2).getJSONArray("samples")
        assertEquals(2, samples.length())
        assertEquals(t.epochSecond, samples.getJSONArray(0).getLong(0))
        assertEquals(55L, samples.getJSONArray(0).getLong(1))
        assertEquals(53L, samples.getJSONArray(1).getLong(1))
    }

    @Test
    fun `an unknown call is named so`() {
        assertEquals(HealthBridge.UNKNOWN, bridge.handle("health.write", JSONObject()).getString("fix"))
    }

    @Test
    fun `the bridge advertises it beside the watch`() {
        assertTrue(HealthBridge.CAPABILITY in NativeBridge.CAPABILITIES)
    }

    private val watch = "com.google.android.apps.fitness"
    private val dec26 = LocalDate.of(2026, 12, 26)
    private val dec27 = LocalDate.of(2026, 12, 27)
    private val at1608 = LocalDateTime.of(2026, 12, 27, 16, 8)

    private fun burn(origin: String, start: String, end: String, kcal: Double) =
        HealthBridge.Burn(origin, Instant.parse(start), Instant.parse(end), kcal)

    @Test
    fun `today is read to now and the days before it whole`() {
        val spans = HealthBridge.spans(LocalDate.of(2026, 11, 28), dec27, at1608)
        assertEquals(LocalDate.of(2026, 11, 28) to dec26, spans.days)
        assertEquals(dec27.atStartOfDay() to at1608, spans.today)
    }

    @Test
    fun `a span of past days has no today, and a span of today alone no past days`() {
        val past = HealthBridge.spans(LocalDate.of(2026, 10, 1), LocalDate.of(2026, 11, 29), at1608)
        assertEquals(LocalDate.of(2026, 10, 1) to LocalDate.of(2026, 11, 29), past.days)
        assertNull(past.today)
        val todayOnly = HealthBridge.spans(dec27, dec27, at1608)
        assertNull(todayOnly.days)
        assertEquals(dec27.atStartOfDay() to at1608, todayOnly.today)
    }

    @Test
    fun `tomorrow is never asked, being padding alone`() {
        val spans = HealthBridge.spans(dec26, dec27.plusDays(1), at1608)
        assertEquals(dec26 to dec26, spans.days)
        assertEquals(dec27.atStartOfDay() to at1608, spans.today)
        val ahead = HealthBridge.spans(dec27.plusDays(1), dec27.plusDays(1), at1608)
        assertNull(ahead.days)
        assertNull(ahead.today)
    }

    @Test
    fun `at midnight the new day has nothing to read and yesterday is whole`() {
        // A read that began on the 26th and is cut after midnight: one now decides both requests.
        val spans = HealthBridge.spans(dec26, dec27, dec27.atStartOfDay())
        assertEquals(dec26 to dec26, spans.days)
        assertNull(spans.today)
        val justAfter = HealthBridge.spans(dec26, dec27, dec27.atStartOfDay().plusSeconds(1))
        assertEquals(dec26 to dec26, justAfter.days)
        assertEquals(dec27.atStartOfDay() to dec27.atStartOfDay().plusSeconds(1), justAfter.today)
    }

    @Test
    fun `each origin's records so far count by their time inside the span`() {
        val start = Instant.parse("2026-12-27T06:00:00Z")
        val end = Instant.parse("2026-12-27T22:08:00Z")
        val records = listOf(
            // From 22:00 the night before to 02:00: half of it is today.
            burn(watch, "2026-12-27T04:00:00Z", "2026-12-27T08:00:00Z", 100.0),
            burn(watch, "2026-12-27T08:00:00Z", "2026-12-27T22:00:00Z", 1855.0),
            burn("com.fitbit.FitbitMobile", "2026-12-27T12:00:00Z", "2026-12-27T12:00:00Z", 30.0),
            burn(watch, "2026-12-27T13:00:00Z", "2026-12-27T14:00:00Z", Double.NaN),
            burn(watch, "2026-12-28T01:00:00Z", "2026-12-28T02:00:00Z", 70.0),
        )
        val kcal = HealthBridge.originKcal(records, start, end)
        assertEquals(1905.0, kcal.getValue(watch), 1e-9)
        assertEquals(30.0, kcal.getValue("com.fitbit.FitbitMobile"), 1e-9)
        assertEquals(2, kcal.size)
    }

    @Test
    fun `a series type's resolution is the gap between its samples, not its records`() {
        val t0 = Instant.parse("2026-12-27T12:00:00Z")
        // Two one-minute records of a sample every 5 s, the second a minute after the first.
        val records = listOf(0L, 60L).map { m ->
            HealthBridge.Probed(watch, t0.plusSeconds(m), t0.plusSeconds(m + 60), (0L until 60L step 5).map { t0.plusSeconds(m + it) })
        }
        val r = HealthBridge.resolution(records)
        assertEquals(2, r.records)
        assertEquals(24, r.points)
        assertEquals(5L, r.gapMin)
        assertEquals(5L, r.gapMedian)
        assertEquals(5L, r.gapP90)
        assertEquals(60L, r.spanMedian)
        assertEquals(mapOf(watch to 2), r.origins)
    }

    @Test
    fun `an interval type's resolution is the gap between its main app's record starts, in time order`() {
        val t0 = Instant.parse("2026-12-27T12:00:00Z")
        val records = listOf(600L, 0L, 60L, 120L).map { HealthBridge.Probed("com.fitbit.FitbitMobile", t0.plusSeconds(it), t0.plusSeconds(it + 60)) } +
            HealthBridge.Probed(watch, t0.plusSeconds(180), t0.plusSeconds(180))
        val r = HealthBridge.resolution(records)
        // The gaps are Fitbit's alone (starts 0, 60, 120, 600): the watch's record at 180 is another app's.
        assertEquals(4, r.points)
        assertEquals(60L, r.gapMin)
        assertEquals(60L, r.gapMedian)
        assertEquals(480L, r.gapP90)
        assertEquals(60L, r.spanMedian)
        assertEquals(mapOf("com.fitbit.FitbitMobile" to 4, watch to 1), r.origins)
    }

    @Test
    fun `a type with no records has no gaps to report`() {
        val r = HealthBridge.resolution(emptyList())
        assertEquals(0, r.records)
        assertEquals(0, r.points)
        assertNull(r.gapMin)
        assertNull(r.gapMedian)
        assertNull(r.spanMedian)
        assertTrue(r.origins.isEmpty())
    }

    @Test
    fun `an origin's Trail name carries no dot for the box's host scrub to take`() {
        assertEquals("o:com:google:android:apps:fitness", HealthBridge.originKey(watch))
    }

    @Test
    fun `a daily read that fails answers UNREADABLE`() {
        fake.granted = true
        fake.dailyFails = true
        val answer = bridge.handle("health.daily", range("2026-12-20", "2026-12-26"))
        assertFalse(answer.getBoolean("ok"))
        assertEquals(HealthBridge.UNREADABLE, answer.getString("fix"))
    }
}
