package com.jbrain.app.dictate

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HeliBoardTest {
    private fun asset(name: String, url: String) = """{"name":"$name","browser_download_url":"$url"}"""

    @Test
    fun `the loadable build is picked from the release, never nouserlib`() {
        val json = """{"tag_name":"v4.2","assets":[
            ${asset("HeliBoard_4.2-nouserlib.apk", "https://github.com/HeliBorg/HeliBoard/releases/download/v4.2/HeliBoard_4.2-nouserlib.apk")},
            ${asset("HeliBoard_4.2-release.apk", "https://github.com/HeliBorg/HeliBoard/releases/download/v4.2/HeliBoard_4.2-release.apk")}
        ]}"""
        val r = HeliBoard.release(json)!!
        assertEquals("4.2", r.version)
        assertTrue(r.apkUrl.endsWith("HeliBoard_4.2-release.apk"))
    }

    @Test
    fun `a release with no loadable build or an outside link has none`() {
        assertNull(HeliBoard.release("""{"tag_name":"v4.2","assets":[${asset("HeliBoard_4.2-nouserlib.apk", "https://github.com/x")}]}"""))
        assertNull(HeliBoard.release("""{"tag_name":"v4.2","assets":[${asset("HeliBoard_4.2-release.apk", "https://evil.example/x.apk")}]}"""))
        assertNull(HeliBoard.release("""{"assets":[]}"""))
    }

    @Test
    fun `only HeliBoard's one key passes`() {
        val other = "not heliboard".toByteArray()
        assertFalse(HeliBoard.signedByHeliBoard(listOf(other)))
        assertFalse(HeliBoard.signedByHeliBoard(emptyList()))
        assertEquals(64, HeliBoard.sha256(other).length)
    }

    @Test
    fun `the steps left follow what the phone has`() {
        val fresh = HeliBoard.Phone(null, false, false, false, false, listOf("Google voice typing"), false)
        assertEquals(
            listOf(HeliBoard.Step.INSTALL, HeliBoard.Step.ENABLE, HeliBoard.Step.PICK, HeliBoard.Step.MIC_KEY, HeliBoard.Step.MICROPHONE),
            HeliBoard.todo(fresh),
        )
        val ready = HeliBoard.Phone("4.2", true, true, true, true, emptyList(), true)
        assertTrue(HeliBoard.todo(ready).isEmpty())
        assertEquals(listOf(HeliBoard.Step.ENABLE), HeliBoard.todo(ready.copy(voiceEnabled = false)))
        assertEquals(listOf(HeliBoard.Step.INSTALL), HeliBoard.todo(ready.copy(genuine = false)))
    }

    @Test
    fun `versions compare by number`() {
        assertTrue(KeyboardActivity.newer("4.10", "4.9"))
        assertFalse(KeyboardActivity.newer("4.2", "4.2"))
        assertFalse(KeyboardActivity.newer("4.1", "4.2.1"))
        assertTrue(KeyboardActivity.newer("5", "4.9.9"))
    }
}
