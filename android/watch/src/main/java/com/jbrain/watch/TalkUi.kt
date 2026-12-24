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
    /** A voice is at the mic this moment: from its first sound, ahead of the stricter decision that
     * something is being said, so the screen answers the owner at once. */
    val hearing: Boolean = false,
    /** What is being said has gone quiet, and will be sent if it stays so: shown from the first
     * moment of the pause, well ahead of the pause being long enough to end it. */
    val wrapping: Boolean = false,
    /** The words the box made of what was just said, once it has them; null while it transcribes. */
    val heard: String? = null,
    /** How the last thing said came to nothing, for the screen to say so until the owner speaks again. */
    val miss: Miss? = null,
    /** Wi-Fi never came: the watch's own Add network screen is offered. */
    val addNetwork: Boolean = false,
    /** The box would not have this watch: its words are to be checked in Device settings → Phones & watch. */
    val notLetIn: Boolean = false,
    /** Counts every line added, so the screen follows a new one even once [lines] is at its cap. */
    val added: Int = 0,
) {
    enum class Phase { IDLE, LISTENING, THINKING, SPEAKING, OFFLINE }

    /** [NOT_CAUGHT]: the box heard no words in it. [NO_ANSWER]: the box was not reached, refused, or
     * the line dropped before the answer was whole. */
    enum class Miss { NOT_CAUGHT, NO_ANSWER }

    /** [DIVIDER] parts one talk from the one before it, its text the time the new one began. */
    enum class Kind { YOU, JERV, REMINDER, HANDOFF, NOTE, DIVIDER }

    data class Line(val kind: Kind, val text: String)

    val label: String
        get() = when (phase) {
            Phase.IDLE -> "Tap to talk"
            Phase.LISTENING -> "Listening"
            Phase.THINKING -> doing ?: "Thinking"
            Phase.SPEAKING -> "Speaking"
            Phase.OFFLINE -> "Offline"
        }

    companion object {
        /** The talks kept to scroll back through, at most this many lines: the screen is small and
         * the whole of it is in the Watch chat on the phone. */
        const val MAX_LINES = 150

        /** The lines as kept between launches: one per line, kind then text, a newline in the text
         * escaped. Pure, so JVM-unit-tested. */
        fun encode(lines: List<Line>): String = lines.joinToString("\n") { line ->
            line.kind.name + "\t" + line.text.replace("\\", "\\\\").replace("\n", "\\n")
        }

        fun decode(text: String): List<Line> = text.lineSequence().mapNotNull { row ->
            val (kind, rest) = row.split('\t', limit = 2).takeIf { it.size == 2 } ?: return@mapNotNull null
            val k = Kind.entries.firstOrNull { it.name == kind } ?: return@mapNotNull null
            Line(k, unescape(rest))
        }.toList().takeLast(MAX_LINES)

        private fun unescape(s: String): String {
            val out = StringBuilder(s.length)
            var i = 0
            while (i < s.length) {
                val c = s[i]
                if (c == '\\' && i + 1 < s.length) {
                    out.append(if (s[i + 1] == 'n') '\n' else s[i + 1])
                    i += 2
                } else {
                    out.append(c)
                    i++
                }
            }
            return out.toString()
        }
    }
}

object Talks {
    private val state = MutableStateFlow(TalkUi())
    val ui: StateFlow<TalkUi> = state

    fun set(change: (TalkUi) -> TalkUi) = state.update(change)

    fun add(kind: TalkUi.Kind, text: String) = set {
        it.copy(lines = (it.lines + TalkUi.Line(kind, text)).takeLast(TalkUi.MAX_LINES), added = it.added + 1)
    }

    /** A new talk goes on under the ones before, past a line with the time it began, so the owner
     * can scroll back through them. */
    fun begin(time: String, divider: Boolean = true) = state.update { ui ->
        if (!divider) return@update TalkUi(phase = TalkUi.Phase.LISTENING, lines = ui.lines, added = ui.added)
        val lines = if (ui.lines.isEmpty() || ui.lines.last().kind == TalkUi.Kind.DIVIDER) {
            ui.lines.dropLastWhile { it.kind == TalkUi.Kind.DIVIDER }
        } else {
            ui.lines
        }
        TalkUi(
            phase = TalkUi.Phase.LISTENING,
            lines = (lines + TalkUi.Line(TalkUi.Kind.DIVIDER, time)).takeLast(TalkUi.MAX_LINES),
            added = ui.added + 1,
        )
    }

    fun file(context: android.content.Context) = java.io.File(context.filesDir, "talks.txt")

    /** The talks kept on the watch, in the app's own files, so a relaunch still scrolls back. */
    fun load(file: java.io.File) {
        val lines = runCatching { TalkUi.decode(file.readText()) }.getOrNull() ?: return
        set { if (it.lines.isEmpty()) it.copy(lines = lines) else it }
    }

    fun save(file: java.io.File) {
        runCatching { file.writeText(TalkUi.encode(ui.value.lines)) }
    }
}
