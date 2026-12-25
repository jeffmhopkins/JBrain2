// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import android.content.SharedPreferences
import androidx.core.graphics.ColorUtils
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
     * button): pale tones, so the dark keyboard stays quiet around them. */
    const val PREF_ACCENT = "jbrain_accent"
    const val DEFAULT_ACCENT = "blue"
    val ACCENTS = linkedMapOf(
        "blue" to "#A8C7FA", "green" to "#A8DAB5", "teal" to "#80D5D4", "purple" to "#D0BCFF",
        "pink" to "#FFB0C8", "red" to "#FFB4AB", "orange" to "#FFB68A", "yellow" to "#F2D779",
    )

    fun accent(prefs: SharedPreferences): Int =
        (ACCENTS[prefs.getString(PREF_ACCENT, DEFAULT_ACCENT)] ?: ACCENTS[DEFAULT_ACCENT]!!).toColorInt()

    /** The mic's ring around the [accent]: the same hue, darker, so it reads on the strip. */
    fun ring(accent: Int): Int = ColorUtils.blendARGB(accent, android.graphics.Color.BLACK, 0.45f)

    /** An icon drawn on the [accent]: the same hue, nearly black. */
    fun onAccent(accent: Int): Int = ColorUtils.blendARGB(accent, android.graphics.Color.BLACK, 0.8f)

    class Button(val name: String, val instruction: String)

    /** The button, or null until both its name and what it does are set. */
    fun button(prefs: SharedPreferences): Button? {
        val name = prefs.getString(PREF_NAME, "")!!.trim()
        val instruction = prefs.getString(PREF_INSTRUCTION, "")!!.trim()
        return if (name.isEmpty() || instruction.isEmpty()) null else Button(name, instruction)
    }
}
