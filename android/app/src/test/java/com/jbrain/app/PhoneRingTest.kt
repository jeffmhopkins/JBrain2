package com.jbrain.app

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PhoneRingTest {
    private val token = byteArrayOf(1, 2, 3, 4)

    @Test
    fun `a channel frame is byte for byte the box's own`() {
        // supervisor/ble_ring.py: cid_frame(5, bytes([2, 1, 3, 8]), 33, 1, bytes(range(16))).hex()
        val key = ByteArray(16) { it.toByte() }
        val frame = PhoneRing.cidFrame(5, byteArrayOf(2, 1, 3, 8), 33, 1, key)
        assertEquals("2105020103084705b18b", PhoneRing.hex(frame))
    }

    @Test
    fun `only notes for this link are read, and a channel note loses its MIC`() {
        val mine = byteArrayOf(0) + token + byteArrayOf(21, 9, 9)
        assertEquals(21, PhoneRing.parse(mine, token, null)?.first)
        val anyone = byteArrayOf(0, -1, -1, -1, -1, 20, 7)
        assertEquals(20, PhoneRing.parse(anyone, token, null)?.first)
        assertNull(PhoneRing.parse(byteArrayOf(0, 9, 9, 9, 9, 20), token, null))
        val note = byteArrayOf(33, 7, 1, 2, 9, 9, 9, 9)
        val (prefix, data) = PhoneRing.parse(note, token, 33)!!
        assertEquals(7, prefix)
        assertArrayEquals(byteArrayOf(1, 2), data)
        assertNull(PhoneRing.parse(note, token, null))
    }

    @Test
    fun `features skip the nonce in READY, and a byte past 2 skips one more`() {
        // [max payload, info x3, nonce x4, features...]
        val ready = byteArrayOf(20, 0, 0x04, 0x01, 9, 9, 9, 9, 0, 0x02)
        val features = PhoneRing.readyFeatures(ready)
        assertArrayEquals(byteArrayOf(0, 0x04, 0x01, 0, 0x02), features)
        assertTrue(PhoneRing.feature(features, "TDG"))
        assertTrue(PhoneRing.feature(features, "TFC"))
        assertTrue(PhoneRing.feature(features, "TSD"))
        assertFalse(PhoneRing.feature(features, "TCU"))
    }
}
