package com.jbrain.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class LaunchTest {
    private val token = Launch.newToken()

    @Test
    fun `the tile's and complication's marker starts a talk`() {
        assertTrue(Launch.talkNow(token, token))
    }

    @Test
    fun `any other open only shows the screen`() {
        // The launcher, or another app opening the exported activity.
        assertFalse(Launch.talkNow(null, token))
        assertFalse(Launch.talkNow("", token))
        assertFalse(Launch.talkNow("1", token))
        assertFalse(Launch.talkNow("true", token))
        assertFalse(Launch.talkNow(token.dropLast(1), token))
    }

    @Test
    fun `no token yet means no marker matches`() {
        assertFalse(Launch.talkNow("", ""))
    }

    @Test
    fun `each install's marker is its own, too long to guess`() {
        assertNotEquals(token, Launch.newToken())
        assertEquals(43, token.length)
    }
}
