// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.settings.screens

import android.content.Context
import androidx.compose.foundation.layout.Column
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import helium314.keyboard.keyboard.KeyboardSwitcher
import helium314.keyboard.latin.JBrainAi
import helium314.keyboard.latin.JBrainButtonActivity
import helium314.keyboard.latin.R
import helium314.keyboard.latin.utils.Log
import helium314.keyboard.latin.utils.getActivity
import helium314.keyboard.latin.utils.prefs
import helium314.keyboard.settings.SearchSettingsScreen
import helium314.keyboard.settings.Setting
import helium314.keyboard.settings.SettingsActivity
import helium314.keyboard.settings.preferences.ListPreference
import helium314.keyboard.settings.preferences.Preference

/** JBrain Keyboard: its voice typing's noise gate, its accent, and the owner's own AI buttons
 * beside Clean up, Shorten and More formal. */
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
            R.string.jbrain_custom_buttons, JBrainAi.PREF_BUTTONS,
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
        ListPreference(
            it,
            JBrainAi.ACCENTS.map { accent -> ctx.getString(accent.name) to accent.key },
            JBrainAi.DEFAULT_ACCENT,
            description = it.description,
        ) { KeyboardSwitcher.getInstance().setThemeNeedsReload() }
    },
    Setting(context, JBrainAi.PREF_BUTTONS, R.string.jbrain_custom_buttons, R.string.jbrain_custom_buttons_summary) {
        val ctx = LocalContext.current
        // Its own watch on the prefs: the editor saves in another window, and this list must not
        // send a tap to a button that has moved.
        val changed = (ctx.getActivity() as? SettingsActivity)?.prefChanged?.collectAsState()
        if ((changed?.value ?: 0) < 0) Log.v("irrelevant", "read to recompose on a change")
        val mine = JBrainAi.buttons(ctx.prefs())
        // One setting drawing several rows: the screen wraps each setting in AnimatedVisibility,
        // which stacks its children like a Box, so without a column the rows overlap.
        Column {
            mine.forEachIndexed { i, button ->
                Preference(name = button.name, description = button.instruction, onClick = { JBrainButtonActivity.open(ctx, i) })
            }
            if (mine.size < JBrainAi.MAX_BUTTONS) Preference(
                name = stringResource(R.string.jbrain_custom_add),
                description = it.description.takeIf { mine.isEmpty() },
                onClick = { JBrainButtonActivity.open(ctx, -1) },
            )
        }
    },
)
