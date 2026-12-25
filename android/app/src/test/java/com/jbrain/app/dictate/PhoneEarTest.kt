package com.jbrain.app.dictate

import java.io.File
import java.io.RandomAccessFile
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class PhoneEarTest {
    private val context = RuntimeEnvironment.getApplication()

    private class Box : Hearing.Box {
        val heard = mutableListOf<Int>()
        override fun open(): Hearing.Line = object : Hearing.Line {
            override fun write(pcm: ByteArray) = Unit
            override fun finish() = 200 to "{\"text\":\"streamed\"}"
            override fun cancel() = Unit
        }
        override fun whole(pcm: ByteArray): Pair<Int, String> {
            heard += pcm.size
            return 200 to "{\"text\":\"from the box\"}"
        }
    }

    @Test
    fun `a model that won't load hands the phrase and the ones after it to the box`() {
        // No native library here, as on a phone whose model fails: an Error, not an Exception.
        val box = Box()
        val failures = mutableListOf<Throwable>()
        val here = PhoneEar.Here(context, box) { failures += it }
        assertEquals(200 to "{\"text\":\"from the box\"}", here.whole(ByteArray(3200)))
        assertEquals(listOf(3200), box.heard)
        assertEquals(1, failures.size)
        assertTrue(PhoneEar.broken)
        assertEquals(200 to "{\"text\":\"streamed\"}", here.open().finish())
        // Picked, and every part here at its size (sparse files), yet the box still hears.
        context.getSharedPreferences("dictate", 0).edit().putBoolean("on_phone", true).commit()
        val dir = PhoneEar.dir(context).apply { mkdirs() }
        for (part in PhoneEar.PARTS) RandomAccessFile(File(dir, part.name), "rw").use { it.setLength(part.size) }
        try {
            assertTrue(PhoneEar.ready(context))
            assertFalse(PhoneEar.chosen(context))
        } finally {
            dir.deleteRecursively()
        }
    }
}
