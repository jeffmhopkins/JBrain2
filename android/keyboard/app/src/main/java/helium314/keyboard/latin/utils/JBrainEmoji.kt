// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin.utils

import android.content.Context
import helium314.keyboard.keyboard.emoji.SupportedEmojis
import helium314.keyboard.latin.dictionary.Dictionary
import helium314.keyboard.latin.suggestions.SuggestedWordInfo
import java.util.Locale

/**
 * JBrain Keyboard: an emoji for the word being typed, as Gboard offers one (lol → 😂), from
 * `assets/jbrain/emoji_en.tsv` (`emoji/build_emoji_words.py` builds it from Unicode's emoji
 * names and tags). HeliBoard's own emoji suggestions need an emoji dictionary downloaded by
 * hand, which this keyboard, with no internet permission, never gets.
 */
object JBrainEmoji {
    private const val ASSET = "jbrain/emoji_en.tsv"

    /** The strip's right-hand slot: SuggestionStripLayoutHelper puts index 1 in the middle, 2 to
     * its left and 3 to its right, the typed word at 0 left out while typing. */
    const val SLOT = 3

    /** How many of a word's emoji join the suggestions: one in the strip, the rest under the long press. */
    private const val OFFERED = 3

    @Volatile private var words: Map<String, List<String>>? = null

    fun forWord(context: Context, word: String, locale: Locale): List<String> {
        if (locale.language != "en") return emptyList()
        val table = words ?: load(context).also { words = it }
        return lookup(table, word).filterNot(SupportedEmojis::isUnsupported).take(OFFERED)
    }

    private fun load(context: Context): Map<String, List<String>> =
        runCatching { context.assets.open(ASSET).reader().useLines { parse(it) } }
            .onFailure { Log.w("JBrainEmoji", "no emoji list", it) }
            .getOrDefault(emptyMap())

    fun parse(lines: Sequence<String>): Map<String, List<String>> =
        lines.mapNotNull { line ->
            val tab = line.indexOf('\t')
            if (tab <= 0) null else line.substring(0, tab) to line.substring(tab + 1).split(' ').filter { it.isNotEmpty() }
        }.toMap()

    /** The word in any case, or without a possessive ending (dog's). Plurals are in the list
     * under their own spelling: stripping an "s" here made "his" into "hi" (👋). */
    fun lookup(table: Map<String, List<String>>, word: String): List<String> {
        val plain = word.lowercase(Locale.ROOT).trimEnd('\'', '’')
        if (plain.length < 2) return emptyList()
        table[plain]?.let { return it }
        for (ending in listOf("'s", "’s")) {
            if (plain.length > ending.length + 1 && plain.endsWith(ending))
                table[plain.dropLast(ending.length)]?.let { return it }
        }
        return emptyList()
    }

    /**
     * Puts [emoji] into [suggestions] from [SLOT] on (or at the end of a shorter list), so the
     * first shows to the right of the words. A list that already shows an emoji in the strip (from
     * an emoji dictionary of the owner's) is left alone, and so is one with no word in the middle.
     */
    fun place(suggestions: MutableList<SuggestedWordInfo>, emoji: List<String>) {
        if (emoji.isEmpty() || suggestions.size < 2) return
        val at = minOf(SLOT, suggestions.size)
        if (suggestions.subList(1, minOf(SLOT + 1, suggestions.size)).any { it.isEmoji }) return
        val known = suggestions.mapTo(HashSet()) { it.word }
        emoji.filter { it !in known }.asReversed().forEach { suggestions.add(at, info(it)) }
    }

    private fun info(emoji: String) = SuggestedWordInfo(
        emoji, "", 0, SuggestedWordInfo.KIND_SHORTCUT, Dictionary.DICTIONARY_USER_TYPED,
        SuggestedWordInfo.NOT_AN_INDEX, SuggestedWordInfo.NOT_A_CONFIDENCE
    )
}
