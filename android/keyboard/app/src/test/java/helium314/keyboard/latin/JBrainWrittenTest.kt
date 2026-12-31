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

    private fun JBrainVoice.Companion.SentWith.lands(listen: Int, text: String, now: Long) = forPhrase(listen, text, now).text

    @Test fun aSentMessageTakesItsLatePhraseWithIt() {
        val sent = JBrainVoice.Companion.SentWith()
        assertEquals("Anything.", sent.lands(1, "Anything.", 0))
        sent.sent(1, "see you at", 2, 1_000)
        // An earlier phrase still out lands first, then the one whose live words went.
        assertNull(sent.lands(1, "Okay.", 1_500))
        assertNull(sent.lands(1, "See you at.", 2_000))
        // The next phrase is the next message's.
        assertEquals("Thanks.", sent.lands(1, "Thanks.", 2_500))
    }

    @Test fun speechThatCarriesOnPastTheSendGoesInTheNextMessage() {
        val sent = JBrainVoice.Companion.SentWith()
        sent.sent(1, "The bakery is out of rye so I got the seeded loaf", 0, 0)
        // Live guesses of the same phrase show only what came after.
        assertEquals("", sent.forLive(1, "The bakery is out of rye so I got the seeded loaf", 100))
        assertEquals("and some butter", sent.forLive(1, "The bakery is out of rye so I got the seeded loaf and some butter", 200))
        // Its final hearing, punctuated and with a word heard differently, lines up all the same.
        assertEquals(
            "And some butter.",
            sent.lands(1, "The bakery's out of rye, so I got the seeded loaf. And some butter.", 300),
        )
        assertEquals("Next.", sent.lands(1, "Next.", 400))
    }

    @Test fun liveWordsErasedNeverComeBackWithTheirPhrase() {
        // Backspace over the underlined words keeps them as typed (keepLive), and the owner erases
        // them; the final hearing must not type them back, but brings what was said after.
        val kept = JBrainVoice.Companion.SentWith()
        kept.sent(1, "remind me to call the plumber", 0, 0)
        assertNull(kept.lands(1, "Remind me to call the plumber.", 1_500))
        val more = JBrainVoice.Companion.SentWith()
        more.sent(1, "remind me to call the plumber", 0, 0)
        assertEquals("tomorrow morning.", more.lands(1, "Remind me to call the plumber tomorrow morning.", 1_500))
        // A phrase still out when the words were kept is not the box's yet: it lands whole, and
        // the kept phrase after it still drops what was erased.
        val earlier = JBrainVoice.Companion.SentWith()
        earlier.sent(1, "and then the dentist", 1, 0, kept = true)
        assertEquals("Call the plumber.", earlier.lands(1, "Call the plumber.", 500))
        assertNull(earlier.lands(1, "And then the dentist.", 1_000))
    }

    @Test fun afterSentFindsWhatCameAfter() {
        assertEquals("then home.", JBrainVoice.afterSent("going to the store", "Going to the store, then home."))
        assertEquals("", JBrainVoice.afterSent("going to the store", "Going to the store."))
        assertEquals("then home", JBrainVoice.afterSent("gonna go to the store", "going to go to the store then home"))
        assertNull(JBrainVoice.afterSent("going to the store", "Something else entirely."))
    }

    @Test fun aSentMessageLetsGoAfterAWhileOrAFew() {
        val late = JBrainVoice.Companion.SentWith()
        late.sent(1, "see you", 1, 0)
        assertEquals("See you.", late.lands(1, "See you.", 60_000))
        val many = JBrainVoice.Companion.SentWith()
        many.sent(1, "see you", 1, 0)
        // The one phrase still out when it went, then the phrase that went, heard past recognizing.
        repeat(2) { assertNull(many.lands(1, "Other.", 100)) }
        assertEquals("Other.", many.lands(1, "Other.", 200))
    }

    @Test fun anotherListeningsPhrasesAreItsOwn() {
        val sent = JBrainVoice.Companion.SentWith()
        sent.sent(1, "see you", 1, 0)
        // The mic started again in the next field: its words land.
        assertEquals("Hello.", sent.lands(2, "Hello.", 100))
        assertEquals("Hi", sent.forLive(2, "Hi", 150))
        // The listening that sent still has its late final hearing kept out.
        assertNull(sent.lands(1, "See you.", 200))
        sent.sent(3, "see you", 1, 0)
        sent.reset()
        assertEquals("See you.", sent.lands(3, "See you.", 100))
    }

    @Test fun aShortSendStillLinesUpWhenAWordIsHeardDifferently() {
        val sent = JBrainVoice.Companion.SentWith()
        sent.sent(1, "gonna be late", 0, 0)
        assertEquals("start without", sent.forLive(1, "gonna be late start without", 100))
        assertEquals("Start without me.", sent.lands(1, "Going to be late. Start without me.", 200))
    }

    @Test fun aFillerTheFinalHearingDropsTakesNoNewWord() {
        assertEquals(
            "home safe.",
            JBrainVoice.afterSent("text me when you get uh", "Text me when you get home safe."),
        )
    }

    @Test fun thePhraseThatWentIsCutByItsWordsWhenItCantLineUp() {
        val sent = JBrainVoice.Companion.SentWith()
        sent.sent(1, "pick up the rye", 0, 0)
        // Nothing was still out, so this is the phrase that went: its first four words went with it.
        assertEquals("And the butter.", sent.lands(1, "Pick up a loaf. And the butter.", 100))
    }

    @Test fun aLastLiveWordCutShortIsThatWord() {
        assertEquals("Bye.", JBrainVoice.afterSent("see you at si", "See you at six. Bye."))
        assertEquals("", JBrainVoice.afterSent("see you tomor", "See you tomorrow."))
    }

    @Test fun anEarlierPhraseIsNotTakenForAShortSend() {
        val sent = JBrainVoice.Companion.SentWith()
        sent.sent(1, "thank you", 1, 0)
        assertEquals("you know what", sent.forLive(1, "you know what", 50))
        val earlier = sent.forPhrase(1, "Can you call me?", 100)
        assertNull(earlier.text)
        assertTrue(earlier.earlier)
        assertEquals("Bye.", sent.lands(1, "Thank you. Bye.", 200))
    }

    @Test fun aPhraseAnsweredBlankStillCounts() {
        val sent = JBrainVoice.Companion.SentWith()
        sent.sent(1, "see you", 0, 0)
        // The phrase that went was answered with nothing heard: the next one is new.
        sent.blank(1)
        assertEquals("Next one.", sent.lands(1, "Next one.", 100))
    }

    @Test fun anEmptiedBoxIsOneThatWasSent() {
        assertTrue(JBrainVoice.emptied(0, 0, -1, "", ""))
        assertFalse(JBrainVoice.emptied(0, 0, 0, "", ""))
        assertFalse(JBrainVoice.emptied(3, 3, -1, "hey", ""))
        assertFalse(JBrainVoice.emptied(0, 0, -1, "", "rest"))
    }
}
