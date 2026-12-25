// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import android.content.SharedPreferences

/** JBrain Keyboard: the owner's own AI button, set up in the keyboard's settings (JBrainAiScreen):
 * a name for the bar and what the box's model does with the text ("Translate to Spanish"). */
object JBrainAi {
    const val PREF_NAME = "jbrain_custom_name"
    const val PREF_INSTRUCTION = "jbrain_custom_instruction"
    // The box refuses more (keyboard/rewrite.py MAX_INSTRUCTION).
    const val MAX_INSTRUCTION = 500
    const val MAX_NAME = 24

    class Button(val name: String, val instruction: String)

    /** The button, or null until both its name and what it does are set. */
    fun button(prefs: SharedPreferences): Button? {
        val name = prefs.getString(PREF_NAME, "")!!.trim()
        val instruction = prefs.getString(PREF_INSTRUCTION, "")!!.trim()
        return if (name.isEmpty() || instruction.isEmpty()) null else Button(name, instruction)
    }
}
