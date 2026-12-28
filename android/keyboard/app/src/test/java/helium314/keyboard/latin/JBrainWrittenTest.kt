// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class JBrainWrittenTest {
    @Test fun howListsOnlyWhatStillStandsInTheText() {
        val how = JBrainVoice.how(
            "I stop what food on the weekend",
            said = listOf("I stop what", "deleted since", "I stop what"),
            swiped = listOf("food", "weekend", "week"),
        )
        assertEquals(listOf("I stop what") to listOf("food", "weekend"), how)
    }

    @Test fun allTypedSaysNothing() {
        assertNull(JBrainVoice.how("typed by hand", listOf("other"), listOf("words")))
    }

    @Test fun aHeldMarkTakesThePlaceOfTheRecognizersOwn() {
        assertEquals("Is this working?", JBrainVoice.endWith("Is this working.", "?"))
        assertEquals("Is this working, ", JBrainVoice.endWith("Is this working ", ","))
        assertEquals("Hi!", JBrainVoice.endWith("Hi", "!"))
        assertEquals("Really?! ", JBrainVoice.endWith("Really.", "?! "))
        assertEquals("Testing 123. ", JBrainVoice.endWith("Testing 123.", " "))
        assertEquals("Hello there.\n\n", JBrainVoice.endWith("Hello there. ", "\n\n"))
        assertEquals("Is it?\n", JBrainVoice.endWith("Is it. ", "?\n"))
        assertEquals("Done.\n", JBrainVoice.endWith("Done ", "\n."))
        assertEquals("Done.\n", JBrainVoice.endWith("Done. ", "\n "))
        assertEquals("Done.\n", JBrainVoice.endWith("Done", "  \n"))
        assertEquals("Testing 123. ", JBrainVoice.endWith("Testing 123", JBrainVoice.DOUBLE_SPACE))
        assertEquals("Is it? ", JBrainVoice.endWith("Is it?", JBrainVoice.DOUBLE_SPACE))
    }

    @Test fun anAskSaidTwiceButForItsPunctuationIsOne() {
        assertTrue(JBrainAskRecent.same("Write me a haiku", "write me a haiku."))
        assertFalse(JBrainAskRecent.same("Write me a haiku", "Write me a poem"))
    }

    @Test fun aHeldMarkWaitsForItsOwnPhrase() {
        assertTrue(JBrainVoice.samePhrase("Is this work", "Is this working."))
        assertFalse(JBrainVoice.samePhrase("Is this work", "Hello, testing 123."))
        assertTrue(JBrainVoice.samePhrase("$5 for it", "Five dollars for it"))
    }

    @Test
    fun liveWordsEaseInFromWhatStillStands() {
        assertEquals("hello there", JBrainVoice.easedFrom("hello there", "hello there friend"))
        assertEquals("hello", JBrainVoice.easedFrom("hello thar", "hello there friend"))
        assertEquals("", JBrainVoice.easedFrom("hel", "hello world"))
        assertEquals("", JBrainVoice.easedFrom("", "hello world"))
        assertEquals("hello world", JBrainVoice.easedFrom("hello world again", "hello world"))
        assertEquals("hello", JBrainVoice.nextWord("", "hello there friend"))
        assertEquals("hello there", JBrainVoice.nextWord("hello", "hello there friend"))
        assertEquals("hello there friend", JBrainVoice.nextWord("hello there", "hello there friend"))
        assertEquals(3, JBrainVoice.words(" there  friend\nhi"))
    }

    @Test
    fun aLongerNoteStaysLongerToBeRead() {
        assertEquals(4_000L, JBrainVoice.noteMs("Couldn't reach your box."))
        assertTrue(JBrainVoice.noteMs("x".repeat(60)) > 4_000L)
        assertEquals(10_750L, JBrainVoice.noteMs("x".repeat(65)))
        assertEquals(20_000L, JBrainVoice.noteMs("x".repeat(500)))
    }
}
