package com.jbrain.boxlink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PairTalkTest {
    @Test
    fun `a code and its address come back as sent`() {
        assertEquals("""{"v":1}""" to "192.168.1.5", PairTalk.readCode(PairTalk.code("""{"v":1}""", "192.168.1.5")))
        assertEquals("qr\nwith a line" to null, PairTalk.readCode(PairTalk.code("qr\nwith a line", null)))
    }

    @Test
    fun `what is no code is nothing`() {
        assertNull(PairTalk.readCode("no line".toByteArray()))
        assertNull(PairTalk.readCode("1.2.3.4\n".toByteArray()))
        assertNull(PairTalk.readCode(ByteArray(9000) { 'a'.code.toByte() }))
    }

    @Test
    fun `the words are six, or none`() {
        val six = listOf("amber", "otter", "lamp", "river", "seven", "cloud")
        assertEquals(six, PairTalk.readWords(PairTalk.words(six)))
        assertNull(PairTalk.readWords("only three words".toByteArray()))
    }

    @Test
    fun `every path is under the prefix the watch's listener takes`() {
        for (path in listOf(PairTalk.ASK, PairTalk.CODE, PairTalk.JOINED, PairTalk.DONE, PairTalk.CANT, PairTalk.UPDATE)) {
            assertEquals(path, true, path.startsWith("/jbrain/pair/"))
        }
    }
}
