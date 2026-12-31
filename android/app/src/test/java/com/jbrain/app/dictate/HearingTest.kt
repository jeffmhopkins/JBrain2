package com.jbrain.app.dictate

import java.io.IOException
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class HearingTest {
    private class FakeBox(
        // Each phrase's answer, by the first byte it streamed.
        val answers: Map<Byte, () -> String>,
        // The line carrying the phrase that begins with byte 1 fails as it is written.
        val failFirstLine: Boolean = false,
    ) : Hearing.Box {
        val streamed = Collections.synchronizedList(mutableListOf<ByteArray>())
        val wholes = Collections.synchronizedList(mutableListOf<ByteArray>())
        val cancelled = Collections.synchronizedList(mutableListOf<Int>())
        private var opened = 0
        private val failing = java.util.concurrent.atomic.AtomicBoolean(false)

        override fun open(): Hearing.Line {
            val n = synchronized(this) { opened++ }
            val got = java.io.ByteArrayOutputStream()
            return object : Hearing.Line {
                var failed = false

                override fun write(pcm: ByteArray) {
                    // The line of the phrase begun with byte 1, not the first opened: lines open on a
                    // pool, so a later phrase's can open first.
                    if (failFirstLine && pcm.firstOrNull() == 1.toByte() && failing.compareAndSet(false, true)) {
                        failed = true
                    }
                    if (failed) throw IOException("road changed")
                    got.write(pcm)
                }

                override fun finish(): Pair<Int, String> {
                    streamed += got.toByteArray()
                    // By what the line carried: lines open and finish in parallel, in any order.
                    val answer = answers.getValue(got.toByteArray().first())
                    return 200 to """{"text": "${answer()}"}"""
                }

                override fun cancel() {
                    cancelled += n
                }
            }
        }

        override fun whole(pcm: ByteArray): Pair<Int, String> {
            wholes += pcm
            return 200 to """{"text": "again"}"""
        }
    }

    private fun say(h: Hearing, vararg frames: ByteArray, kept: Boolean = true) {
        h.began()
        frames.forEach(h::audio)
        h.ended(kept)
    }

    @Test fun each_phrase_streams_and_its_words_come_back_in_the_order_said() {
        val slow = CountDownLatch(1)
        // The first answer is the slower one: the second must still wait for it.
        val box = FakeBox(mapOf(1.toByte() to { slow.await(5, TimeUnit.SECONDS); "one" }, 5.toByte() to { slow.countDown(); "two" }))
        val heard = Collections.synchronizedList(mutableListOf<String>())
        val h = Hearing(box, { heard += it }, { throw AssertionError(it.name) })
        say(h, byteArrayOf(1, 2), byteArrayOf(3, 4))
        say(h, byteArrayOf(5, 6))
        h.close()
        assertEquals(listOf("one", "two"), heard)
        assertTrue(box.wholes.isEmpty())
    }

    @Test fun each_kept_phrase_says_how_long_it_took_and_whether_it_went_again() {
        val box = FakeBox(mapOf(1.toByte() to { "one" }, 5.toByte() to { "two" }), failFirstLine = true)
        val told = Collections.synchronizedList(mutableListOf<String>())
        val now = 1_000L
        val h = Hearing(box, {}, { throw AssertionError(it.name) }, answered = { n, took, again, lost ->
            told += "$n $took $again $lost"
        }, clock = { now })
        say(h, byteArrayOf(1, 2))
        say(h, byteArrayOf(9), kept = false) // dropped: not counted, not numbered
        say(h, byteArrayOf(5, 6))
        h.close()
        assertEquals(listOf("0 0 true null", "1 0 false null"), told)
    }

    @Test fun the_phrases_still_being_heard_are_counted_up_and_back_to_none() {
        val box = FakeBox(mapOf(1.toByte() to { "one" }, 5.toByte() to { "two" }))
        val counts = Collections.synchronizedList(mutableListOf<Int>())
        val h = Hearing(box, {}, { throw AssertionError(it.name) }, waiting = { counts += it })
        say(h, byteArrayOf(1, 2))
        say(h, byteArrayOf(5, 6))
        say(h, byteArrayOf(9), kept = false) // a cough is never waited for
        h.close()
        assertEquals(1, counts.first())
        assertEquals(0, counts.last())
        assertEquals(4, counts.size)
        assertTrue(counts.all { it in 0..2 })
    }

    @Test fun a_cough_is_never_finished() {
        val box = FakeBox(emptyMap())
        val heard = mutableListOf<String>()
        val h = Hearing(box, { heard += it }, { throw AssertionError(it.name) })
        say(h, byteArrayOf(1, 2), kept = false)
        h.close()
        assertEquals(emptyList<String>(), heard)
        assertEquals(listOf(0), box.cancelled)
    }

    @Test fun a_line_lost_mid_phrase_sends_it_again_whole() {
        val box = FakeBox(emptyMap(), failFirstLine = true)
        val heard = Collections.synchronizedList(mutableListOf<String>())
        val h = Hearing(box, { heard += it }, { throw AssertionError(it.name) })
        say(h, byteArrayOf(1, 2), byteArrayOf(3, 4))
        h.close()
        assertEquals(listOf("again"), heard)
        assertArrayEquals(byteArrayOf(1, 2, 3, 4), box.wholes.single())
    }

    @Test fun a_box_with_no_speech_engine_says_so() {
        val box = object : Hearing.Box {
            override fun open() = object : Hearing.Line {
                override fun write(pcm: ByteArray) = Unit
                override fun finish() = 503 to "{}"
                override fun cancel() = Unit
            }
            override fun whole(pcm: ByteArray) = throw AssertionError("not again")
        }
        val trouble = Collections.synchronizedList(mutableListOf<Hearing.Trouble>())
        val counts = Collections.synchronizedList(mutableListOf<Int>())
        val h = Hearing(box, { throw AssertionError(it) }, { trouble += it }, waiting = { counts += it })
        say(h, byteArrayOf(1, 2))
        h.close()
        assertEquals(listOf(Hearing.Trouble.NO_STT), trouble)
        // A phrase that fails is still counted off, so the keyboard's mic doesn't stay amber.
        assertEquals(listOf(1, 0), counts)
    }

    @Test fun the_cutter_tells_a_live_listener_where_a_phrase_begins_and_ends() {
        val events = mutableListOf<String>()
        var bytes = 0
        val cutter = Ear.Cutter(live = object : Ear.Live {
            override fun began() { events += "began" }
            override fun audio(pcm: ByteArray) { bytes += pcm.size }
            override fun ended(kept: Boolean) { events += "ended $kept" }
        })
        val voice = FloatArray(Ear.RATE / 2) { (0.3 * kotlin.math.sin(2 * Math.PI * 220 * it / Ear.RATE)).toFloat() }
        val phrases = cutter.push(FloatArray(Ear.RATE / 2)) + cutter.push(voice) + cutter.push(FloatArray(Ear.RATE))
        assertEquals(listOf("began", "ended true"), events)
        assertEquals(1, phrases.size)
        // What was streamed is the phrase itself, up to where it was cut.
        assertTrue(bytes >= phrases[0].pcm.size)
    }
}
