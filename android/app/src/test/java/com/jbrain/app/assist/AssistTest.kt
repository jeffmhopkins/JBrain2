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
        AssistShot.sheets = 0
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
    fun `a missing shot says why, and a shot that came clears the reason`() {
        ticking()
        AssistShot.miss("off")
        assertEquals("off", AssistShot.response().responseHeaders[AssistShot.REASON])
        AssistShot.clear()
        assertEquals("late", AssistShot.response().responseHeaders[AssistShot.REASON])
        AssistShot.hold(byteArrayOf(9))
        AssistShot.miss("late")
        assertEquals(200, AssistShot.response().statusCode)
    }

    @Test
    fun `the service worker is answered only while a sheet is open`() {
        ticking()
        AssistShot.hold(byteArrayOf(4))
        assertEquals(404, AssistShot.forWorker().statusCode)
        assertNull(AssistShot.forWorker().responseHeaders[AssistShot.REASON])
        AssistShot.sheets = 1
        assertEquals(200, AssistShot.forWorker().statusCode)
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
    fun `a sheet closing late leaves the next hold's shot alone`() {
        AssistShot.hold(byteArrayOf(1))
        val first = AssistShot.generation
        // The next hold: its session clears, then holds its own.
        AssistShot.clear()
        AssistShot.hold(byteArrayOf(2))
        AssistShot.clear(first)
        assertArrayEquals(byteArrayOf(2), AssistShot.take())
        AssistShot.clear(AssistShot.generation)
        assertNull(AssistShot.take())
    }

    @Test
    fun `a sheet open ahead of its shot waits for it, and owns the shot that comes`() {
        val main = android.os.Handler(android.os.Looper.getMainLooper())
        AssistShot.clear()
        val mine = AssistShot.generation
        AssistShot.expect()
        var drawn = 0
        AssistShot.afterShot(main, 4_000) { drawn++ }
        shadowOf(android.os.Looper.getMainLooper()).idle()
        assertEquals(0, drawn)
        AssistShot.hold(byteArrayOf(5))
        shadowOf(android.os.Looper.getMainLooper()).idle()
        assertEquals(1, drawn)
        // The sheet's own close still clears it: the shot came after it opened, not with a new hold.
        AssistShot.clear(mine)
        assertNull(AssistShot.take())
    }

    @Test
    fun `a sheet waiting on a shot that never comes draws after its wait, once`() {
        val main = android.os.Handler(android.os.Looper.getMainLooper())
        AssistShot.clear()
        AssistShot.expect()
        var drawn = 0
        AssistShot.afterShot(main, 4_000) { drawn++ }
        shadowOf(android.os.Looper.getMainLooper()).idleFor(java.time.Duration.ofSeconds(5))
        assertEquals(1, drawn)
        AssistShot.settle()
        shadowOf(android.os.Looper.getMainLooper()).idle()
        assertEquals(1, drawn)
    }

    @Test
    fun `a sheet closed while it waits keeps no late shot, and draws nothing on the close`() {
        val main = android.os.Handler(android.os.Looper.getMainLooper())
        AssistShot.clear()
        val mine = AssistShot.generation
        AssistShot.expect()
        var drawn = 0
        AssistShot.afterShot(main, 4_000) { drawn++ }
        AssistShot.clear(mine)
        shadowOf(android.os.Looper.getMainLooper()).idle()
        assertEquals(0, drawn)
        assertEquals(false, AssistShot.expecting)
    }

    @Test
    fun `with the screenshot switch off, a hold can't take the screen itself`() {
        assertEquals(false, AssistScreen.on)
        assertEquals(false, AssistScreen.take { _, _ -> })
    }

    @Test
    fun `a picked quote goes to its own sheet only, and a new hold drops it`() {
        AssistShot.clear()
        AssistQuote.pick("free-return trajectory", "Chrome")
        val served = AssistQuote.response()
        assertEquals(200, served.statusCode)
        val json = org.json.JSONObject(served.data.bufferedReader().readText())
        assertEquals("free-return trajectory", json.getString("text"))
        assertEquals("Chrome", json.getString("from"))
        assertEquals("picked", json.getString("kind"))
        AssistShot.clear()
        assertEquals(404, AssistQuote.response().statusCode)
    }

    @Test
    fun `something copied long ago is not offered`() {
        AssistShot.clear()
        AssistQuote.clear()
        val context = androidx.test.core.app.ApplicationProvider.getApplicationContext<android.content.Context>()
        val clipboard = context.getSystemService(android.content.ClipboardManager::class.java)
        clipboard.setPrimaryClip(android.content.ClipData.newPlainText("x", "old words"))
        val later = clipboard.primaryClip!!.description.timestamp + 10 * 60_000L
        assertEquals(false, AssistQuote.offerCopied(context, now = later))
        assertEquals(404, AssistQuote.response().statusCode)
    }

    @Test
    fun `only the sheet's page gets the shot`() {
        AssistShot.hold(byteArrayOf(1))
        assertEquals(404, AssistShot.missing().statusCode)
    }

    @Test
    fun `a full screen is kept whole, and a bigger one shrunk to 2560 on its long side`() {
        AssistShot.hold(Bitmap.createBitmap(1080, 2400, Bitmap.Config.ARGB_8888))
        val whole = AssistShot.take()!!
        val kept = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(whole, 0, whole.size, kept)
        assertEquals(2400, kept.outHeight)
        AssistShot.hold(Bitmap.createBitmap(1440, 3840, Bitmap.Config.ARGB_8888))
        val bytes = AssistShot.take()!!
        val size = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, size)
        assertEquals("image/jpeg", size.outMimeType)
        assertEquals(2560, size.outHeight)
        assertEquals(960, size.outWidth)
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
