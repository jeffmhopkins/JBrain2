// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.drawable.GradientDrawable
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.content.ContextCompat
import helium314.keyboard.keyboard.internal.keyboard_parser.floris.KeyCode
import helium314.keyboard.latin.common.ColorType
import helium314.keyboard.latin.common.Constants
import helium314.keyboard.latin.settings.Settings
import helium314.keyboard.latin.utils.prefs
import kotlin.math.roundToInt

/** The strip above the keys, when no word is being suggested: settings, the AI presets as icons
 * (a long press names one), the owner's own button, Undo and the mic. While listening every
 * button stays, and the mic lights up with a ring that grows with the voice. Laid over
 * HeliBoard's suggestion strip, which still shows while a word is typed (its pinned mic key opens
 * the same listening). */
@SuppressLint("ViewConstructor")
class JBrainBar(context: Context, private val ime: LatinIME, private val voice: JBrainVoice) : FrameLayout(context) {
    private val colors = Settings.getValues().mColors
    private val ink = colors.get(ColorType.KEY_TEXT)
    private val chipColor = colors.get(ColorType.FUNCTIONAL_KEY_BACKGROUND)
    private var suggesting = false
    private var stripShown = true

    private val tools = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
    private val chips = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
    private val toolNote = label()
    private val undo = icon(R.drawable.ic_undo_rounded, R.string.jbrain_undo, plain = true) { voice.undo() }
    // Read again at each draw: set up in the keyboard's settings while the bar is up.
    private val custom = chip(R.string.jbrain_custom_button) {
        JBrainAi.button(context.prefs())?.let { voice.rewrite(CUSTOM, it.instruction) }
    }
    private val mic = round(R.drawable.sym_keyboard_voice_rounded, R.string.jbrain_mic) { voice.toggle() }

    init {
        colors.setBackground(this, ColorType.STRIP_BACKGROUND)
        isClickable = true // nothing under it is tapped through it

        tools.addView(round(R.drawable.sym_keyboard_settings_rounded, R.string.jbrain_settings) {
            ime.onCodeInput(KeyCode.SETTINGS, Constants.NOT_A_COORDINATE, Constants.NOT_A_COORDINATE, false)
        })
        chips.addView(icon(R.drawable.jbrain_ic_clean, R.string.jbrain_clean_up) { voice.rewrite("clean_up") })
        chips.addView(icon(R.drawable.jbrain_ic_shorten, R.string.jbrain_shorten) { voice.rewrite("shorten") })
        chips.addView(icon(R.drawable.jbrain_ic_formal, R.string.jbrain_formal) { voice.rewrite("formal") })
        chips.addView(custom)
        chips.addView(undo)
        val middle = FrameLayout(context)
        middle.addView(HorizontalScrollView(context).apply {
            isHorizontalScrollBarEnabled = false
            addView(chips)
        }, LayoutParams(MATCH_PARENT, MATCH_PARENT))
        middle.addView(toolNote, LayoutParams(MATCH_PARENT, MATCH_PARENT))
        tools.addView(middle, LinearLayout.LayoutParams(0, MATCH_PARENT, 1f))
        tools.addView(mic)

        addView(tools, LayoutParams(MATCH_PARENT, MATCH_PARENT))
        voice.changed = ::draw
        draw()
    }

    /** The suggestion strip has words to offer (a word is being typed): it shows instead, unless
     * the mic is on. */
    fun suggesting(now: Boolean) {
        suggesting = now
        draw()
    }

    /** The suggestion strip itself is up (not the emoji or clipboard strips in its place). */
    fun stripShown(now: Boolean) {
        stripShown = now
        draw()
    }

