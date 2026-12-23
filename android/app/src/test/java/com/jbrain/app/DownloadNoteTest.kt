package com.jbrain.app

import android.app.DownloadManager
import android.app.Notification
import android.app.NotificationManager
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.ResolveInfo
import android.net.Uri
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowSystemClock
import java.time.Duration

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class DownloadNoteTest {
    private val context = RuntimeEnvironment.getApplication()
    private val notes = shadowOf(context.getSystemService(NotificationManager::class.java))

    private fun shown(): Notification = notes.allNotifications.single()

    @Test
    fun `a download shows how far it has got, then opens the file`() {
        val note = DownloadNote(context, "launch.mp4", 1000)
        assertEquals(0, shown().extras.getInt(Notification.EXTRA_PROGRESS))
        assertTrue(shown().flags and Notification.FLAG_ONGOING_EVENT != 0)

        note.add(100)
        // Too soon after the last: Android would drop it anyway.
        assertEquals(0, shown().extras.getInt(Notification.EXTRA_PROGRESS))
        ShadowSystemClock.advanceBy(Duration.ofSeconds(1))
        note.add(400)
        assertEquals(500, shown().extras.getInt(Notification.EXTRA_PROGRESS))
        assertFalse(shown().extras.getBoolean(Notification.EXTRA_PROGRESS_INDETERMINATE))

        val file = Uri.parse("content://media/external/downloads/7")
        val player = ResolveInfo().apply { activityInfo = ActivityInfo().apply { packageName = "player"; name = "Play" } }
        shadowOf(context.packageManager).addResolveInfoForIntent(Intent(Intent.ACTION_VIEW).setDataAndType(file, "video/mp4"), player)
        note.done(file, "video/mp4")
        val done = shown()
        assertEquals(0, done.flags and Notification.FLAG_ONGOING_EVENT)
        assertEquals(0, done.extras.getInt(Notification.EXTRA_PROGRESS_MAX))
        val open = shadowOf(done.contentIntent).savedIntent
        assertEquals(Intent.ACTION_VIEW, open.action)
        assertEquals(file, open.data)
        assertEquals("video/mp4", open.type)
        assertTrue(open.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION != 0)
    }

    @Test
    fun `a file nothing opens opens the Downloads list`() {
        DownloadNote(context, "x.bin", 0).done(Uri.parse("content://media/external/downloads/8"), "application/x-odd")
        assertEquals(DownloadManager.ACTION_VIEW_DOWNLOADS, shadowOf(shown().contentIntent).savedIntent.action)
    }

    @Test
    fun `a file of no stated size gets the bar that only moves`() {
        val note = DownloadNote(context, "x.bin", 0)
        assertTrue(shown().extras.getBoolean(Notification.EXTRA_PROGRESS_INDETERMINATE))
        note.failed()
        assertEquals(0, shown().flags and Notification.FLAG_ONGOING_EVENT)
    }

    @Test
    fun `each download has its own note, and an update's goes once handed on`() {
        DownloadNote(context, "a.mp4", 10)
        val update = DownloadNote(context, "jbrain.apk", 10)
        assertEquals(2, notes.allNotifications.size)
        update.cancel()
        assertEquals(1, notes.allNotifications.size)
    }
}
