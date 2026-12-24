package com.jbrain.watch

import com.jbrain.watch.SelfUpdate.Offered
import com.jbrain.watch.SelfUpdate.Shown
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SelfUpdateTest {
    @Test
    fun `asks at most once a day, and at once after the clock went back`() {
        val day = SelfUpdate.EVERY_MS
        assertTrue(SelfUpdate.due(0, System.currentTimeMillis()))
        assertFalse(SelfUpdate.due(10 * day, 10 * day + day - 1))
        assertTrue(SelfUpdate.due(10 * day, 11 * day))
        assertTrue(SelfUpdate.due(10 * day, 9 * day))
    }

    @Test
    fun `points at a button the phone's Settings, Devices really has`() {
        // A contract with the box's page (frontend DevicesSettings.tsx), which the app opens on it.
        val page = java.io.File("../../frontend/src/screens/DevicesSettings.tsx").readText()
        assertTrue(page.contains(Regex(">[^<]*Update the watch\\s*<")))
    }

    @Test
    fun `waits a day only once the box has said there is nothing new`() {
        assertTrue(SelfUpdate.settled(200, Shown.None))
        // A watch the box will not answer yet (not let in) asks again at the next opening.
        assertFalse(SelfUpdate.settled(403, Shown.None))
        assertFalse(SelfUpdate.settled(200, Shown.Ready(Offered(2, 1))))
    }

    @Test
    fun `reads only a build the box really offers`() {
        assertEquals(Offered(42, 9_000_000), SelfUpdate.offered(200, """{"version": 42, "size": 9000000}"""))
        assertNull(SelfUpdate.offered(200, "null"))
        assertNull(SelfUpdate.offered(403, """{"version": 42, "size": 9}"""))
        assertNull(SelfUpdate.offered(200, """{"version": 42, "size": ${SelfUpdate.MAX_BYTES + 1}}"""))
        assertNull(SelfUpdate.offered(200, """{"version": 0, "size": 9}"""))
        assertNull(SelfUpdate.offered(200, "<html>"))
    }

    @Test
    fun `installs a newer build itself only with the right, and otherwise points at the phone`() {
        val build = Offered(42, 9)
        assertEquals(Shown.Ready(build), SelfUpdate.next(build, 41, canInstall = true))
        assertEquals(Shown.FromPhone(42), SelfUpdate.next(build, 41, canInstall = false))
        assertEquals(Shown.None, SelfUpdate.next(build, 42, canInstall = true))
        assertEquals(Shown.None, SelfUpdate.next(build, 50, canInstall = false))
        assertEquals(Shown.None, SelfUpdate.next(null, 1, canInstall = true))
    }

    @Test
    fun `says what to do, and taps only where a tap installs`() {
        assertNull(SelfUpdate.line(Shown.None))
        assertEquals(true, SelfUpdate.line(Shown.Ready(Offered(2, 1)))?.second)
        assertEquals(false, SelfUpdate.line(Shown.FromPhone(2))?.second)
        assertTrue(SelfUpdate.line(Shown.FromPhone(2))!!.first.contains("Settings → Devices → Update the watch"))
        assertEquals(false, SelfUpdate.line(Shown.Getting)?.second)
        assertEquals(true, SelfUpdate.line(Shown.Failed)?.second)
    }

    @Test
    fun `asks the box for its own build over the owner site`() {
        val head = SelfUpdate.request().decodeToString()
        assertTrue(head.startsWith("GET /api/owner-devices/app/jbrain-watch.apk HTTP/1.1\r\n"))
        assertTrue(head.contains("\r\nHost: owner.jbrain.home.arpa\r\n"))
        assertTrue(head.endsWith("\r\n\r\n"))
    }

    @Test
    fun `the charger installs a newer build by itself, but not one held or mid-talk`() {
        val build = Offered(42, 9)
        assertTrue(SelfUpdate.quietly(Shown.Ready(build), talking = false))
        assertFalse(SelfUpdate.quietly(Shown.Ready(build.copy(held = true)), talking = false))
        assertFalse(SelfUpdate.quietly(Shown.Ready(build), talking = true))
        assertFalse(SelfUpdate.quietly(Shown.FromPhone(42), talking = false))
        assertFalse(SelfUpdate.quietly(Shown.None, talking = false))
    }

    @Test
    fun `reads the box's hold`() {
        assertEquals(Offered(42, 9, held = true), SelfUpdate.offered(200, """{"version": 42, "size": 9, "held": true}"""))
    }

    @Test
    fun `tells the box which version asks`() {
        assertEquals("/api/owner-devices/app/watch?have=163", SelfUpdate.offeredPath(163))
    }
}
