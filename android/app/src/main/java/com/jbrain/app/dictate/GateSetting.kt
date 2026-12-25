package com.jbrain.app.dictate

import android.content.Context
import androidx.core.content.edit

/** Where the voice keyboard keeps its [Ear.Gate]. The owner picks it in the web app's Device
 * settings, which is this app's own page, and the page hands each pick (and the kept one at every
 * start) over the bridge, so the composer and the keyboard always hear alike. */
object GateSetting {
    private const val PREFS = "dictate"
    private const val GATE = "gate"

    fun load(context: Context): Ear.Gate =
        Ear.Gate.named(context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(GATE, null)) ?: Ear.Gate.DEFAULT

    fun save(context: Context, gate: Ear.Gate) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit { putString(GATE, gate.name) }
    }
}
