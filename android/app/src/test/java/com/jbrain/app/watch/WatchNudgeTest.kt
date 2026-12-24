package com.jbrain.app.watch

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class WatchNudgeTest {
    @Test
    fun `a new build tells the watch at once, and an old one again only after a while`() {
        val again = WatchNudge.AGAIN_MS
        assertTrue("never sent", WatchNudge.due(0, 0, 181, 10 * again))
        assertTrue("a new build", WatchNudge.due(180, 10 * again, 181, 10 * again + 1))
        assertFalse(WatchNudge.due(181, 10 * again, 181, 10 * again + again - 1))
        assertTrue(WatchNudge.due(181, 10 * again, 181, 11 * again))
        assertTrue("a clock set back", WatchNudge.due(181, 10 * again, 181, 9 * again))
    }
}
