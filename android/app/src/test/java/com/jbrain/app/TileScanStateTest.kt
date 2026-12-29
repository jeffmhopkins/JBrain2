package com.jbrain.app

import android.Manifest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class TileScanStateTest {
    private val app = RuntimeEnvironment.getApplication()

    private fun why() = TileScan.state(app).let { if (it.isNull("why")) null else it.getString("why") }

    @Test
    fun `the switch is on by default but says it needs Nearby devices until given leave`() {
        assertTrue(TileScan.wanted(app))
        assertFalse(TileScan.state(app).getBoolean("on"))
        assertEquals("nearby", why())
    }

    @Test
    fun `turned off it is simply off, with nothing to fix`() {
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_SCAN)
        TileScan.want(app, false)
        assertFalse(TileScan.state(app).getBoolean("on"))
        assertEquals(null, why())
    }

    @Test
    fun `on with leave given still says why it can't hear on a phone the box hasn't let in`() {
        shadowOf(app).grantPermissions(Manifest.permission.BLUETOOTH_SCAN)
        TileScan.want(app, true)
        assertTrue(TileScan.state(app).getBoolean("on"))
        assertEquals("location", why())
    }
}
