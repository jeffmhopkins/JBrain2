package com.jbrain.watch

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update

/** What the talk screen shows (mock D, docs/mocks/watch-app/d-logo.html): the logo's state, the road
 * under it, and the talk as captions. The service writes it, the screen reads it. */
data class TalkUi(
    val phase: Phase = Phase.IDLE,
    val road: Talking.Road? = null,
    /** What jerv is doing while it thinks, from the box's STATUS and STEP records. */
    val doing: String? = null,
    val lines: List<Line> = emptyList(),
    val level: Float = 0f,
    /** Wi-Fi never came: the watch's own Add network screen is offered. */
    val addNetwork: Boolean = false,
    /** The box would not have this watch: its words are to be checked in Settings → Devices. */
    val notLetIn: Boolean = false,
) {
    enum class Phase { IDLE, LISTENING, THINKING, SPEAKING, OFFLINE }

    enum class Kind { YOU, JERV, REMINDER, HANDOFF, NOTE }

    /** [shown] is how much of a JERV line the voice has said, in thousandths. */
    data class Line(val kind: Kind, val text: String, val shown: Int = 1000)

    val label: String
        get() = when (phase) {
            Phase.IDLE -> "Tap to talk"
            Phase.LISTENING -> "Listening"
            Phase.THINKING -> doing ?: "Thinking"
            Phase.SPEAKING -> "Speaking"
            Phase.OFFLINE -> "Offline"
        }

    companion object {
        /** A talk's captions, never more than this: the screen is small and a talk is short. */
        const val MAX_LINES = 40
    }
}

object Talks {
    private val state = MutableStateFlow(TalkUi())
    val ui: StateFlow<TalkUi> = state

    fun set(change: (TalkUi) -> TalkUi) = state.update(change)

    fun add(kind: TalkUi.Kind, text: String, shown: Int = 1000) = set {
        it.copy(lines = (it.lines + TalkUi.Line(kind, text, shown)).takeLast(TalkUi.MAX_LINES))
    }

    /** How much of jerv's newest line has been said. */
    fun said(thousandths: Int) = set { ui ->
        val at = ui.lines.indexOfLast { it.kind == TalkUi.Kind.JERV }
        if (at < 0) ui else ui.copy(lines = ui.lines.toMutableList().also { it[at] = it[at].copy(shown = thousandths) })
    }

    /** A new talk starts with a clean screen. */
    fun begin() = state.update { TalkUi(phase = TalkUi.Phase.LISTENING) }
}
