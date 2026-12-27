package com.jbrain.app.dictate

import java.util.concurrent.Executor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class GlimpseTest {
    private val shown = mutableListOf<String>()
    private val screen = Glimpse.Screen { shown += it }
    private val pace = Glimpse.Pace()
    private var now = 0L
    private val asked = mutableListOf<Int>()

    // Glimpses run when [runAll] says, so a test can hold one mid-flight.
    private val queued = ArrayDeque<Runnable>()
    private val later = Executor { queued += it }
    private fun runAll() { while (queued.isNotEmpty()) queued.removeFirst().run() }

    private fun glimpse(took: Long = 0, answer: (Int) -> String? = { "words at $it" }) =
        Glimpse(screen, { pcm -> asked += pcm.size; now += took; answer(pcm.size) }, later, pace, { now })

    private val step = ByteArray(Glimpse.STEP_BYTES)

    @Test fun each_second_of_new_speech_is_glimpsed_whole_and_shown() {
        val g = glimpse()
        g.write(ByteArray(Glimpse.STEP_BYTES - 2))
        runAll()
        assertTrue(asked.isEmpty())
        g.write(ByteArray(2))
        runAll()
        g.write(step)
        runAll()
        assertEquals(listOf(Glimpse.STEP_BYTES, 2 * Glimpse.STEP_BYTES), asked)
        assertEquals(listOf("words at ${Glimpse.STEP_BYTES}", "words at ${2 * Glimpse.STEP_BYTES}"), shown)
    }

    @Test fun a_slow_glimpse_waits_twice_its_time_before_the_next() {
        val g = glimpse(took = 500)
        g.write(step)
        runAll()
        g.write(step)
        runAll()
        assertEquals(1, asked.size)
        now += 1000
        g.write(ByteArray(1))
        runAll()
        assertEquals(2, asked.size)
    }

    @Test fun one_glimpse_at_a_time_across_phrases() {
        val first = glimpse()
        val second = glimpse()
        first.write(step)
        second.write(step)
        assertEquals(1, queued.size)
        runAll()
        second.write(ByteArray(1))
        runAll()
        assertEquals(2, asked.size)
    }

    @Test fun a_busy_model_shows_nothing_and_the_next_second_tries_again() {
        var busy = true
        val g = glimpse(answer = { if (busy) null else "now" })
        g.write(step)
        runAll()
        assertTrue(shown.isEmpty())
        busy = false
        g.write(step)
        runAll()
        assertEquals(listOf("now"), shown)
    }

    @Test fun a_phrase_that_lands_takes_its_words_away_and_a_late_glimpse_cant_bring_them_back() {
        val g = glimpse()
        g.write(step)
        runAll()
        g.write(step)
        g.stop()
        runAll()
        assertEquals(listOf("words at ${Glimpse.STEP_BYTES}", ""), shown)
        g.write(step)
        runAll()
        // The glimpse queued before the stop never asked the model, nor did anything after.
        assertEquals(1, asked.size)
    }

    @Test fun a_phrase_ending_leaves_the_next_phrases_words_alone() {
        val first = glimpse(answer = { "first" })
        val second = glimpse(answer = { "second" })
        first.write(step)
        runAll()
        second.write(step)
        runAll()
        first.stop()
        assertEquals(listOf("first", "second"), shown)
        second.stop()
        assertEquals(listOf("first", "second", ""), shown)
    }

    @Test fun trouble_clears_the_screen_once() {
        val g = glimpse()
        g.write(step)
        runAll()
        screen.clear()
        screen.clear()
        assertEquals(listOf("words at ${Glimpse.STEP_BYTES}", ""), shown)
        assertEquals(1, screen.shown)
    }

    @Test fun a_glimpse_that_throws_frees_the_model_for_the_next() {
        var fail = true
        val g = glimpse(answer = { if (fail) error("decode") else "ok" })
        g.write(step)
        runAll()
        fail = false
        g.write(step)
        runAll()
        assertEquals(listOf("ok"), shown)
    }

    @Test fun a_sealed_phrase_starts_no_glimpse_but_keeps_its_words_up() {
        val g = glimpse()
        g.write(step)
        runAll()
        g.write(step)
        g.seal()
        runAll()
        g.write(step)
        runAll()
        // The queued glimpse saw the seal and never asked the model.
        assertEquals(1, asked.size)
        assertEquals(listOf("words at ${Glimpse.STEP_BYTES}"), shown)
        g.stop()
        assertEquals(listOf("words at ${Glimpse.STEP_BYTES}", ""), shown)
    }
}
