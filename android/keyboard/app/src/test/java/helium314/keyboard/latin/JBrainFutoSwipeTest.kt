// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import helium314.keyboard.latin.utils.JBrainFutoSwipe
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Locale

class JBrainFutoSwipeTest {
    // A QWERTY board as HeliBoard lays it out: 10 keys of 100px a row, rows 150px tall under a 40px
    // strip, the middle row inset half a key, plus keys that aren't letters.
    private val rows = listOf("qwertyuiop", "asdfghjkl", "zxcvbnm")
    private fun qwerty(shifted: Boolean = false): List<JBrainFutoSwipe.Key> {
        val keys = ArrayList<JBrainFutoSwipe.Key>()
        rows.forEachIndexed { r, row ->
            val inset = listOf(0, 50, 150)[r]
            row.forEachIndexed { i, c ->
                val code = if (shifted) c.uppercaseChar().code else c.code
                keys.add(JBrainFutoSwipe.Key(code, inset + i * 100, 40 + r * 150, 100, 150))
            }
        }
        keys.add(JBrainFutoSwipe.Key(-1, 0, 340, 150, 150)) // shift
        keys.add(JBrainFutoSwipe.Key(' '.code, 300, 490, 400, 150))
        keys.add(JBrainFutoSwipe.Key(','.code, 200, 490, 100, 150))
        return keys
    }

    @Test fun lettersComeInCodepointOrderScaledToTheirOwnBox() {
        val layout = JBrainFutoSwipe.layoutOf(qwerty())!!
        assertEquals("abcdefghijklmnopqrstuvwxyz", layout.letters)
        val q = layout.letters.indexOf('q')
        val p = layout.letters.indexOf('p')
        val m = layout.letters.indexOf('m')
        // The same numbers FUTO's own en_qwerty layout uses: q at (0.05, 1/6), p at (0.95, 1/6).
        assertEquals(0.05f, layout.cx[q], 1e-4f)
        assertEquals(1f / 6, layout.cy[q], 1e-4f)
        assertEquals(0.95f, layout.cx[p], 1e-4f)
        assertEquals(0.80f, layout.cx[m], 1e-4f)
        assertEquals(5f / 6, layout.cy[m], 1e-4f)
        assertTrue(layout.isQwerty)
    }

    @Test fun aShiftedBoardIsTheSameLayout() {
        assertEquals(JBrainFutoSwipe.layoutOf(qwerty())!!.key, JBrainFutoSwipe.layoutOf(qwerty(shifted = true))!!.key)
    }

    @Test fun anotherArrangementIsNotQwerty() {
        val azerty = qwerty().map {
            when (it.code) {
                'q'.code -> JBrainFutoSwipe.Key('a'.code, it.x, it.y, it.width, it.height)
                'a'.code -> JBrainFutoSwipe.Key('q'.code, it.x, it.y, it.width, it.height)
                else -> it
            }
        }
        assertFalse(JBrainFutoSwipe.layoutOf(azerty)!!.isQwerty)
    }

    @Test fun aShiftedTurkishBoardKeepsDotlessI() {
        val tr = Locale.forLanguageTag("tr")
        val keys = listOf('I', 'İ', 'A').mapIndexed { i, c -> JBrainFutoSwipe.Key(c.code, i * 100, 0, 100, 100) }
        assertEquals("aiı", JBrainFutoSwipe.layoutOf(keys, tr)!!.letters)
    }

    @Test fun noLettersNoLayout() {
        assertNull(JBrainFutoSwipe.layoutOf(listOf(JBrainFutoSwipe.Key('1'.code, 0, 0, 100, 100))))
    }

    @Test fun aPathIsScaledLikeTheKeysAndTimedFromItsStart() {
        val layout = JBrainFutoSwipe.layoutOf(qwerty())!!
        // From the middle of q to the middle of p.
        val path = JBrainFutoSwipe.pathOf(layout, intArrayOf(50, 950, 0), intArrayOf(115, 115, 0),
            intArrayOf(5000, 5120, 0), 2)
        assertEquals(2, path.x.size)
        assertEquals(layout.cx[layout.letters.indexOf('q')], path.x[0], 1e-4f)
        assertEquals(layout.cx[layout.letters.indexOf('p')], path.x[1], 1e-4f)
        assertEquals(layout.cy[layout.letters.indexOf('q')], path.y[0], 1e-4f)
        assertEquals(0f, path.t[0])
        assertEquals(120f, path.t[1])
    }

