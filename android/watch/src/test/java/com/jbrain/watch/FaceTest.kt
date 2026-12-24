package com.jbrain.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FaceTest {
    private fun line(kind: TalkUi.Kind, text: String) = TalkUi.Line(kind, text)

    @Test
    fun `paused shows only at rest, and a talk in hand looks like any other`() {
        assertEquals(Face.Look.PAUSED, Face.look(TalkUi.Phase.IDLE, paused = true))
        assertEquals(Face.Look.IDLE, Face.look(TalkUi.Phase.IDLE, paused = false))
        assertEquals(Face.Look.LISTENING, Face.look(TalkUi.Phase.LISTENING, paused = true))
        assertEquals("Paused", Face.label(TalkUi.Phase.IDLE, paused = true))
        assertEquals("Tap to talk", Face.label(TalkUi.Phase.IDLE, paused = false))
        assertEquals("Listening", Face.label(TalkUi.Phase.LISTENING, paused = true))
    }

    @Test
    fun `the line under the label says what a tap does, or what jerv is at`() {
        assertEquals("Go ahead", Face.sub(TalkUi(TalkUi.Phase.LISTENING), auto = true, paused = false))
        assertEquals("Tap to cancel", Face.sub(TalkUi(TalkUi.Phase.LISTENING), auto = false, paused = false))
        assertEquals("Tap for one question", Face.sub(TalkUi(), auto = false, paused = true))
        assertNull(Face.sub(TalkUi(), auto = false, paused = false))
        val asked = listOf(line(TalkUi.Kind.YOU, "What time is it?"))
        assertEquals("What time is it?", Face.sub(TalkUi(TalkUi.Phase.THINKING, lines = asked), auto = false, paused = false))
        assertEquals(
            "Searching the web",
            Face.sub(TalkUi(TalkUi.Phase.THINKING, doing = "Searching the web", lines = asked), auto = false, paused = false),
        )
        assertEquals("No Wi-Fi, phone not near", Face.sub(TalkUi(TalkUi.Phase.OFFLINE), auto = false, paused = false))
    }

    @Test
    fun `a thing said that came to nothing is said on the face, over a pause, until the next try`() {
        val notCaught = TalkUi(miss = TalkUi.Miss.NOT_CAUGHT)
        assertEquals("Didn't catch that", Face.label(TalkUi.Phase.IDLE, paused = true, notCaught.miss))
        assertEquals(Face.Look.IDLE, Face.look(TalkUi.Phase.IDLE, paused = true, notCaught.miss))
        assertEquals("Tap to try again", Face.sub(notCaught, auto = false, paused = true))
        assertEquals("No answer", Face.label(TalkUi.Phase.IDLE, paused = false, TalkUi.Miss.NO_ANSWER))
        assertEquals(Face.Look.FAILED, Face.look(TalkUi.Phase.IDLE, paused = false, TalkUi.Miss.NO_ANSWER))
        // Auto listen has the mic open again already: the miss rides under "Listening".
        val again = TalkUi(TalkUi.Phase.LISTENING, miss = TalkUi.Miss.NOT_CAUGHT)
        assertEquals("Listening", Face.label(again.phase, paused = false, again.miss))
        assertEquals("Didn't catch that, go again", Face.sub(again, auto = true, paused = false))
        // The talk's own note about it does not take the screen from the brain.
        val note = listOf(line(TalkUi.Kind.NOTE, "I can't reach the box right now."))
        assertFalse(Face.showsReply(TalkUi.Phase.IDLE, note, auto = false, TalkUi.Miss.NO_ANSWER))
    }

    @Test
    fun `the bottom button is named by what it does`() {
        assertEquals("Auto listen", Face.modeButton(WatchSettings.Mode.TAP, paused = false))
        assertEquals("Pause", Face.modeButton(WatchSettings.Mode.LISTEN, paused = false))
        assertEquals("Resume", Face.modeButton(WatchSettings.Mode.LISTEN, paused = true))
    }

    @Test
    fun `the reply is what came after the owner's last words, and only from this opening`() {
        val lines = listOf(
            line(TalkUi.Kind.DIVIDER, "Wed 7:15 PM"),
            line(TalkUi.Kind.YOU, "Is the door closed?"),
            line(TalkUi.Kind.JERV, "Yes."),
            line(TalkUi.Kind.DIVIDER, "Thu 11:42 AM"),
            line(TalkUi.Kind.YOU, "Remind me at noon."),
            line(TalkUi.Kind.REMINDER, "noon"),
            line(TalkUi.Kind.JERV, "Done."),
        )
        assertEquals(lines.takeLast(2), Face.reply(lines, fresh = 4))
        assertEquals(lines.takeLast(1), Face.reply(lines, fresh = 1))
        assertEquals(emptyList<TalkUi.Line>(), Face.reply(lines.take(3), fresh = 0))
        assertEquals(emptyList<TalkUi.Line>(), Face.reply(lines.take(5), fresh = 2))
        assertEquals(lines.takeLast(2), Face.reply(lines, fresh = 99))
    }

    @Test
    fun `an answer stays up under auto listen's own open mic, and a tap or a lost line gets the large brain`() {
        val reply = listOf(line(TalkUi.Kind.JERV, "Done."))
        assertTrue(Face.showsReply(TalkUi.Phase.SPEAKING, reply, auto = false))
        assertTrue(Face.showsReply(TalkUi.Phase.IDLE, reply, auto = false))
        assertTrue(Face.showsReply(TalkUi.Phase.THINKING, reply, auto = false))
        assertTrue(Face.showsReply(TalkUi.Phase.LISTENING, reply, auto = true))
        assertFalse(Face.showsReply(TalkUi.Phase.LISTENING, reply, auto = false))
        assertFalse(Face.showsReply(TalkUi.Phase.OFFLINE, reply, auto = true))
        assertFalse(Face.showsReply(TalkUi.Phase.SPEAKING, emptyList(), auto = true))
    }

    @Test
    fun `the talk auto listen begins after a quiet does not take the answer away`() {
        val lines = listOf(
            line(TalkUi.Kind.YOU, "What time is it?"),
            line(TalkUi.Kind.JERV, "Noon."),
            line(TalkUi.Kind.DIVIDER, "Thu 12:01 PM"),
        )
        assertEquals(listOf(lines[1]), Face.reply(lines, fresh = 3))
        // Opened on a talk's bare time line, there is still nothing of this opening's to show.
        assertEquals(emptyList<TalkUi.Line>(), Face.reply(lines, fresh = 1))
    }
}
