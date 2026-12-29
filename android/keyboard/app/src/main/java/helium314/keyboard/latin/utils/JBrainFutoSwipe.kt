// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin.utils

import android.content.Context
import android.content.SharedPreferences
import android.provider.UserDictionary
import com.android.inputmethod.latin.BinaryDictionary
import helium314.keyboard.keyboard.Keyboard
import androidx.core.os.UserManagerCompat
import helium314.keyboard.latin.BuildConfig
import helium314.keyboard.latin.NgramContext
import helium314.keyboard.latin.common.ComposedData
import helium314.keyboard.latin.dictionary.Dictionary
import helium314.keyboard.latin.dictionary.DictionaryFactory
import helium314.keyboard.latin.dictionary.DictionaryInfoUtils
import helium314.keyboard.latin.suggestions.SuggestedWordInfo
import helium314.keyboard.latin.suggestions.SuggestedWords
import helium314.keyboard.latin.suggestions.SuggestionResults
import org.futo.ml.inference.SwipeDecoder
import helium314.keyboard.keyboard.PointerTracker
import java.io.File
import java.text.Normalizer
import java.util.Locale
import java.util.concurrent.Executors

/** FUTO Swipe, the second swipe engine (CleverKeys' is the third, [JBrainCleverSwipe]): open models (FUTO Model Weights License 1.0, which asks for
 * the "Powered by FUTO Swipe" line under Gesture typing) run by FUTO's GPL-3.0 library, both packed
 * in this APK by futo-swipe/build.sh. It reads a swipe as letters and walks a trie of the keyboard's
 * own dictionary words, so it knows what typing knows; Google's library stays the other choice.
 * Everything runs on the phone. */
object JBrainFutoSwipe {
    const val PREF_ENGINE = "jbrain_swipe_engine"
    // Google's library, a choice again when it is loaded (2026-12-29): until then every swipe had
    // gone to it whatever was chosen (Suggest.swipeEngine), so it is the one the owner knew.
    const val ENGINE_GOOGLE = "google"
    const val ENGINE_FUTO = "futo"
    const val ENGINE_CLEVERKEYS = "cleverkeys" // JBrainCleverSwipe
    const val DEFAULT_ENGINE = ENGINE_FUTO

    private const val TAG = "JBrainFutoSwipe"
    private const val ASSETS = "futo_swipe"
    private const val ENCODER = "honorable_sturgeon/model_fp32.pte"
    // Trained on QWERTY English alone, so only offered to that layout and language.
    private const val DECODER = "magic_macaw/model_fp32.pte"
    private const val LM = "hungry_jellyfish/context_lm.pte"
    private const val LM_VOCAB = "hungry_jellyfish/vocab.txt"
    private const val TOP_K = 6
    const val MAX_LETTERS = 48
    // Spellings offered for one set of letters (its, it's); the engine ranks letters, not spellings.
    private const val SPELLINGS = 2
    private const val RETRY_MS = 60_000L
    private const val RARER = 40 // on the dictionary's 0-255 scale
    // The strip ranks by score; these keep the engine's order and sit well above the floor
    // Suggest drops as garbage.
    private const val SCORE_TOP = 1_000_000
    private val SOURCE = Dictionary.PhonyDictionary(Dictionary.TYPE_MAIN)

    private var bundled: Boolean? = null

    /** Whether this APK carries FUTO Swipe (a build without futo-swipe/build.sh's output does not). */
    @JvmStatic
    fun isBundled(context: Context): Boolean = bundled ?: runCatching {
        context.assets.list(ASSETS)?.contains(ENCODER.substringBefore('/')) == true
    }.getOrDefault(false).also { bundled = it }

    /** The engine that runs: the one chosen when this APK and phone have it (Google's when its
     * library loaded), else FUTO Swipe. */
    @JvmStatic
    fun engine(context: Context, prefs: SharedPreferences): String =
        pick(prefs.getString(PREF_ENGINE, DEFAULT_ENGINE), isBundled(context), JBrainCleverSwipe.isBundled(context),
            JniUtils.sHaveGoogleGestureLib)

