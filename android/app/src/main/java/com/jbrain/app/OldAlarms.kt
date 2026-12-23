package com.jbrain.app

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent

/** What the removed alarm system (2026-12) left on a phone that updated over it: its booked
 * rings, which Android keeps across an update and would show as the status bar's next alarm
 * until they fired into nothing, and its device-protected list. Gone after the first start. */
object OldAlarms {
    private const val PREFS = "alarms"
    private const val RECEIVER = "com.jbrain.app.alarms.RingReceiver"
    private const val ACTION = "com.jbrain.app.RING"
    private val ID = Regex("\"id\"\\s*:\\s*\"([^\"]{1,64})\"")

    fun clear(context: Context) {
        val store = context.createDeviceProtectedStorageContext()
        val prefs = store.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        if (prefs.all.isEmpty()) return
        val ids = prefs.getStringSet("armed", emptySet()).orEmpty() +
            ID.findAll(prefs.getString("book", null).orEmpty()).map { it.groupValues[1] }
        val manager = context.getSystemService(AlarmManager::class.java)
        for (id in ids) {
            // Matched as the old app booked it: component, action and identifier.
            val intent = Intent(ACTION)
                .setComponent(ComponentName(context.packageName, RECEIVER))
                .setIdentifier("ring:$id")
            val booked = PendingIntent.getBroadcast(
                context,
                0,
                intent,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_NO_CREATE,
            )
            if (booked != null) {
                runCatching { manager.cancel(booked) }
                booked.cancel()
            }
        }
        store.deleteSharedPreferences(PREFS)
    }
}
