package com.jbrain.boxlink

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TuningTest {
    private fun tuned(values: String) = Tuning.parse(200, "{\"values\":$values}")!!

    @Test
    fun `the box's value is used within the app's own bounds`() {
        val t = tuned("{\"a\":7000,\"b\":1.5,\"w\":[\"Thanks\",\"bye\"]}")
        assertEquals(7000L, t.long("a", 5000, 1000, 60_000))
        assertEquals(1.5, t.double("b", 2.0, 1.0, 5.0), 0.0)
        assertEquals(setOf("thanks", "bye"), t.words("w", setOf("x")))
    }

    @Test
    fun `anything missing, out of bounds or of the wrong kind is the app's own`() {
        val t = tuned("{\"big\":9e9,\"frac\":1.5,\"text\":\"5\",\"nan\":-1,\"few\":[],\"odd\":[1],\"blank\":[\" \"]}")
        assertEquals(5L, t.long("missing", 5, 1, 10))
        assertEquals(5L, t.long("big", 5, 1, 10))
        assertEquals(5L, t.long("frac", 5, 1, 10))
        assertEquals(5L, t.long("text", 5, 1, 10))
        assertEquals(2.0, t.double("nan", 2.0, 0.0, 5.0), 0.0)
        assertEquals(setOf("x"), t.words("few", setOf("x")))
        assertEquals(setOf("x"), t.words("odd", setOf("x")))
        assertEquals(setOf("x"), t.words("blank", setOf("x")))
        assertEquals(3, Tuning().int("any", 3, 0, 9))
    }

    @Test
    fun `an answer that does not read is no tuning`() {
        assertNull(Tuning.parse(500, "{\"values\":{}}"))
        assertNull(Tuning.parse(200, "<html>"))
        assertNull(Tuning.parse(200, "{\"other\":1}"))
    }

    @Test
    fun `asked again an hour on, or with the clock set back`() {
        assertTrue(TuningStore.due(0, TuningStore.EVERY_MS))
        assertFalse(TuningStore.due(1_000, 1_000 + TuningStore.EVERY_MS - 1))
        assertTrue(TuningStore.due(10_000, 5_000))
    }
}
