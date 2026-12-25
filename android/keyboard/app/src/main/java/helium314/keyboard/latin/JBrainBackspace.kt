// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

/** How a held Backspace paces itself: whole words from the first repeat, at a gap slow enough to
 * let go on the right word for the first few, then quickening for a long run back. */
object JBrainBackspace {
    /** Words deleted at the slow gap before it starts to speed up. */
    const val STEADY_WORDS = 4
    const val SLOW_MS = 300
    const val FAST_MS = 90
    private const val QUICKEN_MS = 35

    /** The wait before the [repeat]th word goes (1 is the first after the hold starts). */
    fun gap(repeat: Int): Int =
        if (repeat <= STEADY_WORDS) SLOW_MS
        else maxOf(FAST_MS, SLOW_MS - QUICKEN_MS * (repeat - STEADY_WORDS))
}
