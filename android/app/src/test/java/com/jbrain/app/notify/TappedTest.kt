package com.jbrain.app.notify

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TappedTest {
    @Test
    fun `passes on only the targets the box mints`() {
        val chat = "chat:0b8f4a2e-1c3d-4e5f-8a9b-0c1d2e3f4a5b"
        for (good in listOf(chat, "task:radio-1", "camera:a1b2c3d4e5f6", "camera:a1b2c3d4e5f6:${chat.drop(5)}", "screen:alarms")) {
            assertTrue(good, Tapped.allowed(good))
        }
        for (bad in listOf("javascript:alert(1)", "screen:settings", "$chat\"", "chat:x", "", "task:a/b", "camera:A1B2C3D4E5F6")) {
            assertFalse(bad, Tapped.allowed(bad))
        }
    }

    @Test
    fun `a held target is taken once, and only an allowed one is held`() {
        Tapped.hold("screen:alarms")
        assertEquals("screen:alarms", Tapped.take())
        assertNull(Tapped.take())
        Tapped.hold("javascript:alert(1)")
        assertNull(Tapped.take())
    }
}