    fun draw() {
        val live = voice.state != JBrainVoice.State.OFF
        visibility = if (stripShown && (live || !suggesting)) VISIBLE else GONE
        val note = voice.note
        toolNote.text = note
        toolNote.visibility = if (note != null) VISIBLE else GONE
        chips.visibility = if (note != null) INVISIBLE else VISIBLE
        undo.alpha = if (voice.canUndo()) 1f else 0.4f
        val mine = JBrainAi.button(context.prefs())
        custom.visibility = if (mine == null) GONE else VISIBLE
        if (mine != null) {
            val short = initials(mine.name)
            if (custom.text != short) custom.text = short
            custom.contentDescription = mine.name
            custom.tooltipText = mine.name
        }
        lit(mic, live, if (voice.state == JBrainVoice.State.LISTENING) voice.level else 0f)
    }

    /** The mic lit while it listens, its ring growing with the voice: thin in silence, wide when
     * talking, so the three (off, listening, hearing) read apart at a glance. */
    private fun lit(button: ImageButton, on: Boolean, level: Float) {
        val ring = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor(if (on) ContextCompat.getColor(context, R.color.jbrain_listening) else 0)
            if (on) setStroke(dp(1.5f + 5f * level), ContextCompat.getColor(context, R.color.jbrain_listening_ring))
        }
        button.background = ring
        button.setColorFilter(if (on) ContextCompat.getColor(context, R.color.jbrain_listening_icon) else ink)
    }

    private fun label() = TextView(context).apply {
        setTextColor(ink)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
        gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(8f), 0, dp(8f), 0)
        maxLines = 1
        ellipsize = TextUtils.TruncateAt.END
    }

    private fun chipBackground() = GradientDrawable().apply {
        cornerRadius = dp(7f).toFloat() // the keys' own corner
        setColor(chipColor)
    }

    private fun chip(words: Int, tapped: () -> Unit) = TextView(context).apply {
        text = context.getString(words)
        setTextColor(ink)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
        typeface = android.graphics.Typeface.DEFAULT_BOLD
        gravity = Gravity.CENTER
        minWidth = dp(44f)
        setPadding(dp(8f), 0, dp(8f), 0)
        background = chipBackground()
        layoutParams = LinearLayout.LayoutParams(WRAP_CONTENT, dp(34f)).apply { marginStart = dp(4f); marginEnd = dp(2f) }
        setOnClickListener { tapped() }
    }

    /** An AI button as an icon; a long press names it (Android's tooltip, which leaves the bar
     * as it is). */
    private fun icon(icon: Int, name: Int, plain: Boolean = false, tapped: () -> Unit) = ImageButton(context).apply {
        setImageResource(icon)
        contentDescription = context.getString(name)
        setColorFilter(ink)
        background = if (plain) null else chipBackground()
        scaleType = android.widget.ImageView.ScaleType.CENTER
        layoutParams = LinearLayout.LayoutParams(dp(44f), dp(34f)).apply { marginStart = dp(4f); marginEnd = dp(2f) }
        setOnClickListener { tapped() }
        tooltipText = context.getString(name)
    }

    private fun round(icon: Int, description: Int, tapped: () -> Unit) = ImageButton(context).apply {
        setImageResource(icon)
        contentDescription = context.getString(description)
        setColorFilter(ink)
        background = null
        scaleType = android.widget.ImageView.ScaleType.CENTER_INSIDE
        setPadding(dp(8f), dp(8f), dp(8f), dp(8f))
        layoutParams = LinearLayout.LayoutParams(dp(40f), dp(40f)).apply { marginStart = dp(2f); marginEnd = dp(2f) }
        setOnClickListener { tapped() }
    }

    private fun dp(n: Float) = (n * resources.displayMetrics.density).roundToInt()

    private companion object {
        const val CUSTOM = "custom"

        /** A short name as it is; a longer one as its first two letters ("Spanish": "SP"), counted
         * as the eye counts them, so a flag or an emoji is never cut in half. */
        fun initials(name: String): String {
            val shown = java.text.BreakIterator.getCharacterInstance().apply { setText(name) }
            val ends = generateSequence(shown.first()) { shown.next().takeIf { it != java.text.BreakIterator.DONE } }.toList()
            val count = ends.size - 1
            return if (count <= 3) name else name.substring(0, ends[2]).uppercase()
        }
    }
}
