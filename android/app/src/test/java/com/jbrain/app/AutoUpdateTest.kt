package com.jbrain.app

import com.jbrain.app.AutoUpdate.Next
import com.jbrain.app.AutoUpdate.Offered
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AutoUpdateTest {
    private val build = Offered(150, 15_000_000, held = false)

    private fun next(
        offered: Offered? = build,
        installed: Int = 140,
        asked: Int = 0,
        canInstall: Boolean = true,
        showing: Boolean = false,
        tapped: Boolean = false,
    ) = AutoUpdate.next(offered, installed, asked, canInstall, showing, tapped)

    @Test
    fun `reads the box's offer, and its hold`() {
        assertEquals(build, AutoUpdate.offered(200, """{"version": 150, "size": 15000000}"""))
        assertEquals(build.copy(held = true), AutoUpdate.offered(200, """{"version": 150, "size": 15000000, "held": true}"""))
        assertNull(AutoUpdate.offered(200, "null"))
        assertNull(AutoUpdate.offered(401, """{"version": 150, "size": 15000000}"""))
        assertNull(AutoUpdate.offered(200, """{"version": 150, "size": 0}"""))
        assertNull(AutoUpdate.offered(200, """{"version": 150, "size": ${AutoUpdate.MAX_BYTES + 1}}"""))
        assertNull(AutoUpdate.offered(200, "<html>"))
    }

    @Test
    fun `installs a newer build with the app off the screen`() {
        assertEquals(Next.INSTALL, next())
    }

    @Test
    fun `leaves the build it has, and an older one`() {
        assertEquals(Next.NOTHING, next(installed = 150))
        assertEquals(Next.NOTHING, next(installed = 151))
        assertEquals(Next.NOTHING, next(offered = null))
    }

    @Test
    fun `never while the owner holds updates, or the app is on screen`() {
        assertEquals(Next.HELD, next(offered = build.copy(held = true)))
        assertEquals(Next.ON_SCREEN, next(showing = true))
        assertEquals(Next.NO_RIGHT, next(canInstall = false))
    }

    @Test
    fun `a version Android wanted a tap for is left to the owner, a newer one is tried again`() {
        assertEquals(Next.ASKED, next(asked = 150))
        assertEquals(Next.INSTALL, next(asked = 149))
    }

    @Test
    fun `asks at most once a minute, and at once after the clock went back`() {
        val every = AutoUpdate.EVERY_MS
        assertTrue(AutoUpdate.due(0, System.currentTimeMillis()))
        assertFalse(AutoUpdate.due(10 * every, 11 * every - 1))
        assertTrue(AutoUpdate.due(10 * every, 11 * every))
        assertTrue(AutoUpdate.due(10 * every, 9 * every))
    }

    @Test
    fun `leaves a build the owner's own tap is fetching`() {
        assertEquals(Next.ASKED, next(tapped = true))
    }

    @Test
    fun `an answer that waits on the owner leaving is not the last look`() {
        // Ops → Update from inside the app: the stream's look finds it on screen, and the leaving
        // that follows within the minute must still look.
        assertFalse(AutoUpdate.settled(Next.ON_SCREEN))
        for (done in listOf(Next.NOTHING, Next.HELD, Next.ASKED, Next.NO_RIGHT, Next.INSTALL)) assertTrue(AutoUpdate.settled(done))
    }

    @Test
    fun `a build that would not install waits half an hour, not the next cue`() {
        val wait = AutoUpdate.AFTER_FAILING_MS
        assertFalse(AutoUpdate.failedLately(0, System.currentTimeMillis()))
        assertTrue(AutoUpdate.failedLately(10 * wait, 10 * wait + wait - 1))
        assertFalse(AutoUpdate.failedLately(10 * wait, 11 * wait))
    }
}