    @JvmStatic
    fun pick(chosen: String?, futo: Boolean, clever: Boolean, google: Boolean = false): String = when {
        chosen == ENGINE_GOOGLE && google -> ENGINE_GOOGLE
        chosen == ENGINE_CLEVERKEYS && clever -> ENGINE_CLEVERKEYS
        futo -> ENGINE_FUTO
        clever -> ENGINE_CLEVERKEYS
        else -> ENGINE_GOOGLE
    }

    /** Keys as the engine wants them: the layout's letters, lowercase, in codepoint order (the
     * decoder's own order for a-z), with centers scaled so the letter keys span 0..1 each way. */
    class Layout(val letters: String, val cx: FloatArray, val cy: FloatArray,
                 val left: Float, val top: Float, val width: Float, val height: Float) {
        /** QWERTY a-z: its top row, left to right, reads qwertyuiop. */
        val isQwerty: Boolean get() {
            if (letters != "abcdefghijklmnopqrstuvwxyz") return false
            val topRow = cy.min()
            return letters.indices.filter { cy[it] - topRow < 0.1f }.sortedBy { cx[it] }
                .joinToString("") { letters[it].toString() } == "qwertyuiop"
        }
        val key = letters + cx.joinToString { "%.3f".format(Locale.ROOT, it) } +
            cy.joinToString { "%.3f".format(Locale.ROOT, it) }
    }

    class Key(val code: Int, val x: Int, val y: Int, val width: Int, val height: Int)

    @JvmStatic
    fun layoutOf(keys: List<Key>, locale: Locale = Locale.ROOT): Layout? {
        // Lowercased for the language: a shifted Turkish İ and I are two letters, i and ı.
        val letters = keys.filter { Character.isLetter(it.code) && it.width > 0 && it.height > 0 }
            .groupBy { String(Character.toChars(it.code)).lowercase(locale).codePointAt(0) }.mapValues { it.value.first() }
            .toSortedMap()
        // The library's trie holds at most 48 letters a node (trie.hpp MAX_CHARS).
        if (letters.size < 2 || letters.size > MAX_LETTERS) return null
        val left = letters.values.minOf { it.x }.toFloat()
        val top = letters.values.minOf { it.y }.toFloat()
        val width = letters.values.maxOf { it.x + it.width } - left
        val height = letters.values.maxOf { it.y + it.height } - top
        if (width <= 0f || height <= 0f) return null
        val ks = letters.values.toList()
        return Layout(
            letters.keys.joinToString("") { String(Character.toChars(it)) },
            FloatArray(ks.size) { (ks[it].x + ks[it].width / 2f - left) / width },
            FloatArray(ks.size) { (ks[it].y + ks[it].height / 2f - top) / height },
            left, top, width, height,
        )
    }

    /** The words the trie holds, reduced to the layout's letters, and the word each stands for. */
    class Vocab(val letters: String, val locale: Locale, val words: Array<String>, val freqs: FloatArray,
                private val spellings: Map<String, List<String>>) {
        /** The words these letters spell, commonest first (were, we're). */
        fun spellings(alpha: String): List<String> = spellings[alpha] ?: listOf(alpha)
    }

