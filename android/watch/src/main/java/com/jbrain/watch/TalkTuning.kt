package com.jbrain.watch

import android.content.Context
import com.jbrain.boxlink.Tuning
import com.jbrain.boxlink.TuningStore
import kotlin.concurrent.thread

/** A talk's numbers, as the box tunes them (backend `device_tuning.WATCH`): the quiet that ends a
 * talk, the words that end it, how long a pause ends what was said, and each Mic setting's speech
 * bars. Each is kept within bounds that leave a talk working; unknown or out of bounds, the value
 * built in here is used. Pure, so it is JVM-unit-tested. */
class TalkTuning(t: Tuning = Tuning()) {
    val quietMs = t.long("talk.quiet_ms", Talking.QUIET_MS, 5_000, 120_000)
    val thanks = t.words("talk.thanks", Talking.THANKS)
    val holdFrames = t.int("talk.hold_frames", Endpointer.HOLD_FRAMES, 10, 200)
    // Never below the plain hold, which it grows from.
    val holdMaxFrames = t.int("talk.hold_max_frames", Endpointer.HOLD_MAX_FRAMES, 10, 400).coerceAtLeast(holdFrames)
    private val levels = WatchSettings.Mic.entries.associateWith { mic ->
        val own = mic.levels
        val name = "mic.${mic.name.lowercase()}"
        WatchSettings.Levels(
            begin = t.double("$name.begin", own.begin, 1.05, 10.0),
            keep = t.double("$name.keep", own.keep, 1.0, 10.0),
            minBegin = t.double("$name.min_begin", own.minBegin, 10.0, 5_000.0),
            minKeep = t.double("$name.min_keep", own.minKeep, 10.0, 5_000.0),
            gain = t.int("$name.gain", own.gain, 1, 8),
        )
    }

    fun levels(mic: WatchSettings.Mic): WatchSettings.Levels = levels.getValue(mic)

    companion object {
        @Volatile private var store: TuningStore? = null

        private fun store(context: Context): TuningStore = store ?: synchronized(this) {
            store ?: TuningStore(context, "/api/owner-devices/tuning/watch").also { store = it }
        }

        /** What the box last sent, for the next talk. */
        fun current(context: Context) = TalkTuning(store(context).current)

        /** Asks the box, when an hour has passed, off the main thread. */
        fun refreshIfDue(context: Context) {
            val app = context.applicationContext
            thread(name = "tuning") {
                store(app).refreshIfDue(System.currentTimeMillis()) { m, p ->
                    WatchBox.of(app).call(m, p).let { it.status to it.body }
                }
            }
        }
    }
}
