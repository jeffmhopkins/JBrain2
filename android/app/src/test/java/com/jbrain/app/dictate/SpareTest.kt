package com.jbrain.app.dictate

import com.jbrain.app.notify.BoxSession
import java.io.IOException
import java.util.Collections
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SpareTest {
    /** A box that fails as [fail] says: thrown from a dial, thrown at the end of a streamed line
     * only ("line"), thrown at every end ("read"), or refused; and [status] on every answer. */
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
                    if (fail == "read" || fail == "line") throw IOException("timed out")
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
    private val fell = mutableListOf<Spare.Why>()
    private val causes = mutableListOf<Throwable?>()
    private var warmed = 0
    private val heardHere = mutableListOf<Int>()
    private val phoneFailures = mutableListOf<Throwable>()
    private val shared = Spare.Down()

    private fun spare(
        box: Box,
        model: Boolean = true,
        glimpse: (() -> Glimpse)? = null,
        hear: (ByteArray) -> String = { heardHere += it.size; "from the phone" },
    ) =
        Spare(
            box,
            canHear = { model },
            hear = hear,
            fellOver = { why, cause -> fell += why; causes += cause },
            phoneFailed = { phoneFailures += it },
            warm = { warmed++ },
            down = shared,
            clock = { now },
            glimpse = glimpse,
        )

    private val shown = Collections.synchronizedList(mutableListOf<String>())
    private val glimpses = Collections.synchronizedList(mutableListOf<Int>())
    private fun glimpser(): () -> Glimpse {
        val screen = Glimpse.Screen { shown += it }
        val pace = Glimpse.Pace()
        return { Glimpse(screen, { glimpses += it.size; "so far" }, { it.run() }, pace, { 0L }) }
    }

    private fun listenLong(box: Hearing.Box): Pair<List<String>, List<Hearing.Trouble>> {
        val heard = Collections.synchronizedList(mutableListOf<String>())
        val trouble = Collections.synchronizedList(mutableListOf<Hearing.Trouble>())
        val h = Hearing(box, { heard += it }, { trouble += it })
        h.began()
        h.audio(ByteArray(Glimpse.STEP_BYTES))
        h.ended(true)
        h.close()
        return heard to trouble
    }

    // One listening at a time: phrases said together dial at once, before any has failed.
    private fun listen(box: Hearing.Box): Pair<List<String>, List<Hearing.Trouble>> {
        val heard = Collections.synchronizedList(mutableListOf<String>())
        val trouble = Collections.synchronizedList(mutableListOf<Hearing.Trouble>())
        val h = Hearing(box, { heard += it }, { trouble += it })
        h.began()
        h.audio(ByteArray(320))
        h.ended(true)
        h.close()
        return heard to trouble
    }

    @Test fun a_reachable_box_hears_and_the_phone_stays_out_of_it() {
        val (heard, trouble) = listen(spare(Box()))
        assertEquals(listOf("from the box"), heard)
        assertTrue(trouble.isEmpty())
        assertTrue(fell.isEmpty())
        assertTrue(heardHere.isEmpty())
        assertEquals(0, warmed)
    }

    @Test fun a_box_that_cant_be_dialled_is_heard_on_the_phone_and_said_so_with_why() {
        val box = Box(fail = "dial")
        val (heard, trouble) = listen(spare(box))
        assertEquals(listOf("from the phone"), heard)
        assertTrue(trouble.isEmpty())
        assertEquals(listOf(Spare.Why.UNREACHABLE), fell)
        assertEquals("no route", causes.single()?.message)
        // The whole phrase, not just what streamed before the dial failed; and no second dial.
        assertEquals(listOf(320), heardHere)
        assertTrue(box.wholes.isEmpty())
        assertEquals(1, warmed)
    }

    @Test fun a_line_that_dies_at_the_end_tries_the_box_whole_before_the_phone() {
        val box = Box(fail = "read")
        val (heard, _) = listen(spare(box))
        assertEquals(listOf("from the phone"), heard)
        assertEquals(listOf(320), box.wholes)
        assertEquals(listOf(Spare.Why.UNREACHABLE), fell)
    }

    @Test fun a_line_lost_once_is_still_the_box_that_hears() {
        val (heard, _) = listen(spare(Box(fail = "line")))
        assertEquals(listOf("from the box"), heard)
        assertTrue(fell.isEmpty())
        assertTrue(heardHere.isEmpty())
        // Warmed as the line faltered, in case the retry failed too; the window stays shut.
        assertEquals(1, warmed)
        assertEquals(0L, shared.until)
    }

    @Test fun a_box_whose_speech_to_text_fails_is_stood_in_for_and_said_apart() {
        val box = Box(status = 503)
        val (heard, trouble) = listen(spare(box))
        assertEquals(listOf("from the phone"), heard)
        assertTrue(trouble.isEmpty())
        assertEquals(listOf(Spare.Why.BOX_FAILED), fell)
        // Asked once more whole, as any failed line is.
        assertEquals(listOf(320), box.wholes)
    }

    @Test fun once_down_the_box_is_left_alone_for_a_while_across_mic_taps_then_tried_again() {
        val box = Box(fail = "dial")
        // A new Spare each listening, as each mic tap builds one, over the one shared window.
        listen(spare(box))
        now += Spare.DOWN_MS - 1
        listen(spare(box))
        listen(spare(box))
        assertEquals(1, box.dials)
        assertEquals(3, heardHere.size)
        // Warmed as it went down, not again for each phrase in the window.
        assertEquals(1, warmed)
        box.fail = null
        now += 1
        val (heard, _) = listen(spare(box))
        assertEquals(listOf("from the box"), heard)
        assertEquals(2, box.dials)
    }

    @Test fun without_the_model_the_box_trouble_is_told_as_before() {
        val box = Box(fail = "read")
        val (heard, trouble) = listen(spare(box, model = false))
        assertTrue(heard.isEmpty())
        assertEquals(listOf(Hearing.Trouble.UNREACHABLE), trouble)
        // Hearing's own second try still happens.
        assertEquals(listOf(320), box.wholes)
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

    @Test fun a_phone_that_cant_hear_either_tells_the_box_trouble_and_never_decodes_twice() {
        var tries = 0
        val fails: (ByteArray) -> String = { tries++; throw UnsatisfiedLinkError("no native library") }
        val dead = Box(fail = "dial")
        val (heard, trouble) = listen(spare(dead, hear = fails))
        assertTrue(heard.isEmpty())
        assertEquals(listOf(Hearing.Trouble.UNREACHABLE), trouble)
        assertEquals(1, tries)
        assertTrue(fell.isEmpty())
        assertEquals(1, phoneFailures.size)
        // The dial just failed: not dialled again from the whole phrase.
        assertEquals(1, dead.dials)
        assertTrue(dead.wholes.isEmpty())
        shared.until = 0
        val (_, failed) = listen(spare(Box(status = 500), hear = fails))
        assertEquals(listOf(Hearing.Trouble.FAILED), failed)
    }

    @Test fun in_the_window_a_phone_that_cant_hear_hands_the_phrase_to_the_box() {
        val box = Box(fail = "dial")
        var phoneWorks = true
        val spare = spare(box) { if (phoneWorks) "from the phone" else throw OutOfMemoryError() }
        listen(spare)
        box.fail = null
        phoneWorks = false
        val (heard, _) = listen(spare)
        assertEquals(listOf("from the box"), heard)
        // Skipped at the dial, asked only once the phone had failed.
        assertEquals(1, box.dials)
        assertEquals(listOf(320), box.wholes)
    }

    @Test fun nothing_heard_on_the_phone_is_not_told_as_heard() {
        val (heard, _) = listen(spare(Box(fail = "dial")) { "  " })
        assertTrue(heard.isEmpty())
        assertTrue(fell.isEmpty())
    }

    @Test fun in_the_window_the_phone_shows_live_words_then_types_its_own() {
        val box = Box(fail = "dial")
        listen(spare(box))
        val (heard, trouble) = listenLong(spare(box, glimpse = glimpser()))
        assertEquals(listOf("from the phone"), heard)
        assertTrue(trouble.isEmpty())
        assertEquals(listOf(Glimpse.STEP_BYTES), glimpses)
        // Shown while said, gone as its words land.
        assertEquals(listOf("so far", ""), shown)
        assertEquals(1, box.dials)
    }

    @Test fun in_the_window_a_live_phrase_nobody_can_hear_is_lost_once_not_sent_whole_again() {
        val box = Box(fail = "dial")
        listen(spare(box))
        box.fail = "read"
        val fails: (ByteArray) -> String = { throw OutOfMemoryError() }
        val (heard, trouble) = listenLong(spare(box, glimpse = glimpser(), hear = fails))
        assertTrue(heard.isEmpty())
        assertEquals(listOf(Hearing.Trouble.UNREACHABLE), trouble)
        // The box asked once, after the phone failed; Hearing did not send it whole a second time.
        assertEquals(listOf(Glimpse.STEP_BYTES), box.wholes)
        assertEquals(listOf("so far", ""), shown)
    }

    @Test fun a_reachable_box_never_glimpses_on_the_phone() {
        val (heard, _) = listenLong(spare(Box(), glimpse = glimpser()))
        assertEquals(listOf("from the box"), heard)
        assertTrue(glimpses.isEmpty())
        assertTrue(shown.isEmpty())
    }

    @Test fun in_the_window_a_lapsed_sign_in_on_a_live_phrase_is_told_not_resent() {
        val box = Box(fail = "dial")
        listen(spare(box))
        box.fail = null
        box.status = 401
        var tries = 0
        val fails: (ByteArray) -> String = { tries++; throw OutOfMemoryError() }
        val (heard, trouble) = listenLong(spare(box, glimpse = glimpser(), hear = fails))
        assertTrue(heard.isEmpty())
        assertEquals(listOf(Hearing.Trouble.REFUSED), trouble)
        assertEquals(1, tries)
        assertEquals(listOf(Glimpse.STEP_BYTES), box.wholes)
    }
}
