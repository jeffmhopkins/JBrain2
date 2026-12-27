// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.annotation.SuppressLint
import android.content.Context
import android.content.SharedPreferences
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.inputmethod.BaseInputConnection
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputConnection
import android.widget.EditText
import androidx.core.content.edit

/** The Ask box's field: typed into by this keyboard itself (LatinIME turns its keys here while it
 * is open), so it tells LatinIME where its cursor is, as an app's field would. */
@SuppressLint("ViewConstructor", "AppCompatCustomView")
class JBrainAskField(context: Context, private val ime: LatinIME, private val sent: (String) -> Unit) : EditText(context) {
    private var lastStart = 0
    private var lastEnd = 0
    // EditText's own constructor moves the selection before [ime] is set: those moves are its own.
    private var built = false

    init {
        inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
        imeOptions = EditorInfo.IME_ACTION_SEND
        // Wraps onto up to four lines so a long ask can be read back; Enter still sends (below).
        isSingleLine = false
        setHorizontallyScrolling(false)
        maxLines = 4
        // Never asks for a keyboard of its own: this keyboard is already up, and is the one typing.
        showSoftInputOnFocus = false
        setOnEditorActionListener { _, _, _ -> send(); true }
        built = true
        addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
            // Enter in an app's multi-line field types a line break here: it sends instead.
            override fun afterTextChanged(s: Editable) {
                val at = s.indexOf('\n')
                if (at >= 0) {
                    s.delete(at, at + 1)
                    send()
                }
            }
        })
    }

    /** A connection that edits this field, for LatinIME to type through. */
    fun connection(): InputConnection = onCreateInputConnection(EditorInfo())

    // After the key that sent it is done with this field: it is closed in the middle of that edit.
    private fun send() {
        post { sent(text.toString().trim()) }
    }

    override fun onSelectionChanged(selStart: Int, selEnd: Int) {
        super.onSelectionChanged(selStart, selEnd)
        if (!built) return
        val t = text ?: return
        ime.jbrainAskMoved(lastStart, lastEnd, selStart, selEnd, BaseInputConnection.getComposingSpanStart(t), BaseInputConnection.getComposingSpanEnd(t))
        lastStart = selStart
        lastEnd = selEnd
    }
}

/** The Ask box's recent instructions, newest first, kept on this phone only. */
object JBrainAskRecent {
    private const val PREF = "jbrain_ask_recent"
    private const val KEEP = 3

    fun all(prefs: SharedPreferences): List<String> =
        // Deduplicated on reading too, for the pairs kept before [same] did it.
        prefs.getString(PREF, null)?.split('\n')?.filter { it.isNotBlank() }?.distinctBy(::key).orEmpty()

    fun add(prefs: SharedPreferences, said: String) {
        val one = said.replace('\n', ' ').trim()
        if (one.isEmpty()) return
        val next = (listOf(one) + all(prefs).filter { !same(it, one) }).take(KEEP)
        prefs.edit { putString(PREF, next.joinToString("\n")) }
    }

    /** One ask said twice, but for its capitals, punctuation or spacing ("Write me a haiku" and
     * "write me a haiku."): kept once, as said last. */
    fun same(a: String, b: String): Boolean = key(a) == key(b)

    private fun key(said: String) = said.lowercase().filter { it.isLetterOrDigit() }
}