    /** [entries] are (word, 0-255 probability). A letter the layout lacks is swiped as its base
     * letter when the layout has that (é as e), else the word can't be swiped and is left out;
     * apostrophes and hyphens are skipped over, as swiping does. For two
     * words with the same letters (were, we're) both are offered, the commoner first. */
    @JvmStatic
    fun vocabOf(letters: String, locale: Locale, entries: Sequence<Pair<String, Int>>): Vocab {
        val allowed = letters.codePoints().toArray().toHashSet()
        val all = HashMap<String, HashMap<String, Int>>()
        for ((word, freq) in entries) {
            val sb = StringBuilder()
            var ok = true
            for (cp in word.lowercase(locale).codePoints()) {
                when {
                    cp in allowed -> sb.appendCodePoint(cp)
                    cp == '\''.code || cp == '’'.code || cp == '-'.code -> {}
                    else -> {
                        // é on a layout without it is swiped as e, as Gboard does.
                        val base = Normalizer.normalize(String(Character.toChars(cp)), Normalizer.Form.NFD)
                            .codePoints().filter { Character.getType(it) != Character.NON_SPACING_MARK.toInt() }.toArray()
                        if (base.isNotEmpty() && base.all { it in allowed }) base.forEach { sb.appendCodePoint(it) }
                        else { ok = false; break }
                    }
                }
            }
            if (!ok || sb.isEmpty()) continue
            val alpha = sb.toString()
            val forms = all.getOrPut(alpha) { HashMap(2) }
            if (freq > (forms[word] ?: -1)) forms[word] = freq
        }
        val words = all.keys.toTypedArray()
        val freqs = FloatArray(words.size) { all.getValue(words[it]).values.max().coerceIn(1, 255).toFloat() }
        // A second spelling is offered only when it is a different word (us, not US) and not much
        // rarer than the first, so it doesn't push the engine's own second guess down the strip.
        val spellings = all.mapValues { (_, forms) ->
            val sorted = forms.entries.sortedByDescending { it.value }
            val top = sorted.first()
            listOf(top.key) + sorted.drop(1).filter {
                top.value - it.value < RARER && !it.key.equals(top.key, ignoreCase = true)
            }.map { it.key }
        }.filter { (alpha, forms) -> forms.size > 1 || forms[0] != alpha }
        return Vocab(letters, locale, words, freqs, spellings)
    }

    /** Points moved into the keys' coordinates (as KeyDetector moves a touch: [dx], [dy]), scaled
     * to the letter keys' box, and timed from the swipe's first point. */
    @JvmStatic
    fun pathOf(layout: Layout, xs: IntArray, ys: IntArray, times: IntArray, n: Int, dx: Int = 0, dy: Int = 0): SwipeDecoder.SwipeSeg {
        val t0 = times[0]
        return SwipeDecoder.SwipeSeg(
            FloatArray(n) { (xs[it] + dx - layout.left) / layout.width },
            FloatArray(n) { (ys[it] + dy - layout.top) / layout.height },
            FloatArray(n) { (times[it] - t0).toFloat() },
        )
    }

    private val builder = Executors.newSingleThreadExecutor()
    private var decoder: SwipeDecoder? = null
    // When the engine last failed to start; it stops every swipe for RETRY_MS.
    private var failedAt = 0L
    private val failed get() = failedAt != 0L && System.currentTimeMillis() - failedAt < RETRY_MS
    // When a language's words last failed to build; only that language waits.
    private val buildFailedAt = HashMap<Pair<String, Locale>, Long>()
    private var dir: File? = null
    private var vocab: Vocab? = null
    private var building: Pair<String, Locale>? = null
    private var trie = 0L
    private var modeKey: String? = null
    // Swipe updates come many times a swipe on the same keyboard.
    private var layoutFor: Keyboard? = null
    private var layoutLocale: Locale? = null
    private var lastLayout: Layout? = null

