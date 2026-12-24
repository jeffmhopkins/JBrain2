package com.jbrain.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ListenChoiceTest {
    private val tap = WatchSettings.Mode.TAP
    private val listen = WatchSettings.Mode.LISTEN

    @Test
    fun `a pause makes the next talk tap to talk and leaves the setting alone`() {
        val paused = ListenChoice(listen).button()
        assertEquals(ListenChoice(listen, paused = true), paused)
        assertEquals(tap, paused.now)
        assertFalse(paused.auto)
        assertEquals(ListenChoice(listen), paused.button())
        assertTrue(paused.button().auto)
    }

    @Test
    fun `the button turns auto listen on from tap to talk`() {
        assertEquals(ListenChoice(listen), ListenChoice(tap).button())
    }

    @Test
    fun `the settings switch ends a pause either way`() {
        val paused = ListenChoice(listen, paused = true)
        assertEquals(ListenChoice(listen), paused.set(listen))
        assertEquals(ListenChoice(tap), paused.set(tap))
    }

    @Test
    fun `a tile button leaves the screen saying what the talk it opened is`() {
        // Auto listen from the tile, over a pause or over tap to talk: auto listen is on.
        assertEquals(ListenChoice(listen), ListenChoice(listen, paused = true).opened(listen))
        assertEquals(ListenChoice(listen), ListenChoice(tap).opened(listen))
        // Tap to talk from the tile with auto listen on: one question, auto listen a button away.
        assertEquals(ListenChoice(listen, paused = true), ListenChoice(listen).opened(tap))
        assertEquals(ListenChoice(tap), ListenChoice(tap).opened(tap))
        // The complication and a plain tap name no mode.
        assertEquals(ListenChoice(listen, paused = true), ListenChoice(listen, paused = true).opened(null))
    }
}
