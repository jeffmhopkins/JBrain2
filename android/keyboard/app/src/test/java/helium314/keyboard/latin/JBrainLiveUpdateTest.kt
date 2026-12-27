// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JBrainLiveUpdateTest {
    // Live words set at 10: " hello" then " hello there", the field telling of each late.
    @Test fun aLateWordOfEarlierLiveWordsIsTheKeyboardsOwn() {
        assertTrue(JBrainVoice.ownUpdate(10, 16, 16, 10, 16))
        assertTrue(JBrainVoice.ownUpdate(10, 22, 22, 10, 22))
    }

    @Test fun aTapElsewhereIsTheOwners() {
        assertFalse(JBrainVoice.ownUpdate(10, 4, 4, 10, 16))
        assertFalse(JBrainVoice.ownUpdate(10, 13, 13, 10, 16))
    }

    @Test fun aSelectionOrALostSpanIsTheOwners() {
        assertFalse(JBrainVoice.ownUpdate(10, 12, 16, 10, 16))
        assertFalse(JBrainVoice.ownUpdate(10, 16, 16, -1, -1))
        assertFalse(JBrainVoice.ownUpdate(10, 16, 16, 11, 16))
    }

    @Test fun noLiveWordsSetMeansNothingIsOwn() {
        assertFalse(JBrainVoice.ownUpdate(-1, 16, 16, 10, 16))
    }

    // Live words cleared at 10, a phrase typed to 24, the field telling of the clear late.
    @Test fun aLateWordOfACursorTheKeyboardSetIsItsOwn() {
        val placed = mutableListOf(10, 24)
        assertTrue(JBrainVoice.lateOwn(placed, 24, 10, 10, -1, -1))
        assertEquals(listOf(24), placed)
    }

    @Test fun aTapThereOnceItsWordCameIsTheOwners() {
        val placed = mutableListOf(10, 24)
        assertTrue(JBrainVoice.lateOwn(placed, 24, 10, 10, -1, -1))
        assertFalse(JBrainVoice.lateOwn(placed, 24, 10, 10, -1, -1))
    }

    @Test fun anythingSinceTheKeyboardsLastIsTheOwners() {
        assertFalse(JBrainVoice.lateOwn(mutableListOf(10, 24), 30, 10, 10, -1, -1))
        assertFalse(JBrainVoice.lateOwn(mutableListOf(10, 24), 24, 7, 7, -1, -1))
        assertFalse(JBrainVoice.lateOwn(mutableListOf(10, 24), 24, 10, 12, -1, -1))
        assertFalse(JBrainVoice.lateOwn(mutableListOf(10, 24), 24, 10, 10, 6, 10))
    }
}
