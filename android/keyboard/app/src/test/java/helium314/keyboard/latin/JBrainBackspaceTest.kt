// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class JBrainBackspaceTest {
    // Word 1 goes at the hold itself; gap(n) is the wait before word n.
    @Test fun theFirstFourWordsGoAtTheSlowGap() {
        (2..JBrainBackspace.STEADY_WORDS).forEach { assertEquals(JBrainBackspace.SLOW_MS, JBrainBackspace.gap(it)) }
    }

    @Test fun afterThemItQuickensToAFloor() {
        val gaps = (JBrainBackspace.STEADY_WORDS..40).map(JBrainBackspace::gap)
        assertTrue(gaps.zipWithNext().all { (a, b) -> b <= a })
        assertTrue(JBrainBackspace.gap(JBrainBackspace.STEADY_WORDS + 1) < JBrainBackspace.SLOW_MS)
        assertEquals(JBrainBackspace.FAST_MS, JBrainBackspace.gap(40))
    }

    // Each step of a hold, from the end, until the text is gone.
    private fun steps(text: String): List<String> {
        val out = mutableListOf<String>()
        var left = text
        while (left.isNotEmpty()) {
            val n = JBrainBackspace.wordStep(left)
            out += left.takeLast(n)
            left = left.dropLast(n)
        }
        return out
    }

    @Test fun aWordGoesWithTheSpaceAfterItNeverASpaceAlone() {
        assertEquals(listOf("world ", "hello "), steps("hello world "))
        assertEquals(listOf("stop", "don't  "), steps("don't  stop"))
    }

    @Test fun punctuationGoesWithItsWord() {
        assertEquals(listOf("there.", "Hi, "), steps("Hi, there."))
    }

    @Test fun aLineBreakIsAStepOfItsOwn() {
        assertEquals(listOf("two", "line ", "\n", "one", "line "), steps("line one\nline two"))
    }

    @Test fun anEmojiOrMarksAloneAreTheirOwnStep() {
        assertEquals(listOf("\uD83D\uDE00", "a "), steps("a \uD83D\uDE00"))
        assertEquals(listOf("--", "x "), steps("x --"))
        assertEquals(listOf("   "), steps("   "))
    }
}
