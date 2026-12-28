// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.settings.screens

import android.content.Context
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.Switch
import android.widget.Toast
import androidx.compose.runtime.Composable
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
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
import kotlinx.coroutines.launch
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
import helium314.keyboard.settings.preferences.SliderPreference
import helium314.keyboard.settings.preferences.SwitchPreference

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
            JBrainAi.PREF_EASE_IN, JBrainAi.PREF_EASE_MS,
            R.string.jbrain_look, JBrainAi.PREF_ACCENT,
            R.string.jbrain_custom_buttons, JBrainAi.PREF_BUTTONS,
        )
    )
}

fun createJBrainAiSettings(context: Context) = listOf(
    Setting(context, JBrainHearing.KEY, R.string.jbrain_hearing) {
        val ctx = LocalContext.current
        val scope = rememberCoroutineScope()
        var loaded by remember { mutableStateOf(false) }
        var state by remember { mutableStateOf<JBrainHearing.State?>(null) }
        // Asked off the main thread (the first ask may start the JBrain app) and again while the
        // screen shows: the JBrain app's setup screen changes the same choice and runs the download.
        // Only while the screen is in front: left open in recents, it would keep the JBrain app up.
        val lifecycle by LocalLifecycleOwner.current.lifecycle.currentStateFlow.collectAsState()
        LaunchedEffect(lifecycle) {
            while (lifecycle.isAtLeast(Lifecycle.State.RESUMED)) {
                state = withContext(Dispatchers.IO) { JBrainHearing.get(ctx) }
                loaded = true
                delay(if (state?.kept != null) 1_000 else 3_000)
            }
        }
        val now = state
        if (!loaded) return@Setting
        Column {
            val canSwitch = now != null && now.ready && !now.broken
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
                onClick = {
                    if (canSwitch) scope.launch {
                        state = withContext(Dispatchers.IO) { JBrainHearing.choose(ctx, !now.onPhone) } ?: now
                    }
                },
            ) { if (canSwitch) Switch(checked = now.onPhone, onCheckedChange = null) }
            if (now != null && !now.ready) Preference(
                name = stringResource(R.string.jbrain_hearing_get),
                description = now.kept?.let { kept ->
                    stringResource(R.string.jbrain_hearing_getting, (kept * 100 / now.size.coerceAtLeast(1)).toInt())
                } ?: stringResource(R.string.jbrain_hearing_get_summary, (now.size / 1_000_000).toInt()),
                onClick = {
                    if (!JBrainHearing.openSetup(ctx))
                        Toast.makeText(ctx, R.string.jbrain_hearing_open_app, Toast.LENGTH_LONG).show()
                },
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
    Setting(context, JBrainAi.PREF_EASE_IN, R.string.jbrain_ease_in, R.string.jbrain_ease_in_summary) {
        SwitchPreference(it, true)
    },
    Setting(context, JBrainAi.PREF_EASE_MS, R.string.jbrain_ease_ms) { setting ->
        val on = LocalContext.current.prefs().getBoolean(JBrainAi.PREF_EASE_IN, true)
        if (on) SliderPreference(
            name = setting.title,
            key = setting.key,
            default = JBrainAi.DEFAULT_EASE_MS,
            range = 50f..1_000f,
            stepSize = 50,
            description = { stringResource(R.string.abbreviation_unit_milliseconds, it.toString()) },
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
