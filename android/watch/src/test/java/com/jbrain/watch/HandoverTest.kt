package com.jbrain.watch

import com.jbrain.boxlink.Enrollment
import java.io.File
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class HandoverTest {
    /** An exchange the box's own code made (backend tests/unit/test_android_vector.py keeps it true). */
    private val v = JSONObject(javaClass.getResource("/enrollment.json")!!.readText())
    private val ca = Enrollment.certificate(v.getString("owner_ca"))
    private val qr = v.getString("qr")

    @Test
    fun `the handed-over contents are the box's own pairing code`() {
        val read = Handover.read(qr, Enrollment.pin(ca))!!
        assertEquals(qr, read.text)
        assertEquals(32, read.code.size)
        assertEquals(java.net.URI(JSONObject(qr).getString("lan")).host, Handover.homeHost(read))
    }

    @Test
    fun `a line end after it does not change what the box signed`() {
        assertEquals(qr, Handover.read("$qr\n", Enrollment.pin(ca))!!.text)
    }

    @Test
    fun `anything else is no pairing code, and another box's is refused`() {
        assertNull(Handover.read("hello", Enrollment.pin(ca)))
        assertNull(Handover.read(" ".repeat(Handover.MAX_BYTES + 1), Enrollment.pin(ca)))
        val refused = assertThrows(Enrollment.Refused::class.java) { Handover.read(qr, "c29tZW9uZSBlbHNl") }
        assertEquals(Enrollment.Problem.NOT_OUR_BOX, refused.problem)
    }

    @Test
    fun `the phone hands it to the provider this app declares`() {
        // A contract between the two apps: the phone's WatchLink.HAND_OVER and this manifest.
        val manifest = File("src/main/AndroidManifest.xml").readText()
        val phone = File("../app/src/main/java/com/jbrain/app/watch/WatchLink.kt").readText()
        val authority = Regex("android:authorities=\"([^\"]+)\"").find(manifest)!!.groupValues[1]
        assertEquals("com.jbrain.watch.handover", authority)
        assertTrue(phone.contains("content://com.jbrain.watch.handover/qr"))
        assertTrue(phone.contains("PACKAGE = \"com.jbrain.app\""))
    }

    @Test
    fun `the watch app has the phone app's id, which their Bluetooth link needs`() {
        val id = Regex("applicationId = \"([^\"]+)\"")
        val watch = id.find(File("build.gradle.kts").readText())!!.groupValues[1]
        val phone = id.find(File("../app/build.gradle.kts").readText())!!.groupValues[1]
        assertEquals(phone, watch)
        // Both listen for the pairing's paths alone.
        val paths = Regex("android:pathPrefix=\"([^\"]+)\"")
        assertEquals(listOf("/jbrain/pair"), paths.findAll(File("src/main/AndroidManifest.xml").readText()).map { it.groupValues[1] }.toList())
        assertEquals(listOf("/jbrain/pair"), paths.findAll(File("../app/src/main/AndroidManifest.xml").readText()).map { it.groupValues[1] }.toList())
    }

    @Test
    fun `a code outlives the box's window and is then deleted`() {
        val dir = java.nio.file.Files.createTempDirectory("handover").toFile()
        try {
            val file = Handover.file(dir).apply { writeText(qr) }
            val now = file.lastModified()
            assertEquals(file, Handover.live(dir, now + Handover.LIFETIME_MS))
            assertNull(Handover.live(dir, now + Handover.LIFETIME_MS + 1))
            assertTrue(!file.exists())
            assertNull(Handover.live(dir, now))
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun `a file from the future is no fresher`() {
        assertTrue(Handover.stale(modifiedMs = 10_000, nowMs = 0))
        assertTrue(!Handover.stale(modifiedMs = 0, nowMs = 0))
    }
}

