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
}
