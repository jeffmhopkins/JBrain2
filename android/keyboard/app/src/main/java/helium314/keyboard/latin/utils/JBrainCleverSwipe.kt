// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin.utils

import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import androidx.core.os.UserManagerCompat
import helium314.keyboard.keyboard.Keyboard
import helium314.keyboard.keyboard.PointerTracker
import helium314.keyboard.latin.NgramContext
import helium314.keyboard.latin.common.ComposedData
import helium314.keyboard.latin.dictionary.Dictionary
import helium314.keyboard.latin.suggestions.SuggestedWordInfo
import helium314.keyboard.latin.suggestions.SuggestedWords
import helium314.keyboard.latin.suggestions.SuggestionResults
import tribixbite.cleverkeys.swipe.OnnxCtcEmissionModel
import tribixbite.cleverkeys.swipe.ctc.CtcBeamDecoder
import tribixbite.cleverkeys.swipe.ctc.CtcFeaturizer
import tribixbite.cleverkeys.swipe.ctc.CtcLayout
import tribixbite.cleverkeys.swipe.ctc.CtcLexiconTrie
import tribixbite.cleverkeys.swipe.ctc.CtcScoringParams
import java.util.Locale
import java.util.concurrent.Executors

/** CleverKeys' swipe model, the third swipe engine: CleverKeys' own encoder (trained from scratch
 * on MIT-licensed swipes, GPL-3.0 like this keyboard), run with ONNX Runtime, and CleverKeys' trie
 * beam search (`tribixbite/cleverkeys/swipe`, copied in). It shares FUTO Swipe's frame (letter
 * keys scaled to 0..1) and words ([JBrainFutoSwipe.layoutOf], [JBrainFutoSwipe.vocabOf]), but no
 * code with it. Everything runs on the phone. */
object JBrainCleverSwipe {
    private const val TAG = "JBrainCleverSwipe"
    private const val MODEL = "cleverkeys_swipe/ctc_swipe_encoder.onnx"
    private const val TOP_K = 6
    private const val SCORE_TOP = 1_000_000
    private const val SPELLINGS = 2
    private const val RETRY_MS = 60_000L
    // The keyboard's dictionaries span 0-255, as CleverKeys' CKDT lexicons do; its λ for that scale.
    private val PARAMS = CtcScoringParams.tunedV2(beamWidth = 100, topK = TOP_K)
        .copy(lambda = CtcScoringParams.LAMBDA_CKDT_SCALE)
    private val SOURCE = Dictionary.PhonyDictionary(Dictionary.TYPE_MAIN)

    private var bundled: Boolean? = null

    @JvmStatic
    fun isBundled(context: Context): Boolean = bundled ?: runCatching {
        context.assets.list(MODEL.substringBefore('/'))?.contains(MODEL.substringAfter('/')) == true
    }.getOrDefault(false).also { bundled = it }

    private class Words(val letters: String, val locale: Locale, val trie: CtcLexiconTrie, val vocab: JBrainFutoSwipe.Vocab)

    private val builder = Executors.newSingleThreadExecutor()
    private var model: OnnxCtcEmissionModel? = null
    private var failedAt = 0L
    private val failed get() = failedAt != 0L && System.currentTimeMillis() - failedAt < RETRY_MS
    private val buildFailedAt = HashMap<Pair<String, Locale>, Long>()
    private var words: Words? = null
    private var building: Pair<String, Locale>? = null
    private var layoutFor: Keyboard? = null
    private var layoutLocale: Locale? = null
    private var lastLayout: Pair<JBrainFutoSwipe.Layout, CtcFeaturizer.PaddedLayout>? = null

