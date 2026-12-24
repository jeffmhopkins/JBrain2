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

    var mic: Mic
        get() = Mic.of(prefs.getString("mic", null))
        set(value) = prefs.edit().putString("mic", value.name).apply()

    /** How far off the mic hears the owner. [begin] and [keep] are how many times the room's level a
     * voice must be to start and to go on; [minBegin] and [minKeep] the least those bars may be, so
     * hiss in a silent room is not a voice; [gain] is what the speech sent to the box is multiplied
     * by, since a voice at arm's length reaches this mic at a few percent of full scale. [LOW] is
     * the watch as it heard up to version 181, the wrist held to the face. */
    enum class Mic(val label: String, val begin: Double, val keep: Double, val minBegin: Double, val minKeep: Double, val gain: Int) {
        LOW("Low", 3.2, 1.8, 180.0, 110.0, 1),
        MEDIUM("Medium", 2.0, 1.4, 150.0, 100.0, 2),
        HIGH("High", 1.6, 1.25, 120.0, 85.0, 3),
        ;

        /** The bars as built in, which the box may tune (TalkTuning). */
        val levels get() = Levels(begin, keep, minBegin, minKeep, gain)

        /** One step up or down, stopping at the ends. */
        fun step(up: Boolean): Mic = entries[(ordinal + if (up) 1 else -1).coerceIn(0, entries.size - 1)]

        companion object {
            fun of(name: String?): Mic = entries.firstOrNull { it.name == name } ?: MEDIUM
        }
    }

    /** One Mic setting's bars, as a talk uses them ([Mic] for what each is). */
    data class Levels(val begin: Double, val keep: Double, val minBegin: Double, val minKeep: Double, val gain: Int)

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
}
