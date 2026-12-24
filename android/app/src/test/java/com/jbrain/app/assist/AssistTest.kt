package com.jbrain.app.assist

import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import com.jbrain.app.MainActivity
import com.jbrain.app.PageBridge
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35])
class AssistTest {
    private var now = 1_000L

    @After
    fun reset() {
        AssistShot.clear()
        AssistShot.clock = android.os.SystemClock::elapsedRealtime
    }

    private fun ticking() {
        AssistShot.clock = { now }
    }

    @Test
    fun `a held shot is served as a JPEG nobody caches`() {
        ticking()
        AssistShot.hold(byteArrayOf(1, 2, 3))
        val r = AssistShot.response()
        assertEquals(200, r.statusCode)
        assertEquals("image/jpeg", r.mimeType)
        assertEquals("no-store", r.responseHeaders["Cache-Control"])
        assertArrayEquals(byteArrayOf(1, 2, 3), r.data.readBytes())
    }

    @Test
    fun `no shot is a 404`() {
        assertEquals(404, AssistShot.response().statusCode)
    }

    @Test
    fun `a shot lapses after five minutes, and clearing drops it at once`() {
        ticking()
        AssistShot.hold(byteArrayOf(9))
        now += 5 * 60_000L
        assertArrayEquals(byteArrayOf(9), AssistShot.take())
        now += 1
        assertNull(AssistShot.take())
        AssistShot.hold(byteArrayOf(9))
        AssistShot.clear()
        assertNull(AssistShot.take())
    }

    @Test
    fun `a full screen is shrunk to 1600 on its long side`() {
        AssistShot.hold(Bitmap.createBitmap(1080, 2400, Bitmap.Config.ARGB_8888))
        val bytes = AssistShot.take()!!
        val size = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, size)
        assertEquals("image/jpeg", size.outMimeType)
        assertEquals(1600, size.outHeight)
        assertEquals(720, size.outWidth)
    }

    @Test
    fun `the sheet can open a chat and nothing else`() {
        val id = "0b9c5a52-3f8e-4c1e-9d2a-6f1e2b3c4d5e"
        assertEquals("chat:$id", PageBridge.assistTarget(id))
        assertNull(PageBridge.assistTarget(""))
        assertNull(PageBridge.assistTarget("$id\nscreen:ops"))
        assertNull(PageBridge.assistTarget("x|screen:ops"))
        assertNull(PageBridge.assistTarget(id.uppercase()))
    }

    @Test
    fun `a phone that can't show the page hands the sheet to the app`() {
        Robolectric.buildActivity(AssistActivity::class.java).setup().use { c ->
            val sheet = c.get()
            assertTrue(sheet.isFinishing)
            val next: Intent = shadowOf(sheet).nextStartedActivity
            assertEquals(MainActivity::class.java.name, next.component?.className)
        }
    }
}