    /** Suggestions for a swipe, or null until the model and the words are ready. */
    @JvmStatic
    fun suggestions(context: Context, composed: ComposedData, ngramContext: NgramContext, keyboard: Keyboard,
                    locale: Locale): SuggestionResults? = synchronized(this) {
        val pointers = composed.mInputPointers
        val n = pointers.pointerSize
        if (n < 2 || failed || !UserManagerCompat.isUserUnlocked(context)) return@synchronized null
        val (layout, padded) = (if (layoutFor === keyboard && layoutLocale == locale) lastLayout else null)
            ?: layoutOf(keyboard, locale)?.also {
                layoutFor = keyboard
                layoutLocale = locale
                lastLayout = it
            } ?: return@synchronized null
        val ready = words?.takeIf { it.letters == layout.letters && it.locale == locale }
        if (ready == null) {
            startBuilding(context, layout.letters, locale)
            return@synchronized null
        }
        val emitter = model ?: return@synchronized null
        val path = JBrainFutoSwipe.pathOf(layout, pointers.xCoordinates, pointers.yCoordinates, pointers.times, n,
            PointerTracker.sJBrainTouchCorrectionX, PointerTracker.sJBrainTouchCorrectionY)
        val found = runCatching {
            val emissions = emitter.emit(CtcFeaturizer.featurize(path.x, path.y, path.t), padded)
            CtcBeamDecoder.decode(emissions, ready.trie, PARAMS)
        }.onFailure { Log.w(TAG, "decode failed", it) }.getOrNull() ?: return@synchronized null
        val results = SuggestionResults(SuggestedWords.MAX_SUGGESTIONS, ngramContext, false)
        found.take(TOP_K).forEachIndexed { i, c ->
            ready.vocab.spellings(c.word).take(SPELLINGS).forEachIndexed { j, word ->
                results.add(SuggestedWordInfo(word, "", SCORE_TOP - i * SPELLINGS - j,
                    SuggestedWordInfo.KIND_CORRECTION, SOURCE, SuggestedWordInfo.NOT_AN_INDEX,
                    SuggestedWordInfo.NOT_A_CONFIDENCE))
            }
        }
        results
    }

    /** The model's alphabet is one UTF-16 unit a letter, so a layout with a letter outside the
     * basic plane (none of the keyboard's own) isn't offered. Nor is a non-Latin one: this is
     * CleverKeys' Latin encoder, and its other scripts' encoders aren't here, so such a layout
     * gets no suggestions rather than confident nonsense. */
    private fun layoutOf(keyboard: Keyboard, locale: Locale): Pair<JBrainFutoSwipe.Layout, CtcFeaturizer.PaddedLayout>? {
        val layout = JBrainFutoSwipe.layoutOf(
            keyboard.sortedKeys.map { JBrainFutoSwipe.Key(it.code, it.x, it.y, it.width, it.height) }, locale) ?: return null
        if (layout.letters.length != layout.cx.size) return null
        if (!layout.letters.codePoints().allMatch { Character.UnicodeScript.of(it) == Character.UnicodeScript.LATIN }) return null
        val ctc = runCatching { CtcLayout(layout.letters.toCharArray(), layout.cx, layout.cy) }.getOrNull() ?: return null
        return layout to CtcFeaturizer.buildPaddedLayout(ctc)
    }

    private fun startBuilding(context: Context, letters: String, locale: Locale) {
        if (building == letters to locale) return
        buildFailedAt[letters to locale]?.let { if (System.currentTimeMillis() - it < RETRY_MS) return }
        building = letters to locale
        val app = context.applicationContext
        builder.execute {
            if (synchronized(this) { model == null }) {
                val opened = runCatching { open(app) }
                    .onFailure { Log.w(TAG, "could not start CleverKeys' model", it) }.getOrNull()
                synchronized(this) {
                    model = opened
                    failedAt = if (opened == null) System.currentTimeMillis() else 0L
                }
            }
            val made = if (synchronized(this) { model == null }) null else runCatching {
                val vocab = JBrainFutoSwipe.vocabOf(letters, locale,
                    JBrainFutoSwipe.mainWords(app, locale) + JBrainFutoSwipe.personalWords(app, locale))
                check(vocab.words.isNotEmpty()) { "no words for $locale" }
                val trie = CtcLexiconTrie(letters.toCharArray())
                vocab.words.forEachIndexed { i, w -> trie.insert(w, vocab.freqs[i].toDouble()) }
                Log.i(TAG, "${vocab.words.size} words for $locale")
                Words(letters, locale, trie, vocab)
            }.onFailure { Log.w(TAG, "could not build CleverKeys' words", it) }.getOrNull()
            synchronized(this) {
                if (made != null && building == letters to locale) words = made
                if (made == null && model != null) buildFailedAt[letters to locale] = System.currentTimeMillis()
                else buildFailedAt.remove(letters to locale)
                if (building == letters to locale) building = null
            }
        }
    }

    private fun open(context: Context): OnnxCtcEmissionModel {
        val bytes = context.assets.open(MODEL).use { it.readBytes() }
        val env = OrtEnvironment.getEnvironment()
        val options = OrtSession.SessionOptions().apply { setIntraOpNumThreads(1) }
        return OnnxCtcEmissionModel(env, env.createSession(bytes, options))
    }
}
