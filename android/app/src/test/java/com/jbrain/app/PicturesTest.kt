package com.jbrain.app

import android.app.Activity
import android.content.ClipboardManager
import android.content.Intent
import android.net.Uri
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.File

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class PicturesTest {
    private val activity = Robolectric.buildActivity(Activity::class.java).setup().get()

    @Test
    fun `only the box's own pictures get the menu`() {
        assertTrue(Pictures.isPicture("$OWNER_ORIGIN/api/images/generated/abc"))
        assertTrue(Pictures.isPicture("blob:$OWNER_ORIGIN/5f1c"))
        assertTrue(Pictures.isPicture("data:image/png;base64,iVBORw0KGgo="))
        assertFalse(Pictures.isPicture("https://example.com/cat.jpg"))
        assertFalse(Pictures.isPicture("$OWNER_ORIGIN.example.com/x.png"))
        assertFalse(Pictures.isPicture("https://owner.jbrain.home.arpa:444/x.png"))
        assertFalse(Pictures.isPicture("blob:https://example.com/5f1c"))
        assertFalse(Pictures.isPicture("data:text/html,<script>"))
        assertFalse(Pictures.isPicture("javascript:alert(1)"))
    }

    @Test
    fun `a copied picture goes on the clipboard, a shared one to the share sheet`() {
        val saver = Pictures.open(activity, "../jbrain-1.png", "image/png", Keep.CLIPBOARD)
        saver.write(byteArrayOf(1, 2))
        saver.write(byteArrayOf(3))
        saver.finish()
        val clip = activity.getSystemService(ClipboardManager::class.java).primaryClip!!
        val uri = clip.getItemAt(0).uri
        assertEquals("content", uri.scheme)
        assertEquals("${activity.packageName}.files", uri.authority)
        assertEquals("jbrain-1.png", uri.lastPathSegment)
        assertEquals(listOf<Byte>(1, 2, 3), held(uri).readBytes().toList())

        // One test: FileProvider keeps the first cache folder it saw, and each test has its own.
        Pictures.open(activity, "jbrain-2.jpg", "image/jpeg", Keep.SHARE).apply {
            write(byteArrayOf(9))
            finish()
        }
        val chooser = shadowOf(activity).nextStartedActivity
        assertEquals(Intent.ACTION_CHOOSER, chooser.action)
        val send = chooser.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)!!
        assertEquals("image/jpeg", send.type)
        val shared = send.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)!!
        assertEquals(listOf<Byte>(9), held(shared).readBytes().toList())
        assertTrue(send.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION != 0)
    }

    @Test
    fun `a picture that didn't arrive whole leaves nothing behind`() {
        Pictures.open(activity, "jbrain-3.png", "image/png", Keep.CLIPBOARD).apply {
            write(byteArrayOf(1))
            abandon()
        }
        val left = File(activity.cacheDir, "pictures").walk().filter(File::isFile).toList()
        assertEquals(emptyList<File>(), left)
    }

    private fun held(uri: Uri) = File(activity.cacheDir, "pictures").walk().first { it.isFile && it.name == uri.lastPathSegment }
}
