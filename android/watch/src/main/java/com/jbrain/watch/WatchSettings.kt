package com.jbrain.watch

import android.content.Context

/** The owner's choices on the watch's own settings screen. */
class WatchSettings(context: Context) {
    private val prefs = context.getSharedPreferences("settings", Context.MODE_PRIVATE)

    /** Answers spoken aloud; off, they are only shown (the box is asked for no voice). */
    var voice: Boolean
        get() = prefs.getBoolean("voice", true)
        set(value) = prefs.edit().putBoolean("voice", value).apply()

    var mode: Mode
        get() = Mode.of(prefs.getString("mode", null))
        set(value) = prefs.edit().putString("mode", value.name).apply()

    /** The last thing JBrain said, for the tile. */
    var lastReply: String?
        get() = prefs.getString("reply", null)
        set(value) = prefs.edit().putString("reply", value?.take(REPLY_MAX)).apply()

    /** How a talk listens. [TAP]: one thing said per tap, the mic off once it is answered. [LISTEN]:
     * listening on after each answer until the quiet, "thanks" or a tap. */
    enum class Mode {
        TAP,
        LISTEN,
        ;

        companion object {
            fun of(name: String?): Mode = entries.firstOrNull { it.name == name } ?: LISTEN
        }
    }

    private companion object {
        const val REPLY_MAX = 200
    }
}
