// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.text.InputFilter
import android.text.InputType
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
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
        index = (savedInstanceState?.getInt(INDEX) ?: intent.getIntExtra(INDEX, -1)).takeIf { it in saved.indices } ?: -1
        title = TextView(this).apply { textSize = 20f; setPadding(0, 0, 0, dp(12)) }
        // Ids, so a rotation keeps what was typed.
        name = EditText(this).apply {
            id = android.R.id.text1
            hint = getString(R.string.jbrain_custom_name)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_WORDS
            filters = arrayOf(InputFilter.LengthFilter(JBrainAi.MAX_NAME))
            isSingleLine = true
        }
        instruction = EditText(this).apply {
            id = android.R.id.text2
            hint = getString(R.string.jbrain_custom_instruction_hint)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            filters = arrayOf(InputFilter.LengthFilter(JBrainAi.MAX_INSTRUCTION))
            minLines = 3
        }
        if (savedInstanceState == null) saved.getOrNull(index)?.let {
            name.setText(it.name)
            instruction.setText(it.instruction)
        }
        delete = button(R.string.jbrain_button_delete) { remove() }
        val tools = row(button(R.string.jbrain_button_duplicate) { duplicate() }, button(R.string.jbrain_button_new) { fresh() }, delete)
        val done = row(button(android.R.string.cancel) { finish() }, button(R.string.jbrain_button_save) { save() })
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(20), dp(24), dp(12))
            addView(title)
            addView(name, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            addView(instruction, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            addView(tools)
            addView(done)
        }
        setContentView(ScrollView(this).apply { addView(form) })
        window?.setLayout((resources.displayMetrics.widthPixels * 0.92f).roundToInt(), WRAP_CONTENT)
        show()
    }

    override fun onResume() {
        super.onResume()
        open = true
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
        delete.isEnabled = index >= 0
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

    private fun button(words: Int, tapped: () -> Unit) = Button(this, null, android.R.attr.borderlessButtonStyle).apply {
        setText(words)
        setOnClickListener { tapped() }
    }

    private fun row(vararg buttons: Button) = LinearLayout(this).apply {
        gravity = android.view.Gravity.END
        buttons.forEach { addView(it) }
    }

    private fun dp(n: Int) = (n * resources.displayMetrics.density).roundToInt()

    companion object {
        private const val INDEX = "index"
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
