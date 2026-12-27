package com.jbrain.app.dictate

import java.io.ByteArrayOutputStream
import java.util.concurrent.Executor
import java.util.concurrent.atomic.AtomicBoolean

/** Live words while a phrase is said, when the phone's own model hears it ([PhoneEar]): the phrase
 * so far, heard again whole about once a second. Parakeet Unified (the box's live engine) was
 * measured for the phone first and costs too much there: its 560 ms export ran at half real time
 * on four cores, and its 1120 ms export kept up only by holding two to three cores busy for the
 * whole phrase, besides a second 650 MB download. Hearing the phrase again on the model already on
 * the phone costs about a third of that, and its words so far read nearly as its final words do.
 *
 * Each glimpse waits at least twice as long as the last one took, so a slow phone (or a throttled
 * one) glimpses less often rather than falling behind, and the model is never asked twice at once:
 * [glance] answers null when it is busy (the last phrase's final words) or not yet loaded, and that
 * glimpse is skipped. As with the box's live words, these are only ever shown, never typed. */
class Glimpse(
    private val screen: Screen,
    private val glance: (ByteArray) -> String?,
    private val runner: Executor,
    private val pace: Pace,
    private val clock: () -> Long,
) {
    /** One listening's live words on screen: whichever phrase showed last owns them, so a phrase
     * that ends takes away only its own. [show] gets "" to show none. */
    class Screen(private val show: (String) -> Unit) {
        private var owner: Glimpse? = null
        @Volatile var shown = 0
            private set

        @Synchronized internal fun put(who: Glimpse, text: String) {
            if (who.over) return
            owner = who
            shown++
            show(text)
        }

        @Synchronized internal fun take(who: Glimpse) {
            who.over = true
            if (owner === who) clear()
        }

        /** Something went wrong: nothing live stays on screen over it. */
        @Synchronized fun clear() {
            if (owner != null) {
                owner = null
                show("")
            }
        }
    }

    /** Shared by a listening's phrases: one model, so one glimpse at a time, spaced by how long
     * the last took. */
    class Pace {
        internal val busy = AtomicBoolean(false)
        @Volatile internal var restUntil = 0L
    }

    private val pcm = ByteArrayOutputStream()
    private var glimpsedAt = 0
    @Volatile internal var over = false
    @Volatile private var sealed = false

    /** More of the phrase: glimpsed now if enough is new and the model is free. */
    fun write(bytes: ByteArray) {
        val sofar = synchronized(pcm) {
            pcm.write(bytes)
            if (over || sealed || pcm.size() - glimpsedAt < STEP_BYTES || clock() < pace.restUntil) return
            if (!pace.busy.compareAndSet(false, true)) return
            glimpsedAt = pcm.size()
            pcm.toByteArray()
        }
        runner.execute {
            try {
                // Sealed while it waited: the phrase's own words want the model now.
                if (sealed || over) return@execute
                val began = clock()
                val words = runCatching { glance(sofar) }.getOrNull()
                val ended = clock()
                pace.restUntil = ended + (ended - began) * REST_TIMES
                if (!words.isNullOrBlank()) screen.put(this, words)
            } finally {
                pace.busy.set(false)
            }
        }
    }

    /** The phrase has ended and its own words are about to be heard: no glimpse starts after
     * this, so none holds up that decode, but what shows stays until those words replace it. */
    fun seal() {
        sealed = true
    }

    /** The phrase's words have landed (or it was dropped): its live words go, and no late glimpse
     * can bring them back. */
    fun stop() = screen.take(this)

    companion object {
        /** About once a second of new speech, the box's lighter (1120 ms) live pace. */
        const val STEP_BYTES = Ear.RATE * 2 * 4 / 5
        const val REST_TIMES = 2
    }
}
