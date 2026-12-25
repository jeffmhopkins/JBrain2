// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import org.junit.Assert.assertEquals
import org.junit.Test

class JBrainPlaceTest {
    private val words = setOf("the", "pull", "logs", "may")
    private fun typed(before: String, after: String, phrase: String) =
        JBrainVoice.place(before, after, false, phrase, words::contains).text

    @Test fun aPlainWordMidSentenceGoesLowercase() {
        assertEquals(" pull the logs", typed("Can you", " on this", "Pull the logs."))
    }

    @Test fun aSentenceStartKeepsItsCapital() {
        assertEquals("Pull the logs.", typed("", "", "Pull the logs."))
        assertEquals(" Pull the logs.", typed("Done.", "", "Pull the logs."))
        assertEquals("Pull the logs.", typed("Done.\n", "", "Pull the logs."))
    }

    @Test fun aNameIAndInnerCapitalsStay() {
        assertEquals(" Paula is here", typed("I think", " now", "Paula is here."))
        assertEquals(" I'll go", typed("and", " later", "I'll go."))
        assertEquals(" NASA called", typed("so", " today", "NASA called."))
    }

    @Test fun noFullStopBeforeACommaOrAWord() {
        assertEquals(" the logs", typed("Pull", ", then", "The logs."))
    }
}