    @Test fun wordsAreReducedToTheLettersAndMappedBack() {
        val vocab = JBrainFutoSwipe.vocabOf("abcdefghijklmnopqrstuvwxyz", Locale.ENGLISH, sequenceOf(
            "the" to 230, "don't" to 200, "dont" to 90, "we're" to 180, "were" to 200, "us" to 210, "US" to 150, "I" to 220, "café" to 150, "Jeff" to 120, "e-mail" to 140,
        ))
        val freqs = vocab.words.zip(vocab.freqs.toList()).toMap()
        assertEquals(setOf("the", "dont", "were", "us", "i", "cafe", "jeff", "email"), freqs.keys)
        assertEquals(200f, freqs["dont"])
        // dont is far rarer than don't, so only don't; were and we're are close, so both.
        assertEquals(listOf("don't"), vocab.spellings("dont"))
        assertEquals(listOf("were", "we're"), vocab.spellings("were"))
        assertEquals(listOf("us"), vocab.spellings("us"))
        assertEquals(listOf("I"), vocab.spellings("i"))
        assertEquals(listOf("Jeff"), vocab.spellings("jeff"))
        assertEquals(listOf("e-mail"), vocab.spellings("email"))
        assertEquals(listOf("the"), vocab.spellings("the"))
    }

    @Test fun anAccentTheLayoutLacksIsSwipedAsItsLetter() {
        val vocab = JBrainFutoSwipe.vocabOf("abcdefghijklmnopqrstuvwxyz", Locale.ENGLISH,
            sequenceOf("café" to 150, "naïve" to 120, "straße" to 100))
        assertEquals(setOf("cafe", "naive"), vocab.words.toSet())
        assertEquals(listOf("café"), vocab.spellings("cafe"))
        assertEquals(listOf("naïve"), vocab.spellings("naive"))
    }

    @Test fun tooManyLettersForTheTrieIsNoLayout() {
        // a-z and the Cyrillic а-я: 58 lowercase letters.
        val keys = (('a'..'z') + ('а'..'я')).mapIndexed { i, c -> JBrainFutoSwipe.Key(c.code, i * 10, 0, 10, 10) }
        assertTrue(keys.size > JBrainFutoSwipe.MAX_LETTERS)
        assertNull(JBrainFutoSwipe.layoutOf(keys))
    }

    @Test fun aPathIsMovedIntoTheKeysCoordinatesFirst() {
        val layout = JBrainFutoSwipe.layoutOf(qwerty())!!
        // The view's touch lands 20px right and 30px below where the key detector reads it.
        val path = JBrainFutoSwipe.pathOf(layout, intArrayOf(70, 970), intArrayOf(145, 145), intArrayOf(0, 10), 2, -20, -30)
        assertEquals(layout.cx[layout.letters.indexOf('q')], path.x[0], 1e-4f)
        assertEquals(layout.cy[layout.letters.indexOf('p')], path.y[1], 1e-4f)
    }

    @Test fun aLetterOnTheLayoutKeepsItsWord() {
        val vocab = JBrainFutoSwipe.vocabOf("abcdefghijklmnopqrstuvwxyzé", Locale.FRENCH, sequenceOf("café" to 150))
        assertEquals(listOf("café"), vocab.words.toList())
    }

    @Test fun frequenciesStayInTheDictionarysRange() {
        val vocab = JBrainFutoSwipe.vocabOf("ab", Locale.ENGLISH, sequenceOf("a" to 0, "b" to 999))
        val freqs = vocab.words.zip(vocab.freqs.toList()).toMap()
        assertEquals(1f, freqs["a"])
        assertEquals(255f, freqs["b"])
    }

    @Test
    fun googleIsNoLongerAChoice() {
        val f = JBrainFutoSwipe
        // Set to Google's without its library, or set to nothing: FUTO Swipe.
        assertEquals(f.ENGINE_FUTO, f.pick(f.ENGINE_GOOGLE, futo = true, clever = true))
        assertEquals(f.ENGINE_FUTO, f.pick(null, futo = true, clever = true))
        assertEquals(f.ENGINE_FUTO, f.DEFAULT_ENGINE)
        assertEquals(f.ENGINE_CLEVERKEYS, f.pick(f.ENGINE_CLEVERKEYS, futo = true, clever = true))
        // A choice this APK lacks falls to what it has; Google's only when it has neither.
        assertEquals(f.ENGINE_FUTO, f.pick(f.ENGINE_CLEVERKEYS, futo = true, clever = false))
        assertEquals(f.ENGINE_CLEVERKEYS, f.pick(f.ENGINE_FUTO, futo = false, clever = true))
        assertEquals(f.ENGINE_GOOGLE, f.pick(f.ENGINE_FUTO, futo = false, clever = false))
        // Google's when chosen and its library loaded (2026-12-29: a choice again).
        assertEquals(f.ENGINE_GOOGLE, f.pick(f.ENGINE_GOOGLE, futo = true, clever = true, google = true))
        assertEquals(f.ENGINE_FUTO, f.pick(f.ENGINE_FUTO, futo = true, clever = true, google = true))
    }
}
