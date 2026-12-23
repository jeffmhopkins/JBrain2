package com.jbrain.app.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BoxAnswersTest {
    @Test
    fun `reads the watch build the box offers, or none`() {
        assertEquals(BoxAnswers.Offered(9, 4_000_000), BoxAnswers.offered("""{"version": 9, "size": 4000000}"""))
        listOf("null", "", "{}", """{"version": 0, "size": 1}""", """{"version": 9}""", "[1]")
            .forEach { assertNull(it, BoxAnswers.offered(it)) }
    }

    @Test
    fun `takes the code only when the box handed it back`() {
        assertEquals("{\"v\":1}", BoxAnswers.qrText("""{"expires_at": "x", "qr_svg": "<svg/>", "qr_text": "{\"v\":1}"}"""))
        assertNull(BoxAnswers.qrText("""{"expires_at": "x"}"""))
        assertNull(BoxAnswers.qrText("""{"qr_text": "${"a".repeat(9000)}"}"""))
        assertNull(BoxAnswers.qrText("not json"))
    }

    private val list = """[
        {"id": "phone", "label": "Pixel", "words": ["a","b","c","d","e","f"], "confirmed": true, "revoked": false, "lapsed": false, "last_seen_at": "2026-12-23T10:00:00.250+00:00", "confirmed_at": "2026-12-23T09:00:00Z"},
        {"id": "watch", "label": "Pixel Watch 3", "words": ["amber","lantern","otter","quiet","seven","harbor"], "confirmed": false, "revoked": false, "lapsed": false, "last_seen_at": null},
        {"id": "gone", "label": "Old", "words": [], "confirmed": false, "revoked": true, "lapsed": false, "last_seen_at": null},
        {"label": "no id"}
    ]"""

    @Test
    fun `reads Settings, Devices's list`() {
        val devices = BoxAnswers.devices(list)
        assertEquals(listOf("phone", "watch", "gone"), devices.map { it.id })
        assertTrue(devices[0].heardSinceConfirmed)
        assertEquals(false, devices[1].heardSinceConfirmed)
        assertEquals(listOf("amber", "lantern", "otter", "quiet", "seven", "harbor"), devices[1].words)
        assertEquals(emptyList<BoxAnswers.Device>(), BoxAnswers.devices("{}"))
    }

    @Test
    fun `the watch that joined is the one new device waiting`() {
        val devices = BoxAnswers.devices(list)
        assertEquals("watch", BoxAnswers.joined(devices, setOf("phone"))?.id)
        // Already there before the code went out: not this watch.
        assertNull(BoxAnswers.joined(devices, setOf("phone", "watch")))
        // Two new at once: neither is surely this watch.
        val two = devices + devices[1].copy(id = "other")
        assertNull(BoxAnswers.joined(two, setOf("phone")))
        assertNull(BoxAnswers.joined(listOf(devices[1].copy(lapsed = true)), emptySet()))
        assertNull(BoxAnswers.joined(listOf(devices[1].copy(confirmed = true)), emptySet()))
    }

    @Test
    fun `the hello counts only a request after the owner let the watch in`() {
        val watch = BoxAnswers.devices(list)[1]
        val confirmed = java.time.Instant.parse("2026-12-23T10:00:00Z")
        // Stamped while it waited: the box had it, but not as a watch let in.
        assertEquals(false, watch.copy(seenAt = confirmed.minusSeconds(1), confirmedAt = confirmed).heardSinceConfirmed)
        assertEquals(false, watch.copy(seenAt = confirmed, confirmedAt = confirmed).heardSinceConfirmed)
        assertEquals(false, watch.copy(seenAt = confirmed, confirmedAt = null).heardSinceConfirmed)
        assertTrue(watch.copy(seenAt = confirmed.plusMillis(1), confirmedAt = confirmed).heardSinceConfirmed)
        assertNull(BoxAnswers.devices("""[{"id": "w", "last_seen_at": "yesterday", "confirmed_at": null}]""")[0].seenAt)
    }

    @Test
    fun `the paths are the box's`() {
        assertEquals("/api/owner-devices/watch/confirm", BoxAnswers.confirm("watch"))
        assertEquals("/api/owner-devices/app/jbrain-watch.apk", BoxAnswers.APK)
    }
}