    /** Suggestions for a swipe, or null until the engine and its words are ready (Suggest then asks
     * the dictionaries as before). The first call for a language starts building its words. */
    @JvmStatic
    fun suggestions(context: Context, composed: ComposedData, ngramContext: NgramContext, keyboard: Keyboard,
                    locale: Locale): SuggestionResults? = synchronized(this) {
        val pointers = composed.mInputPointers
        val n = pointers.pointerSize
        // Its files live in credential-encrypted storage, which a locked phone can't read yet.
        if (n < 2 || failed || !UserManagerCompat.isUserUnlocked(context)) return@synchronized null
        val layout = (if (layoutFor === keyboard && layoutLocale == locale) lastLayout else null)
            ?: layoutOf(keyboard.sortedKeys.map { Key(it.code, it.x, it.y, it.width, it.height) }, locale).also {
                layoutFor = keyboard
                layoutLocale = locale
                lastLayout = it
            } ?: return@synchronized null
        val words = vocab?.takeIf { it.letters == layout.letters && it.locale == locale }
        if (words == null) {
            startBuilding(context, layout.letters, locale)
            return@synchronized null
        }
        val engine = decoder ?: return@synchronized null
        val english = locale.language == "en"
        val wantDecoder = layout.isQwerty && english
        val key = layout.key + wantDecoder + english + trie
        if (key != modeKey) {
            val base = dir ?: return@synchronized null
            val ok = engine.setMode(
                letters = layout.letters, cx = layout.cx, cy = layout.cy,
                tries = longArrayOf(nativeITrie(trie)),
                decoderPath = if (wantDecoder) File(base, DECODER).path else "",
                lmModelPath = if (english) File(base, LM).path else "",
                lmVocabPath = if (english) File(base, LM_VOCAB).path else null,
            )
            if (!ok) {
                Log.w(TAG, "the engine refused the layout")
                return@synchronized null
            }
            modeKey = key
        }
        engine.setContext(previousWords(ngramContext))
        val path = pathOf(layout, pointers.xCoordinates, pointers.yCoordinates, pointers.times, n,
            PointerTracker.sJBrainTouchCorrectionX, PointerTracker.sJBrainTouchCorrectionY)
        val found = runCatching { engine.recognize(path.x, path.y, path.t, topK = TOP_K) }
            .onFailure { Log.w(TAG, "recognize failed", it) }.getOrNull() ?: return@synchronized null
        val results = SuggestionResults(SuggestedWords.MAX_SUGGESTIONS, ngramContext, false)
        found.forEachIndexed { i, r ->
            words.spellings(r.word).take(SPELLINGS).forEachIndexed { j, word ->
                results.add(SuggestedWordInfo(word, "", SCORE_TOP - i * SPELLINGS - j,
                    SuggestedWordInfo.KIND_CORRECTION, SOURCE, SuggestedWordInfo.NOT_AN_INDEX,
                    SuggestedWordInfo.NOT_A_CONFIDENCE))
            }
        }
        results
    }

    /** Oldest first, as the context model reads a sentence. */
    private fun previousWords(ngramContext: NgramContext): List<String> =
        (3 downTo 1).mapNotNull { ngramContext.getNthPrevWord(it)?.toString() }

    private fun startBuilding(context: Context, letters: String, locale: Locale) {
        if (building == letters to locale) return
        buildFailedAt[letters to locale]?.let { if (System.currentTimeMillis() - it < RETRY_MS) return }
        building = letters to locale
        val app = context.applicationContext
        builder.execute {
            // The engine first: opening it loads the library the trie is built in.
            if (synchronized(this) { decoder == null && !failed }) {
                val opened = runCatching { open(app) }
                    .onFailure { Log.w(TAG, "could not start FUTO Swipe", it) }.getOrNull()
                synchronized(this) {
                    decoder = opened
                    failedAt = if (opened == null) System.currentTimeMillis() else 0L
                }
            }
            val made = if (synchronized(this) { decoder == null }) null else runCatching { build(app, letters, locale) }
                .onFailure { Log.w(TAG, "could not build FUTO Swipe's words", it) }.getOrNull()
            synchronized(this) {
                if (made != null && building == letters to locale) {
                    if (trie != 0L) nativeFreeTrie(trie)
                    trie = made.second
                    vocab = made.first
                    modeKey = null
                } else if (made != null) {
                    nativeFreeTrie(made.second) // another language was asked for meanwhile
                }
                // A failed build waits RETRY_MS before that language tries again, so a broken
                // dictionary isn't read on every swipe.
                if (made == null && decoder != null) buildFailedAt[letters to locale] = System.currentTimeMillis()
                else buildFailedAt.remove(letters to locale)
                if (building == letters to locale) building = null
            }
        }
    }

