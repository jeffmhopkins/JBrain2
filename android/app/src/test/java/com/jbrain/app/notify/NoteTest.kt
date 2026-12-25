package com.jbrain.app.notify

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class NoteTest {
    @Test
    fun `reads the box's wire shape`() {
        val note = Note.parse(
            """{"kind":"reply","title":"Grocery list","body":"Done.","ref":null,"channel":"replies",
               "open":"chat:0b8f4a2e-1c3d-4e5f-8a9b-0c1d2e3f4a5b","collapse":"reply:x","private":false,
               "seq":12,"id":"n1"}""",
        )!!
        assertEquals("replies", note.channel)
        assertEquals("reply:x", note.tag)
        assertEquals(12L, note.seq)
    }

    @Test
    fun `an unstored note has no seq and keys by its id or nothing`() {
        val note = Note.parse("""{"kind":"x","title":"t","body":"","channel":"health","seq":null,"id":null}""")!!
        assertEquals(0L, note.seq)
        assertEquals("", note.id)
        assertEquals("seq:0", note.tag)
    }

    @Test
    fun `an unknown channel falls back to results`() {
        assertEquals("results", Note.parse("""{"channel":"link"}""")!!.channel)
        assertEquals("results", Note.parse("""{}""")!!.channel)
    }

    @Test
    fun `a watch talk's reply is the phone's alone, and others are not`() {
        assertTrue(Note.parse("""{"channel":"replies","local":true}""")!!.local)
        assertFalse(Note.parse("""{"channel":"replies"}""")!!.local)
    }

    @Test
    fun `garbage is dropped`() {
        assertNull(Note.parse("not json"))
    }
}
