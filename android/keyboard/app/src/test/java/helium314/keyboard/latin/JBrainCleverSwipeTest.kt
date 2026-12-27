// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import ai.onnxruntime.OrtEnvironment
import helium314.keyboard.latin.utils.JBrainFutoSwipe
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Test
import tribixbite.cleverkeys.swipe.OnnxCtcEmissionModel
import tribixbite.cleverkeys.swipe.ctc.CtcBeamDecoder
import tribixbite.cleverkeys.swipe.ctc.CtcFeaturizer
import tribixbite.cleverkeys.swipe.ctc.CtcLayout
import tribixbite.cleverkeys.swipe.ctc.CtcLexiconTrie
import tribixbite.cleverkeys.swipe.ctc.CtcScoringParams
import java.io.File
import java.util.Locale

/** CleverKeys' model end to end on the JVM, the way JBrainCleverSwipe runs it: the keyboard's
 * layout frame, its word reduction, and a swipe drawn through the keys. Needs the model that
 * futo-swipe/build.sh fetches, so it is skipped before a first build. */
class JBrainCleverSwipeTest {
    private val model = File("../futo-swipe/out/assets/cleverkeys_swipe/ctc_swipe_encoder.onnx")
    private val rows = listOf("qwertyuiop", "asdfghjkl", "zxcvbnm")
    private val keys = rows.flatMapIndexed { r, row ->
        row.mapIndexed { i, c -> JBrainFutoSwipe.Key(c.code, listOf(0, 50, 150)[r] + i * 100, 40 + r * 150, 100, 150) }
    }

    /** A swipe from key center to key center, 12 points a leg, 15 ms apart. */
    private fun swipe(word: String): Triple<IntArray, IntArray, IntArray> {
        val at = keys.associateBy { it.code.toChar() }
        val xs = ArrayList<Int>(); val ys = ArrayList<Int>()
        word.zipWithNext().forEach { (a, b) ->
            val ka = at.getValue(a); val kb = at.getValue(b)
            for (s in 0 until 12) {
                val f = s / 12.0
                xs.add((ka.x + 50 + f * (kb.x - ka.x)).toInt())
                ys.add((ka.y + 75 + f * (kb.y - ka.y)).toInt())
            }
        }
        val last = at.getValue(word.last()); xs.add(last.x + 50); ys.add(last.y + 75)
        return Triple(xs.toIntArray(), ys.toIntArray(), IntArray(xs.size) { it * 15 })
    }

    @Test fun aSwipeThroughTheKeysReadsAsTheWord() {
        assumeTrue("no model yet (futo-swipe/build.sh)", model.isFile)
        val layout = JBrainFutoSwipe.layoutOf(keys, Locale.ENGLISH)!!
        val vocab = JBrainFutoSwipe.vocabOf(layout.letters, Locale.ENGLISH, sequenceOf(
            "hello" to 200, "help" to 210, "world" to 200, "would" to 230, "keyboard" to 150, "jelly" to 120,
            "the" to 255, "quick" to 180, "brown" to 170, "fox" to 160, "word" to 200, "hell" to 150,
        ))
        val trie = CtcLexiconTrie(layout.letters.toCharArray())
        vocab.words.forEachIndexed { i, w -> trie.insert(w, vocab.freqs[i].toDouble()) }
        val padded = CtcFeaturizer.buildPaddedLayout(CtcLayout(layout.letters.toCharArray(), layout.cx, layout.cy))
        val env = OrtEnvironment.getEnvironment()
        val emitter = OnnxCtcEmissionModel(env, env.createSession(model.readBytes()))
        val params = CtcScoringParams.tunedV2(topK = 4).copy(lambda = CtcScoringParams.LAMBDA_CKDT_SCALE)
        for (word in listOf("hello", "world", "keyboard", "quick", "brown")) {
            val (xs, ys, ts) = swipe(word)
            val path = JBrainFutoSwipe.pathOf(layout, xs, ys, ts, xs.size)
            val found = CtcBeamDecoder.decode(emitter.emit(CtcFeaturizer.featurize(path.x, path.y, path.t), padded), trie, params)
            assertEquals(word, found.first().word)
        }
        emitter.close()
    }
}
