// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import helium314.keyboard.latin.dictionary.Dictionary
import helium314.keyboard.latin.suggestions.SuggestedWordInfo
import helium314.keyboard.latin.utils.JBrainEmoji
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class JBrainEmojiTest {
    private val asset by lazy {
        File("src/main/assets/jbrain/emoji_en.tsv").useLines { JBrainEmoji.parse(it) }
    }

    private fun word(w: String) = SuggestedWordInfo(
        w, "", 100, SuggestedWordInfo.KIND_CORRECTION, Dictionary.DICTIONARY_USER_TYPED,
        SuggestedWordInfo.NOT_AN_INDEX, SuggestedWordInfo.NOT_A_CONFIDENCE
    )

    @Test fun commonWordsLeadWithTheEmojiPeopleMean() {
        assertEquals("😂", JBrainEmoji.lookup(asset, "Lol").first())
        assertEquals("😊", JBrainEmoji.lookup(asset, "happy").first())
        assertEquals("❤️", JBrainEmoji.lookup(asset, "love").first())
        assertEquals("🍕", JBrainEmoji.lookup(asset, "pizza").first())
        assertEquals("🚗", JBrainEmoji.lookup(asset, "car").first())
    }

    @Test fun everyWordHasAtMostFourEmoji() {
        assertTrue(asset.isNotEmpty())
        assertTrue(asset.values.all { it.size in 1..4 })
        assertEquals("🚗", JBrainEmoji.lookup(asset, "car").first())
    }

    @Test fun theWordsTooCommonToCarryOneHaveNone() {
        listOf("the", "and", "you", "us", "it", "a").forEach {
            assertEquals(it, emptyList<String>(), JBrainEmoji.lookup(asset, it))
        }
    }

    @Test fun pluralsAreListedAndPossessivesFindTheirWord() {
        assertEquals("🍕", JBrainEmoji.lookup(asset, "Pizzas").first())
        assertEquals("❤️", JBrainEmoji.lookup(asset, "loves").first())
        val table = mapOf("dog" to listOf("🐕"), "hi" to listOf("👋"))
        assertEquals(listOf("🐕"), JBrainEmoji.lookup(table, "dog's"))
        assertEquals(emptyList<String>(), JBrainEmoji.lookup(table, "s"))
        // Not "hi" with an s.
        assertEquals(emptyList<String>(), JBrainEmoji.lookup(table, "his"))
        assertEquals(emptyList<String>(), JBrainEmoji.lookup(asset, "his"))
        assertEquals(emptyList<String>(), JBrainEmoji.lookup(asset, "means"))
    }

    @Test fun aMansOrAWomansTakeIsOfferedForItsOwnNameOnly() {
        assertTrue(asset.getValue("shrug").none { "\u200d\u2640" in it || "\u200d\u2642" in it })
    }

    @Test fun parseSkipsBrokenLines() {
        val table = JBrainEmoji.parse(sequenceOf("lol\t😂 🤣", "", "\t😂", "nothing"))
        assertEquals(mapOf("lol" to listOf("😂", "🤣")), table)
    }

    // The strip puts index 1 in the middle, 2 to its left and 3 to its right.
    @Test fun theFirstEmojiTakesTheRightHandSlot() {
        val list = mutableListOf(word("Lol"), word("Lol"), word("Lil"), word("Look"), word("All"))
        JBrainEmoji.place(list, listOf("😂", "🤣"))
        assertEquals(listOf("Lol", "Lol", "Lil", "😂", "🤣", "Look", "All"), list.map { it.word })
    }

    @Test fun aShortListTakesTheEmojiAtItsEnd() {
        val list = mutableListOf(word("Lol"), word("Lol"))
        JBrainEmoji.place(list, listOf("😂"))
        assertEquals(listOf("Lol", "Lol", "😂"), list.map { it.word })
    }

    @Test fun anEmojiAlreadyShowingIsLeftAlone() {
        val list = mutableListOf(word("lol"), word("lol"), word("😂"), word("Lil"))
        JBrainEmoji.place(list, listOf("🤣"))
        assertEquals(listOf("lol", "lol", "😂", "Lil"), list.map { it.word })
    }

    @Test fun anEmojiFurtherDownIsNotOfferedTwice() {
        val list = mutableListOf(word("lol"), word("lol"), word("Lil"), word("Look"), word("🤣"))
        JBrainEmoji.place(list, listOf("😂", "🤣"))
        assertEquals(listOf("lol", "lol", "Lil", "😂", "Look", "🤣"), list.map { it.word })
    }
}
