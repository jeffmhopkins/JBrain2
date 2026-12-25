// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import helium314.keyboard.latin.settings.Settings

/** How a held Backspace paces itself: whole words from the first repeat, at a gap slow enough to
 * let go on the right word for the first few, then quickening for a long run back. */
object JBrainBackspace {
    /** Words deleted at the slow gap before it starts to speed up. */
    const val STEADY_WORDS = 4
    const val SLOW_MS = 300
    const val FAST_MS = 90
    private const val QUICKEN_MS = 35

    /** The wait before the [word]th word of the hold goes (the first goes at the hold itself):
     * the slow gap until [STEADY_WORDS] are gone, then shorter each word. */
    fun gap(word: Int): Int =
        if (word <= STEADY_WORDS) SLOW_MS
        else maxOf(FAST_MS, SLOW_MS - QUICKEN_MS * (word - STEADY_WORDS))

    /** A field that takes key presses, not text (a terminal's): it can't delete a word, so a held
     * Backspace there repeats letters at the usual pace, as upstream's does. */
    @JvmStatic
    fun byWord(): Boolean = !Settings.getValues().mInputAttributes.isTypeNull()
}
