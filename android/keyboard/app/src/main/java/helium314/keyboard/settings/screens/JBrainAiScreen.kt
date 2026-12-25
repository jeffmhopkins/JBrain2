// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.settings.screens

import android.content.Context
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.core.content.edit
import helium314.keyboard.keyboard.KeyboardSwitcher
import helium314.keyboard.latin.JBrainAi
import helium314.keyboard.latin.R
import helium314.keyboard.latin.utils.Log
import helium314.keyboard.latin.utils.getActivity
import helium314.keyboard.latin.utils.prefs
import helium314.keyboard.settings.SearchSettingsScreen
import helium314.keyboard.settings.Setting
import helium314.keyboard.settings.SettingsActivity
import helium314.keyboard.settings.dialogs.TextInputDialog
import helium314.keyboard.settings.preferences.ListPreference
import helium314.keyboard.settings.preferences.Preference

/** JBrain Keyboard: its voice typing's noise gate, and the owner's own AI button beside Clean up,
 * Shorten and More formal. */
@Composable
fun JBrainAiScreen(onClickBack: () -> Unit) {
    val b = (LocalContext.current.getActivity() as? SettingsActivity)?.prefChanged?.collectAsState()
    if ((b?.value ?: 0) < 0)
        Log.v("irrelevant", "stupid way to trigger recomposition on preference change")
    SearchSettingsScreen(
        onClickBack = onClickBack,
        title = stringResource(R.string.jbrain_ai_buttons),
        settings = listOf(
            R.string.jbrain_voice_typing, JBrainAi.PREF_GATE,
            R.string.jbrain_look, JBrainAi.PREF_ACCENT,
            R.string.jbrain_custom_button, JBrainAi.PREF_NAME, JBrainAi.PREF_INSTRUCTION,
        )
    )
}

fun createJBrainAiSettings(context: Context) = listOf(
    Setting(context, JBrainAi.PREF_GATE, R.string.jbrain_gate, R.string.jbrain_gate_summary) {
        val ctx = LocalContext.current
        ListPreference(
            it,
            listOf(
                ctx.getString(R.string.jbrain_gate_low) to "low",
                ctx.getString(R.string.jbrain_gate_medium) to "medium",
                ctx.getString(R.string.jbrain_gate_high) to "high",
            ),
            JBrainAi.DEFAULT_GATE,
            description = it.description,
        )
    },
    Setting(context, JBrainAi.PREF_ACCENT, R.string.jbrain_accent, R.string.jbrain_accent_summary) {
        val ctx = LocalContext.current
        val names = ctx.resources.getStringArray(R.array.jbrain_accent_names)
        ListPreference(
            it,
            JBrainAi.ACCENTS.keys.mapIndexed { i, key -> names[i] to key },
            JBrainAi.DEFAULT_ACCENT,
            description = it.description,
        ) { KeyboardSwitcher.getInstance().setThemeNeedsReload() }
    },
    Setting(context, JBrainAi.PREF_NAME, R.string.jbrain_custom_name, R.string.jbrain_custom_name_summary) {
        TextPref(it, singleLine = true, max = JBrainAi.MAX_NAME)
    },
    Setting(context, JBrainAi.PREF_INSTRUCTION, R.string.jbrain_custom_instruction, R.string.jbrain_custom_instruction_summary) {
        TextPref(it, singleLine = false, max = JBrainAi.MAX_INSTRUCTION)
    },
)

@Composable
private fun TextPref(setting: Setting, singleLine: Boolean, max: Int) {
    var showDialog by rememberSaveable { mutableStateOf(false) }
    val prefs = LocalContext.current.prefs()
    val now = prefs.getString(setting.key, "")!!
    Preference(
        name = setting.title,
        onClick = { showDialog = true },
        description = now.ifBlank { setting.description }
    )
    if (showDialog) {
        TextInputDialog(
            onDismissRequest = { showDialog = false },
            onConfirmed = {
                prefs.edit { putString(setting.key, it.trim()) }
                KeyboardSwitcher.getInstance().setThemeNeedsReload()
            },
            initialText = now,
            title = { Text(setting.title) },
            description = setting.description?.let { { Text(it) } },
            singleLine = singleLine,
            checkTextValid = { it.length <= max },
            onNeutral = {
                prefs.edit { remove(setting.key) }
                KeyboardSwitcher.getInstance().setThemeNeedsReload()
                showDialog = false
            },
            neutralButtonText = stringResource(R.string.jbrain_clear)
        )
    }
}
