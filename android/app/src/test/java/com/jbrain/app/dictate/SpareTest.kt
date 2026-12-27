package com.jbrain.app.dictate

import com.jbrain.app.notify.BoxSession
import java.io.IOException
import java.util.Collections
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SpareTest {
    /** A box that fails as [fail] says: thrown from a dial, thrown at the end, or a status. */
    private class Box(var fail: String? = null, var status: Int = 200) : Hearing.Box {
        var dials = 0
        val wholes = Collections.synchronizedList(mutableListOf<Int>())

        override fun open(): Hearing.Line {
            dials++
            if (fail == "dial") throw IOException("no route")
            if (fail == "refused") throw BoxSession.Refused(403)
            return object : Hearing.Line {
                override fun write(pcm: ByteArray) = Unit
                override fun finish(): Pair<Int, String> {
                    if (fail == "read") throw IOException("timed out")
                    return status to """{"text":"from the box"}"""
                }
                override fun cancel() = Unit
            }
        }

        override fun whole(pcm: ByteArray): Pair<Int, String> {
            wholes += pcm.size
            if (fail == "refused") throw BoxSession.Refused(403)
            if (fail == "dial" || fail == "read") throw IOException("no route")
            return status to """{"text":"from the box"}"""
        }
    }

    private var now = 0L
    private val fell = mutableListOf<String>()
    private val heardHere = mutableListOf<Int>()

    private fun spare(box: Box, model: Boolean = true, hear: (ByteArray) -> String = { heardHere += it.size; "from the phone" }) =
        Spare(box, canHear = { model }, hear = hear, fellOver = { fell += it }, clock = { now })

    private fun say(h: Hearing, pcm: ByteArray = ByteArray(320)) {
        h.began()
        h.audio(pcm)
        h.ended(true)
    }

    private fun listen(box: Hearing.Box): Pair<List<String>, List<Hearing.Trouble>> {
        val heard = Collections.synchronizedList(mutableListOf<String>())
        val trouble = Collections.synchronizedList(mutableListOf<Hearing.Trouble>())
        val h = Hearing(box, { heard += it }, { trouble += it })
        say(h)
        h.close()
        return heard to trouble
    }

    @Test fun a_reachable_box_hears_and_the_phone_stays_out_of_it() {
        val (heard, trouble) = listen(spare(Box()))
        assertEquals(listOf("from the box"), heard)
        assertTrue(trouble.isEmpty())
        assertTrue(fell.isEmpty())
        assertTrue(heardHere.isEmpty())
    }

    @Test fun a_box_that_cant_be_dialled_is_heard_on_the_phone_and_said_so() {
        val box = Box(fail = "dial")
        val (heard, trouble) = listen(spare(box))
        assertEquals(listOf("from the phone"), heard)
        assertTrue(trouble.isEmpty())
        assertEquals(listOf("box_down"), fell)
        // The whole phrase, pre-roll and all, not just what streamed before the dial failed.
        assertEquals(listOf(320), heardHere)
        assertTrue(box.wholes.isEmpty())
    }

    @Test fun a_line_that_dies_at_the_end_is_heard_on_the_phone() {
        val (heard, _) = listen(spare(Box(fail = "read")))
        assertEquals(listOf("from the phone"), heard)
        assertEquals(listOf("unreachable"), fell)
    }

    @Test fun a_box_with_no_speech_engine_is_stood_in_for() {
        val (heard, trouble) = listen(spare(Box(status = 503)))
        assertEquals(listOf("from the phone"), heard)
        assertTrue(trouble.isEmpty())
        assertEquals(listOf("box_503"), fell)
    }

    @Test fun once_down_the_box_is_left_alone_for_a_while_then_tried_again() {
        val box = Box(fail = "dial")
        val spare = spare(box)
        // One listening after another: phrases said together dial at once, before any fails.
        repeat(3) { listen(spare) }
        // The first dial failed; the next two went straight to the phone.
        assertEquals(1, box.dials)
        assertEquals(3, heardHere.size)
        box.fail = null
        now += Spare.DOWN_MS
        val (heard, _) = listen(spare)
        assertEquals(listOf("from the box"), heard)
        assertEquals(2, box.dials)
    }

    @Test fun without_the_model_the_box_trouble_is_told_as_before() {
        val (heard, trouble) = listen(spare(Box(fail = "dial"), model = false))
        assertTrue(heard.isEmpty())
        assertEquals(listOf(Hearing.Trouble.UNREACHABLE), trouble)
        assertTrue(fell.isEmpty())
        val (_, noStt) = listen(spare(Box(status = 503), model = false))
        assertEquals(listOf(Hearing.Trouble.NO_STT), noStt)
    }

    @Test fun a_box_that_refused_the_phone_is_not_hidden() {
        val (heard, trouble) = listen(spare(Box(fail = "refused")))
        assertTrue(heard.isEmpty())
        assertEquals(listOf(Hearing.Trouble.REFUSED), trouble)
        assertTrue(fell.isEmpty())
    }

    @Test fun a_phone_model_that_fails_too_is_told_as_unreachable() {
        val (heard, trouble) = listen(spare(Box(fail = "dial")) { throw UnsatisfiedLinkError("no native library") })
        assertTrue(heard.isEmpty())
        assertEquals(listOf(Hearing.Trouble.UNREACHABLE), trouble)
        assertTrue(fell.isEmpty())
    }
}
