// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import android.content.SharedPreferences
import androidx.core.graphics.toColorInt

/** JBrain Keyboard: its voice typing's noise gate, and the owner's own AI button (a name for the
 * bar and what the box's model does with the text, "Translate to Spanish"), both set up in the
 * keyboard's settings (JBrainAiScreen). */
object JBrainAi {
    const val PREF_NAME = "jbrain_custom_name"
    const val PREF_INSTRUCTION = "jbrain_custom_instruction"
    // The box refuses more (keyboard/rewrite.py MAX_INSTRUCTION).
    const val MAX_INSTRUCTION = 500
    const val MAX_NAME = 24

    /** The keyboard's own noise gate, apart from the app's (Device settings in the web app). Low
     * by default: the phone's raw mic is quieter than the browser's. */
    const val PREF_GATE = "jbrain_voice_gate"
    const val DEFAULT_GATE = "low"
    val GATES = listOf("low", "medium", "high")

    fun gate(prefs: SharedPreferences): String =
        prefs.getString(PREF_GATE, DEFAULT_GATE)!!.takeIf { it in GATES } ?: DEFAULT_GATE

    /** The one accent the owner picks for the swipe trail and the lit mic (and a rewrite's busy
     * button): pale tones, so the dark keyboard stays quiet around them. Each has its mic's ring
     * (the same hue, darker) and the icon drawn on it (nearly black in that hue). */
    const val PREF_ACCENT = "jbrain_accent"
    const val DEFAULT_ACCENT = "blue"

    class Accent(val key: String, val name: Int, fill: String, ring: String, icon: String) {
        val fill = fill.toColorInt()
        val ring = ring.toColorInt()
        val icon = icon.toColorInt()
    }

    val ACCENTS = listOf(
        Accent("blue", R.string.jbrain_accent_blue, "#A8C7FA", "#5C7FB8", "#062E6F"),
        Accent("green", R.string.jbrain_accent_green, "#A8DAB5", "#4F8A5F", "#0A3818"),
        Accent("teal", R.string.jbrain_accent_teal, "#80D5D4", "#3A8584", "#003737"),
        Accent("purple", R.string.jbrain_accent_purple, "#D0BCFF", "#7E66B8", "#2A1366"),
        Accent("pink", R.string.jbrain_accent_pink, "#FFB0C8", "#B5637C", "#5A0F2B"),
        Accent("red", R.string.jbrain_accent_red, "#FFB4AB", "#B5584E", "#5F0F09"),
        Accent("orange", R.string.jbrain_accent_orange, "#FFB68A", "#B56A3C", "#552100"),
        Accent("yellow", R.string.jbrain_accent_yellow, "#F2D779", "#9C8530", "#3A2F00"),
    )

    fun accent(prefs: SharedPreferences): Accent =
        ACCENTS.firstOrNull { it.key == prefs.getString(PREF_ACCENT, DEFAULT_ACCENT) } ?: ACCENTS[0]

    /** The mic while the box is still hearing what was said, through a pause: the watch's amber
     * for "working on it", unless the accent is already warm, when it turns blue instead, so the
     * two always read apart. */
    private val AMBER = Accent("amber", 0, "#F6C67E", "#A87A32", "#3D2800")

    fun transcribing(accent: Accent): Accent =
        if (accent.key == "orange" || accent.key == "yellow") ACCENTS[0] else AMBER

    class Button(val name: String, val instruction: String)

    /** The button, or null until both its name and what it does are set. */
    fun button(prefs: SharedPreferences): Button? {
        val name = prefs.getString(PREF_NAME, "")!!.trim()
        val instruction = prefs.getString(PREF_INSTRUCTION, "")!!.trim()
        return if (name.isEmpty() || instruction.isEmpty()) null else Button(name, instruction)
    }
}