    private fun build(context: Context, letters: String, locale: Locale): Pair<Vocab, Long> {
        // A language without a main dictionary still swipes the personal dictionary's words.
        val words = vocabOf(letters, locale, mainWords(context, locale) + personalWords(context, locale))
        check(words.words.isNotEmpty()) { "no words for $locale" }
        val handle = nativeNewTrie(letters, words.words, words.freqs)
        check(handle != 0L) { "trie" }
        Log.i(TAG, "${words.words.size} words for $locale")
        return words to handle
    }

    /** The main dictionary typing uses for [locale]: the owner's own if they added one. */
    @JvmStatic
    fun mainWords(context: Context, locale: Locale): Sequence<Pair<String, Int>> {
        val (extracted, inAssets) = DictionaryFactory.getAvailableDictsForLocale(locale, context, false)
        val file = extracted.filter { it.name.substringBefore("_").substringBefore(".") == Dictionary.TYPE_MAIN }
            .sortedBy { !it.name.endsWith(DictionaryInfoUtils.USER_DICTIONARY_SUFFIX) }.firstOrNull()
            ?: inAssets.firstOrNull { it.startsWith(DictionaryInfoUtils.MAIN_DICT_PREFIX) }
                ?.let { DictionaryInfoUtils.extractAssetsDictionary(it, locale, context) }
            ?: return emptySequence()
        val dict = BinaryDictionary(file.absolutePath, 0, file.length(), false, locale, Dictionary.TYPE_MAIN, false)
        val out = ArrayList<Pair<String, Int>>()
        try {
            if (!dict.isValidDictionary) return emptySequence()
            var token = 0
            do {
                val next = dict.getNextWordProperty(token)
                val p = next.mWordProperty
                if (p != null && !p.mIsNotAWord && !p.mIsBeginningOfSentence)
                    out.add(p.mWord to p.mProbabilityInfo.mProbability)
                token = next.mNextToken
            } while (token != 0)
        } finally {
            dict.close()
        }
        return out.asSequence()
    }

    /** The personal dictionary's words, which the owner added on purpose, so offered as common words. */
    @JvmStatic
    fun personalWords(context: Context, locale: Locale): Sequence<Pair<String, Int>> = runCatching {
        val out = ArrayList<Pair<String, Int>>()
        context.contentResolver.query(UserDictionary.Words.CONTENT_URI,
            arrayOf(UserDictionary.Words.WORD, UserDictionary.Words.LOCALE), null, null, null)?.use { c ->
            while (c.moveToNext()) {
                val word = c.getString(0) ?: continue
                val wordLocale = c.getString(1)
                if (wordLocale.isNullOrEmpty() || wordLocale.substringBefore('_') == locale.language)
                    out.add(word to 220)
            }
        }
        out.asSequence()
    }.getOrDefault(emptySequence())

    /** The models as files (the engine opens them by path), copied out of the APK once per version. */
    private fun open(context: Context): SwipeDecoder {
        val base = File(context.noBackupFilesDir, "$ASSETS/${BuildConfig.VERSION_CODE}")
        if (!File(base, ".done").isFile) {
            context.noBackupFilesDir.resolve(ASSETS).deleteRecursively()
            copyAssets(context, ASSETS, base)
            File(base, ".done").createNewFile()
        }
        dir = base
        return SwipeDecoder(File(base, ENCODER).path, topK = TOP_K)
    }

    private fun copyAssets(context: Context, from: String, into: File) {
        val children = context.assets.list(from).orEmpty()
        if (children.isEmpty()) {
            into.parentFile?.mkdirs()
            context.assets.open(from).use { input -> into.outputStream().use { input.copyTo(it) } }
            return
        }
        into.mkdirs()
        children.forEach { copyAssets(context, "$from/$it", File(into, it)) }
    }

    @JvmStatic private external fun nativeNewTrie(letters: String, words: Array<String>, freqs: FloatArray): Long
    @JvmStatic private external fun nativeITrie(handle: Long): Long
    @JvmStatic private external fun nativeFreeTrie(handle: Long)
}
