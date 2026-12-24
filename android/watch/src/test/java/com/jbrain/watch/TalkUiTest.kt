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
}
