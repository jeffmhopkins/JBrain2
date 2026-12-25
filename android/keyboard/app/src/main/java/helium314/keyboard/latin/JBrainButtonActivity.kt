// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.GradientDrawable
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import android.view.WindowManager
import androidx.core.graphics.toColorInt
import helium314.keyboard.keyboard.KeyboardSwitcher
import helium314.keyboard.latin.utils.prefs
import kotlin.math.roundToInt

/** One of the owner's own AI buttons, to change, copy or start afresh: opened by a long press on
 * the button in the bar, or from the keyboard's settings. Its own small window, because a keyboard
 * can't type into a box it draws itself. */
class JBrainButtonActivity : Activity() {
    // Which saved button is open; -1 for one not saved yet (New, Duplicate).
    private var index = -1
    private lateinit var title: TextView
    private lateinit var name: EditText
    private lateinit var instruction: EditText
    private lateinit var delete: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val saved = JBrainAi.buttons(prefs())
        val accent = JBrainAi.accent(prefs())
        index = (savedInstanceState?.getInt(INDEX) ?: intent.getIntExtra(INDEX, -1)).takeIf { it in saved.indices } ?: -1
        title = TextView(this).apply {
            textSize = 22f
            setTextColor(TEXT)
            typeface = Typeface.DEFAULT_BOLD
        }
        // Ids, so a rotation keeps what was typed.
        name = field(android.R.id.text1, R.string.jbrain_custom_name).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_WORDS
            filters = arrayOf(InputFilter.LengthFilter(JBrainAi.MAX_NAME))
            isSingleLine = true
        }
        instruction = field(android.R.id.text2, R.string.jbrain_custom_instruction_hint).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            filters = arrayOf(InputFilter.LengthFilter(JBrainAi.MAX_INSTRUCTION))
            minLines = 3
            gravity = Gravity.TOP or Gravity.START
        }
        if (savedInstanceState == null) saved.getOrNull(index)?.let {
            name.setText(it.name)
            instruction.setText(it.instruction)
        }
        delete = textButton(R.string.jbrain_button_delete, RED) { remove() }
        // Copying and starting afresh are side paths: small and quiet, beside the title.
        val tools = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(title, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            addView(chip(R.string.jbrain_button_duplicate) { duplicate() })
            addView(chip(R.string.jbrain_button_new) { fresh() })
        }
        // Delete on its own at the left, away from Save; Save the one filled button.
        val done = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(delete)
            addView(android.view.View(context), LinearLayout.LayoutParams(0, 1, 1f))
            addView(textButton(android.R.string.cancel, MUTED) { finish() })
            addView(Button(context, null, android.R.attr.borderlessButtonStyle).apply {
                setText(R.string.jbrain_button_save)
                isAllCaps = false
                textSize = 15f
                typeface = Typeface.DEFAULT_BOLD
                setTextColor(accent.icon)
                background = rounded(accent.fill, 20)
                minHeight = dp(44)
                minimumHeight = dp(44)
                setPadding(dp(22), dp(8), dp(22), dp(8))
                setOnClickListener { save() }
            }, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { marginStart = dp(8) })
        }
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(18), dp(20), dp(16))
            background = rounded(SURFACE, 20)
            addView(tools)
            addView(label(R.string.jbrain_button_label_name), spaced(16))
            addView(name, spaced(6))
            addView(label(R.string.jbrain_button_label_instruction), spaced(14))
            addView(instruction, spaced(6))
            addView(done, spaced(18))
        }
        setContentView(ScrollView(this).apply { addView(form) })
        window?.apply {
            setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
            setLayout((resources.displayMetrics.widthPixels * 0.94f).roundToInt(), WRAP_CONTENT)
            // The keyboard stays up: these fields are typed with it, and the app behind keeps its
            // place instead of jumping as the keyboard goes and comes back.
            setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE or WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        }
        show()
        (if (index < 0) name else instruction).let { it.requestFocus(); it.setSelection(it.text.length) }
    }

    override fun onResume() {
        super.onResume()
        open = true
    }

    // Left (Home, another app): with no recents entry there's no way back, so a long press must be
    // free to open a fresh one.
    override fun onStop() {
        if (!isChangingConfigurations) open = false
        super.onStop()
    }

    override fun onDestroy() {
        if (isFinishing) open = false
        super.onDestroy()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putInt(INDEX, index)
    }

    private fun show() {
        title.setText(if (index < 0) R.string.jbrain_button_title_new else R.string.jbrain_button_title_edit)
        // Nothing saved to delete yet: hidden, not greyed, so the row doesn't offer it.
        delete.visibility = if (index >= 0) android.view.View.VISIBLE else android.view.View.INVISIBLE
    }

    /** The open one as a new button, its name marked so the two tell apart; saved only on Save. */
    private fun duplicate() {
        index = -1
        // The name is cut to make room, so " copy" always shows.
        val room = JBrainAi.MAX_NAME - getString(R.string.jbrain_button_copy_of, "").length
        name.setText(getString(R.string.jbrain_button_copy_of, name.text.toString().trim().take(room).trimEnd()))
        name.setSelection(name.text.length)
        show()
    }

    private fun fresh() {
        index = -1
        name.text.clear()
        instruction.text.clear()
        name.requestFocus()
        show()
    }

    private fun save() {
        val button = JBrainAi.Button(name.text.toString().trim(), instruction.text.toString().trim())
        if (button.name.isEmpty() || button.instruction.isEmpty()) return say(R.string.jbrain_button_needs_both)
        val all = JBrainAi.buttons(prefs()).toMutableList()
        if (index in all.indices) all[index] = button
        else if (all.size >= JBrainAi.MAX_BUTTONS) return say(R.string.jbrain_button_full)
        else all += button
        store(all)
    }

    private fun remove() {
        val all = JBrainAi.buttons(prefs()).toMutableList()
        if (index in all.indices) all.removeAt(index)
        store(all)
    }

    private fun store(all: List<JBrainAi.Button>) {
        JBrainAi.save(prefs(), all)
        // The bar is built afresh with the keyboard, so it shows the change on the way back.
        KeyboardSwitcher.getInstance().setThemeNeedsReload()
        finish()
    }

    private fun say(words: Int) = Toast.makeText(this, words, Toast.LENGTH_SHORT).show()

    private fun label(words: Int) = TextView(this).apply {
        setText(words)
        textSize = 13f
        setTextColor(MUTED)
        typeface = Typeface.DEFAULT_BOLD
    }

    private fun field(id: Int, hint: Int) = EditText(this).apply {
        this.id = id
        setHint(hint)
        textSize = 16f
        setTextColor(TEXT)
        setHintTextColor(HINT)
        // Outlined as well as filled: the fill alone barely shows on the dialog.
        background = rounded(FIELD, 12).apply { setStroke(dp(1), LINE) }
        setPadding(dp(14), dp(12), dp(14), dp(12))
        layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT)
    }

    private fun textButton(words: Int, color: Int, tapped: () -> Unit) =
        Button(this, null, android.R.attr.borderlessButtonStyle).apply {
            setText(words)
            isAllCaps = false
            textSize = 15f
            setTextColor(color)
            setOnClickListener { tapped() }
        }

    private fun chip(words: Int, tapped: () -> Unit) = Button(this, null, android.R.attr.borderlessButtonStyle).apply {
        setText(words)
        isAllCaps = false
        textSize = 13f
        setTextColor(TEXT)
        background = GradientDrawable().apply {
            cornerRadius = dp(16).toFloat()
            setStroke(dp(1), LINE)
        }
        minHeight = dp(36)
        minimumHeight = dp(36)
        minWidth = 0
        minimumWidth = 0
        setPadding(dp(12), dp(6), dp(12), dp(6))
        // Wrapped, not fixed: a large font size would clip a fixed height.
        layoutParams = LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { marginStart = dp(6) }
        setOnClickListener { tapped() }
    }

    private fun rounded(color: Int, radius: Int) = GradientDrawable().apply {
        cornerRadius = dp(radius).toFloat()
        setColor(color)
    }

    private fun spaced(top: Int) = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(top) }

    private fun dp(n: Int) = (n * resources.displayMetrics.density).roundToInt()

    companion object {
        private const val INDEX = "index"
        // The keyboard's own dark colors (its JBrain theme), so the editor reads as part of it.
        private val SURFACE = "#1E1F22".toColorInt()
        private val FIELD = "#2B2D31".toColorInt()
        private val LINE = "#72767E".toColorInt()
        private val TEXT = "#E3E3E3".toColorInt()
        private val MUTED = "#A8ABB2".toColorInt()
        private val HINT = "#9A9EA6".toColorInt()
        private val RED = "#F2B8B5".toColorInt()
        // A long press on a button in this window's own keyboard would replace it, unsaved edits and all.
        private var open = false

        /** From the keyboard (no activity of its own under it), so in a task of its own. */
        fun open(context: Context, index: Int) {
            if (open) return
            context.startActivity(
                Intent(context, JBrainButtonActivity::class.java)
                    .putExtra(INDEX, index)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
            )
        }
    }
}
