package com.jbrain.app.homewidget

import java.time.ZoneId
import java.time.ZonedDateTime
import java.util.Locale
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class HomeWidgetsTest {
    private val id = "6f1c1f9e-0000-4000-8000-0000000000bb"
    private val zone = ZoneId.of("America/New_York")

    private fun ms(text: String) = ZonedDateTime.parse(text).toInstant().toEpochMilli()

    @Test
    fun `the picker lists the library and drops an id that would bend the path`() {
        val reply = """{"items":[
            {"id":"$id","title":"Harry Potter countdown","topic":"TV","has_preview":true},
            {"id":"../../owner-devices","title":"Sneaky","topic":"","has_preview":false},
            {"id":"6f1c1f9e-0000-4000-8000-0000000000cc","title":"","topic":"","has_preview":false}
        ]}"""
        val items = HomeWidgets.items(reply)
        assertEquals(listOf(id, "6f1c1f9e-0000-4000-8000-0000000000cc"), items.map { it.id })
        assertEquals("Harry Potter countdown", items[0].title)
        assertEquals("Untitled widget", items[1].title)
        assertEquals(emptyList<HomeWidgets.Item>(), HomeWidgets.items("<html>"))
    }

    @Test
    fun `a picture with its time and an error, or without a picture at all`() {
        val reply = """{"id":"$id","title":"HP","preview_at":"2026-12-29T15:49:00+00:00","png":"QUJD","error":"the code failed"}"""
        val p = HomeWidgets.picture(reply) { it.toByteArray() }!!
        assertEquals("HP", p.title)
        assertEquals(ms("2026-12-29T15:49:00Z"), p.drawnAtMs)
        assertArrayEquals("QUJD".toByteArray(), p.png)
        assertEquals("the code failed", p.error)
        val bare = HomeWidgets.picture("""{"id":"$id","title":"HP","preview_at":null,"png":null,"error":null}""")!!
        assertNull(bare.png)
        assertNull(bare.drawnAtMs)
        assertNull(bare.error)
        assertNull(HomeWidgets.picture("not json"))
    }

    @Test
    fun `the footer says when the picture was drawn, with the day once it is not today`() {
        val now = ms("2026-12-29T16:00:00-05:00")
        assertEquals("HP · 10:49 AM", HomeWidgets.footer("HP", ms("2026-12-29T10:49:00-05:00"), now, zone, Locale.US).replace('\u202F', ' '))
        assertEquals("HP · Dec 28, 9:05 PM", HomeWidgets.footer("HP", ms("2026-12-28T21:05:00-05:00"), now, zone, Locale.US).replace('\u202F', ' '))
        assertEquals("HP · Dec 30, 2025", HomeWidgets.footer("HP", ms("2025-12-30T09:00:00-05:00"), now, zone, Locale.US))
        assertEquals("HP", HomeWidgets.footer("HP", null, now, zone, Locale.US))
    }

    @Test
    fun `the store keeps the pick and the last picture, and a new pick drops the old picture`() {
        val store = HomeWidgetStore(RuntimeEnvironment.getApplication())
        assertNull(store.shown(7))
        store.pick(7, HomeWidgets.Item(id, "HP", "TV"))
        store.drew(7, HomeWidgets.Picture("HP countdown", 1_000L, byteArrayOf(1, 2, 3), null))
        assertEquals(HomeWidgetStore.Shown(id, "HP countdown", 1_000L), store.shown(7))
        assertArrayEquals(byteArrayOf(1, 2, 3), store.png(7))
        // The same pick again keeps what it drew.
        store.pick(7, HomeWidgets.Item(id, "HP", "TV"))
        assertArrayEquals(byteArrayOf(1, 2, 3), store.png(7))
        val other = "6f1c1f9e-0000-4000-8000-0000000000cc"
        store.pick(7, HomeWidgets.Item(other, "ISS", ""))
        assertEquals(HomeWidgetStore.Shown(other, "ISS", null), store.shown(7))
        assertNull(store.png(7))
        store.forget(7)
        assertNull(store.shown(7))
    }

    @Test
    fun `only the library's own 404 forgets the pick`() {
        assertTrue(HomeWidgets.removed(404, """{"detail":"no such library widget"}"""))
        assertFalse(HomeWidgets.removed(404, """{"detail":"Not Found"}"""))
        assertFalse(HomeWidgets.removed(500, "no such library widget"))
    }
}
