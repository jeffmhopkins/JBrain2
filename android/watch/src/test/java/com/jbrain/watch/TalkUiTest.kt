package com.jbrain.watch

import org.junit.Assert.assertEquals
import org.junit.Test

class TalkUiTest {
    @Test
    fun `the talks kept between launches come back as they were`() {
        val lines = listOf(
            TalkUi.Line(TalkUi.Kind.DIVIDER, "Thu 10:00 AM"),
            TalkUi.Line(TalkUi.Kind.YOU, "What time is it?"),
            TalkUi.Line(TalkUi.Kind.JERV, "Two lines,\nand a \\ and a \t tab."),
        )
        assertEquals(lines, TalkUi.decode(TalkUi.encode(lines)))
    }

    @Test
    fun `a kept file that is damaged gives what it can, never a crash`() {
        assertEquals(listOf(TalkUi.Line(TalkUi.Kind.YOU, "hi")), TalkUi.decode("NOPE\tx\nYOU\thi\nno tab"))
    }

    @Test
    fun `each talk begins under a line with its time, and an empty one leaves no line`() {
        Talks.set { TalkUi(lines = listOf(TalkUi.Line(TalkUi.Kind.JERV, "It's 10 AM."))) }
        Talks.begin("Thu 10:05 AM")
        Talks.begin("Thu 10:06 AM")
        assertEquals(
            listOf(TalkUi.Line(TalkUi.Kind.JERV, "It's 10 AM."), TalkUi.Line(TalkUi.Kind.DIVIDER, "Thu 10:06 AM")),
            Talks.ui.value.lines,
        )
        assertEquals(TalkUi.Phase.LISTENING, Talks.ui.value.phase)
    }

    @Test
    fun `a tap that carries the last talk on adds no line, and the screen still sees a new line at the cap`() {
        Talks.set { TalkUi(lines = List(TalkUi.MAX_LINES) { TalkUi.Line(TalkUi.Kind.JERV, "$it") }) }
        Talks.begin("Thu 10:07 AM", divider = false)
        assertEquals(TalkUi.MAX_LINES, Talks.ui.value.lines.size)
        assertEquals(TalkUi.Kind.JERV, Talks.ui.value.lines.last().kind)
        val before = Talks.ui.value.added
        Talks.add(TalkUi.Kind.YOU, "and tomorrow?")
        assertEquals(TalkUi.MAX_LINES, Talks.ui.value.lines.size)
        assertEquals(before + 1, Talks.ui.value.added)
    }

    @Test
    fun `a talk begun again, carried on or not, no longer shows the last one's miss`() {
        Talks.set { TalkUi(miss = TalkUi.Miss.NO_ANSWER) }
        Talks.begin("Thu 10:05 AM")
        assertEquals(null, Talks.ui.value.miss)
        Talks.set { it.copy(miss = TalkUi.Miss.NOT_CAUGHT) }
        Talks.begin("Thu 10:06 AM", divider = false)
        assertEquals(null, Talks.ui.value.miss)
    }
}
