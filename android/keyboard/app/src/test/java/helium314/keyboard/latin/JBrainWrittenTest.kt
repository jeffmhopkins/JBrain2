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

    @Test fun aSentMessageTakesItsLatePhraseWithIt() {
        val sent = JBrainVoice.Companion.SentWith()
        assertFalse(sent.drops(1, "Anything.", 0))
        sent.sent(1, "see you at", 2, 1_000)
        // An earlier phrase still out lands first, then the one whose live words went.
        assertTrue(sent.drops(1, "Okay.", 1_500))
        assertTrue(sent.drops(1, "See you at six.", 2_000))
        // The next phrase is the next message's.
        assertFalse(sent.drops(1, "Thanks.", 2_500))
    }

    @Test fun aSentMessageLetsGoAfterAWhileOrAFew() {
        val late = JBrainVoice.Companion.SentWith()
        late.sent(1, "see you", 1, 0)
        assertFalse(late.drops(1, "See you.", 60_000))
        val many = JBrainVoice.Companion.SentWith()
        many.sent(1, "see you", 1, 0)
        repeat(3) { assertTrue(many.drops(1, "Other.", 100)) }
        assertFalse(many.drops(1, "Other.", 200))
    }

    @Test fun anotherListeningsPhrasesAreItsOwn() {
        val sent = JBrainVoice.Companion.SentWith()
        sent.sent(1, "see you", 1, 0)
        // The mic started again in the next field: its words land.
        assertFalse(sent.drops(2, "Hello.", 100))
        assertFalse(sent.drops(1, "See you.", 200))
        sent.sent(3, "see you", 1, 0)
        sent.reset()
        assertFalse(sent.drops(3, "See you.", 100))
    }

    @Test fun aSendWithNoLiveWordsTakesThePhrasesStillOut() {
        val sent = JBrainVoice.Companion.SentWith()
        sent.sent(1, "", 2, 0)
        assertTrue(sent.drops(1, "One.", 100))
        assertTrue(sent.active(100))
        assertTrue(sent.drops(1, "Two.", 200))
        assertFalse(sent.drops(1, "Next message.", 300))
    }

    @Test fun anEmptiedBoxIsOneThatWasSent() {
        assertTrue(JBrainVoice.emptied(0, 0, -1, "", ""))
        assertFalse(JBrainVoice.emptied(0, 0, 0, "", ""))
        assertFalse(JBrainVoice.emptied(3, 3, -1, "hey", ""))
        assertFalse(JBrainVoice.emptied(0, 0, -1, "", "rest"))
    }
}
