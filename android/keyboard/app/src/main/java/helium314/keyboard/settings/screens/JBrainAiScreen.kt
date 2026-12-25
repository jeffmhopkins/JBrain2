// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.settings.screens

import android.content.Context
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.Switch
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import helium314.keyboard.keyboard.KeyboardSwitcher
import helium314.keyboard.latin.JBrainAi
import helium314.keyboard.latin.JBrainButtonActivity
import helium314.keyboard.latin.JBrainHearing
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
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
            R.string.jbrain_voice_typing, JBrainHearing.KEY, JBrainAi.PREF_GATE,
            R.string.jbrain_look, JBrainAi.PREF_ACCENT,
            R.string.jbrain_custom_buttons, JBrainAi.PREF_BUTTONS,
        )
    )
}

fun createJBrainAiSettings(context: Context) = listOf(
    Setting(context, JBrainHearing.KEY, R.string.jbrain_hearing) {
        val ctx = LocalContext.current
        var state by remember { mutableStateOf(JBrainHearing.get(ctx)) }
        // Asked again each second while a download runs, and when this screen shows: the JBrain
        // app's setup screen changes the same choice.
        LaunchedEffect(state?.kept) {
            if (state?.kept != null) {
                delay(1_000)
                state = withContext(Dispatchers.IO) { JBrainHearing.get(ctx) }
            }
        }
        val now = state
        Column {
            Preference(
                name = it.title,
                description = stringResource(
                    when {
                        now == null -> R.string.jbrain_hearing_no_app
                        now.broken -> R.string.jbrain_hearing_broken
                        now.onPhone -> R.string.jbrain_hearing_phone
                        else -> R.string.jbrain_hearing_box
                    }
                ),
                onClick = { if (now != null && now.ready) state = JBrainHearing.choose(ctx, !now.onPhone) ?: now },
            ) { if (now != null && now.ready) Switch(checked = now.onPhone, onCheckedChange = null) }
            if (now != null && !now.ready) Preference(
                name = stringResource(R.string.jbrain_hearing_get),
                description = when {
                    now.kept != null -> stringResource(R.string.jbrain_hearing_getting, (now.kept * 100 / now.size.coerceAtLeast(1)).toInt())
                    now.failed != null -> stringResource(R.string.jbrain_hearing_failed, now.failed)
                    else -> stringResource(R.string.jbrain_hearing_get_summary, (now.size / 1_000_000).toInt())
                },
                onClick = { if (now.kept == null) state = JBrainHearing.download(ctx) ?: now },
            )
            now?.last?.takeIf { now.onPhone }?.let { (said, took) ->
                Preference(name = stringResource(R.string.jbrain_hearing_last, said / 1000.0, took / 1000.0), onClick = {})
            }
        }
    },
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
