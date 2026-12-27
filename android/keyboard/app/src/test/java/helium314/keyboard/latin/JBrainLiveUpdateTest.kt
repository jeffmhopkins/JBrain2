// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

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
}
