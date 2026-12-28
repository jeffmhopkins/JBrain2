// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import android.content.SharedPreferences
import androidx.core.content.edit
import org.json.JSONArray
import org.json.JSONObject
import androidx.core.graphics.toColorInt

/** JBrain Keyboard: its voice typing's noise gate, its accent, and the owner's own AI buttons
 * (each a name for the bar and what the box's model does with the text, "Translate to Spanish"),
 * set up in the keyboard's settings (JBrainAiScreen) or by a long press on a button
 * (JBrainButtonActivity). */
object JBrainAi {
    /** The one own button before there could be several: read once, then folded into the list. */
    private const val PREF_NAME = "jbrain_custom_name"
    private const val PREF_INSTRUCTION = "jbrain_custom_instruction"
    const val PREF_BUTTONS = "jbrain_custom_buttons"
    // The row scrolls, but past this a button is too far along to find.
    const val MAX_BUTTONS = 8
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

    /** Clean up held on (a long press on it): each listening's words are cleaned as it ends. */
    const val PREF_AUTO_CLEAN = "jbrain_auto_clean"

    fun autoClean(prefs: SharedPreferences): Boolean = prefs.getBoolean(PREF_AUTO_CLEAN, false)

    fun setAutoClean(prefs: SharedPreferences, on: Boolean) = prefs.edit { putBoolean(PREF_AUTO_CLEAN, on) }

    /** Live words coming in a word at a time over this long, rather than a few at once (owner,
     * 2026-12-28, asked as a fade: the field is the app's to draw, so a fade can't be done there). */
    const val PREF_EASE_IN = "jbrain_live_ease_in"
    const val PREF_EASE_MS = "jbrain_live_ease_ms"
    const val DEFAULT_EASE_MS = 300

    /** The time new live words take to come in, or 0 for at once. */
    fun easeMs(prefs: SharedPreferences): Int =
        if (prefs.getBoolean(PREF_EASE_IN, true)) prefs.getInt(PREF_EASE_MS, DEFAULT_EASE_MS).coerceIn(0, 2_000) else 0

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

    data class Button(val name: String, val instruction: String)

    /** The owner's buttons in the order they sit on the bar; one shows once it has both a name
     * and what it does. */
    fun buttons(prefs: SharedPreferences): List<Button> {
        val saved = prefs.getString(PREF_BUTTONS, null)
            ?: return listOfNotNull(button(prefs.getString(PREF_NAME, ""), prefs.getString(PREF_INSTRUCTION, "")))
        val all = runCatching { JSONArray(saved) }.getOrElse { JSONArray() }
        return (0 until all.length()).mapNotNull { i ->
            all.optJSONObject(i)?.let { button(it.optString("name"), it.optString("instruction")) }
        }.take(MAX_BUTTONS)
    }

    fun save(prefs: SharedPreferences, buttons: List<Button>) {
        val all = JSONArray()
        buttons.take(MAX_BUTTONS).forEach { all.put(JSONObject().put("name", it.name).put("instruction", it.instruction)) }
        prefs.edit {
            putString(PREF_BUTTONS, all.toString())
            remove(PREF_NAME)
            remove(PREF_INSTRUCTION)
        }
    }

    private fun button(name: String?, instruction: String?): Button? {
        val n = name.orEmpty().trim().take(MAX_NAME)
        val i = instruction.orEmpty().trim().take(MAX_INSTRUCTION)
        return if (n.isEmpty() || i.isEmpty()) null else Button(n, i)
    }
}
