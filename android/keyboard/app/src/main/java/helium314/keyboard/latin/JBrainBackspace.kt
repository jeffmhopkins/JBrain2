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

    /** How much one step of a held Backspace takes from the end of [before]: a word together with
     * the spaces after it and the punctuation stuck to it ("world. " goes in one step, not a space
     * then a word), so no step is spent on a space alone. A line break goes on a step of its own,
     * with the spaces after it, rather than taking the last word of the line above with it. With
     * nothing but marks before them (an emoji, a dash), those marks are the step. */
    fun wordStep(before: CharSequence): Int {
        var i = before.length
        while (i > 0 && before[i - 1].let { it == ' ' || it == '\t' || it == '\u00A0' }) i--
        if (i > 0 && before[i - 1] == '\n') return before.length - (i - 1)
        // Marks stuck to the word's end: "world." or "Hi!!" or an emoji, by code points.
        while (i > 0) {
            val cp = Character.codePointBefore(before, i)
            if (Character.isWhitespace(cp) || isWordChar(cp)) break
            i -= Character.charCount(cp)
        }
        while (i > 0) {
            val cp = Character.codePointBefore(before, i)
            if (!isWordChar(cp)) break
            i -= Character.charCount(cp)
        }
        return maxOf(before.length - i, minOf(1, before.length))
    }

    // Letters, digits and an apostrophe inside a word ("don't"): one word, not three.
    // Letters' marks too (an accent typed apart, Indic vowel signs): part of their letter's word.
    private fun isWordChar(cp: Int) = Character.isLetterOrDigit(cp) || cp == '\''.code || cp == '\u2019'.code || cp == '_'.code ||
        Character.getType(cp).let { it == Character.NON_SPACING_MARK.toInt() || it == Character.COMBINING_SPACING_MARK.toInt() || it == Character.ENCLOSING_MARK.toInt() }

    /** A field that takes key presses, not text (a terminal's): it can't delete a word, so a held
     * Backspace there repeats letters at the usual pace, as upstream's does. */
    @JvmStatic
    fun byWord(): Boolean = !Settings.getValues().mInputAttributes.isTypeNull()
}
