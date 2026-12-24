package com.jbrain.boxlink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PairTalkVersionTest {
    @Test
    fun `the build the phone puts is the one the watch reads, and nothing else is one`() {
        assertEquals(181, PairTalk.readVersion(PairTalk.version(181)))
        assertNull(PairTalk.readVersion(null))
        assertNull(PairTalk.readVersion("0".toByteArray()))
        assertNull(PairTalk.readVersion("-4".toByteArray()))
        assertNull(PairTalk.readVersion("181x".toByteArray()))
        assertNull(PairTalk.readVersion(ByteArray(40) { '1'.code.toByte() }))
    }
}
