// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.drawable.GradientDrawable
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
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

/** The strip above the keys, when no word is being suggested: settings, the AI presets and the
 * mic, and while listening, Gboard's "Speak now" with the keys left up below it. Laid over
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
    private val listening = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
    private val chips = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
    private val toolNote = label()
    private val speak = label()
    private val wave = JBrainWave(context, ContextCompat.getColor(context, R.color.jbrain_listening))
    private var lastLevelAt = -1L
    private val undo = chip(R.string.jbrain_undo) { voice.undo() }
    // Read again at each draw: set up in the keyboard's settings while the bar is up.
    private val custom = chip(R.string.jbrain_custom_button) {
        JBrainAi.button(context.prefs())?.let { voice.rewrite(CUSTOM, it.instruction) }
    }
    private val toolMic = round(R.drawable.sym_keyboard_voice_rounded, R.string.jbrain_mic) { voice.toggle() }
    private val liveMic = round(R.drawable.sym_keyboard_voice_rounded, R.string.jbrain_mic) { voice.toggle() }

    init {
        colors.setBackground(this, ColorType.STRIP_BACKGROUND)
        isClickable = true // nothing under it is tapped through it

        tools.addView(round(R.drawable.sym_keyboard_settings_rounded, R.string.jbrain_settings) {
            ime.onCodeInput(KeyCode.SETTINGS, Constants.NOT_A_COORDINATE, Constants.NOT_A_COORDINATE, false)
        })
        chips.addView(chip(R.string.jbrain_clean_up, "✦ ") { voice.rewrite("clean_up") })
        chips.addView(chip(R.string.jbrain_shorten) { voice.rewrite("shorten") })
        chips.addView(chip(R.string.jbrain_formal) { voice.rewrite("formal") })
        chips.addView(custom)
        chips.addView(undo)
        val middle = FrameLayout(context)
        middle.addView(HorizontalScrollView(context).apply {
            isHorizontalScrollBarEnabled = false
            addView(chips)
        }, LayoutParams(MATCH_PARENT, MATCH_PARENT))
        middle.addView(toolNote, LayoutParams(MATCH_PARENT, MATCH_PARENT))
        tools.addView(middle, LinearLayout.LayoutParams(0, MATCH_PARENT, 1f))
        tools.addView(toolMic)

        listening.addView(round(R.drawable.ic_arrow_back, R.string.jbrain_stop) { voice.stop() })
        listening.addView(speak, LinearLayout.LayoutParams(WRAP_CONTENT, MATCH_PARENT))
        listening.addView(wave, LinearLayout.LayoutParams(0, dp(28f), 1f).apply { marginEnd = dp(6f) })
        listening.addView(liveMic)

        addView(tools, LayoutParams(MATCH_PARENT, MATCH_PARENT))
        addView(listening, LayoutParams(MATCH_PARENT, MATCH_PARENT))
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
        listening.visibility = if (live) VISIBLE else GONE
        tools.visibility = if (live) GONE else VISIBLE
        val note = voice.note
        toolNote.text = note
        toolNote.visibility = if (note != null && !live) VISIBLE else GONE
        chips.visibility = if (note != null && !live) INVISIBLE else VISIBLE
        undo.alpha = if (voice.canUndo()) 1f else 0.4f
        val mine = JBrainAi.button(context.prefs())
        custom.visibility = if (mine == null) GONE else VISIBLE
        if (mine != null && custom.text != mine.name) custom.text = mine.name
        speak.text = note ?: context.getString(
            if (voice.state == JBrainVoice.State.STARTING) R.string.jbrain_starting else R.string.jbrain_speak_now
        )
        lit(liveMic, live)
        if (!live) wave.clear() else if (voice.levelAt != lastLevelAt) {
            lastLevelAt = voice.levelAt
            wave.add(voice.level)
        }
    }

    /** The mic lit as Gboard's is while it listens, its ring growing with the voice. */
    private fun lit(button: ImageButton, on: Boolean) {
        val ring = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor(if (on) ContextCompat.getColor(context, R.color.jbrain_listening) else 0)
            if (on) setStroke(dp(2f + 4f * voice.level), ContextCompat.getColor(context, R.color.jbrain_listening_ring))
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

    private fun chip(words: Int, lead: String = "", tapped: () -> Unit) = TextView(context).apply {
        this.text = lead + context.getString(words)
        setTextColor(ink)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
        gravity = Gravity.CENTER
        setPadding(dp(12f), 0, dp(12f), 0)
        background = GradientDrawable().apply {
            cornerRadius = dp(16f).toFloat()
            setColor(chipColor)
        }
        layoutParams = LinearLayout.LayoutParams(WRAP_CONTENT, dp(32f)).apply { marginStart = dp(4f); marginEnd = dp(2f) }
        setOnClickListener { tapped() }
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
    }
}
