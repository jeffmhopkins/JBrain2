// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin.suggestions

import helium314.keyboard.latin.utils.JBrainEmoji
import org.junit.Assert.assertEquals
import org.junit.Test

/** JBrainEmoji.SLOT is the right-hand slot of the three-word strip, typed word left out or not. */
class JBrainStripSlotTest {
    private fun slot(index: Int, autoCorrect: Boolean, omitTyped: Boolean) =
        SuggestionStripLayoutHelper.getPositionInSuggestionStrip(index, autoCorrect, omitTyped, 1, 0)

    @Test fun theEmojiIndexIsTheRightHandSlotWhileTyping() {
        assertEquals(2, slot(JBrainEmoji.SLOT, autoCorrect = false, omitTyped = true))
        assertEquals(2, slot(JBrainEmoji.SLOT, autoCorrect = true, omitTyped = true))
        assertEquals(1, slot(1, autoCorrect = false, omitTyped = true))
        assertEquals(0, slot(2, autoCorrect = false, omitTyped = true))
    }
}
