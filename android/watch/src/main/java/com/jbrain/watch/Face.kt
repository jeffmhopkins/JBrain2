package com.jbrain.watch

/** What the talk screen's face says and how it looks, for a talk's state and the owner's listening
 * choice: the redesign's rules (docs/mocks/watch-app, E), kept out of the composables so they are
 * JVM-unit-tested. */
object Face {
    /** The brain button's look. Each differs in shape as well as colour: an outline at rest, a solid
     * disc while the mic is open, a pause badge, a broken ring with no line to the box. [HEARING] is
     * the open mic with a voice at it, a brighter disc in another colour, so the owner sees at once
     * that he is heard; [WRAPPING] is that voice gone quiet, the disc already the amber of what comes
     * next, so the end of what he said is answered as fast as its start. [FAILED] is a thing said that the box never answered. */
    enum class Look { IDLE, LISTENING, HEARING, WRAPPING, THINKING, SPEAKING, PAUSED, OFFLINE, FAILED }

    fun look(
        phase: TalkUi.Phase,
        paused: Boolean,
        miss: TalkUi.Miss? = null,
        hearing: Boolean = false,
        wrapping: Boolean = false,
    ): Look = when (phase) {
        TalkUi.Phase.IDLE -> when {
            miss == TalkUi.Miss.NO_ANSWER -> Look.FAILED
            // Not caught is no fault to show in red: the brain waits as it does at rest.
            miss == TalkUi.Miss.NOT_CAUGHT -> Look.IDLE
            paused -> Look.PAUSED
            else -> Look.IDLE
        }
        TalkUi.Phase.LISTENING -> if (hearing) Look.HEARING else if (wrapping) Look.WRAPPING else Look.LISTENING
        TalkUi.Phase.THINKING -> Look.THINKING
        TalkUi.Phase.SPEAKING -> Look.SPEAKING
        TalkUi.Phase.OFFLINE -> Look.OFFLINE
    }

    /** [transcribing] is the box still making words of what was said: its own stage, so the owner
     * knows he was heard to the end before he knows what was heard. */
    fun label(
        phase: TalkUi.Phase,
        paused: Boolean,
        miss: TalkUi.Miss? = null,
        hearing: Boolean = false,
        transcribing: Boolean = false,
        wrapping: Boolean = false,
    ): String = when (phase) {
        TalkUi.Phase.IDLE -> when {
            miss == TalkUi.Miss.NO_ANSWER -> "No answer"
            miss == TalkUi.Miss.NOT_CAUGHT -> "Didn't catch that"
            paused -> "Paused"
            else -> "Tap to talk"
        }
        TalkUi.Phase.LISTENING -> if (hearing) "Hearing you" else if (wrapping) "Got it" else "Listening"
        TalkUi.Phase.THINKING -> if (transcribing) "Transcribing" else "Thinking"
        TalkUi.Phase.SPEAKING -> "Speaking"
        TalkUi.Phase.OFFLINE -> "Offline"
    }

    /** The one line under the label, or none. [auto] is whether this talk listens on by itself. */
    fun sub(ui: TalkUi, auto: Boolean, paused: Boolean): String? = when (ui.phase) {
        TalkUi.Phase.IDLE -> when {
            ui.miss != null -> "Tap to try again"
            paused -> "Tap for one question"
            else -> null
        }
        // Auto listen opens the mic again by itself after a miss, so the miss is said here.
        TalkUi.Phase.LISTENING -> when {
            ui.miss == TalkUi.Miss.NOT_CAUGHT -> "Didn't catch that, go again"
            ui.wrapping -> "Go on, or I'll send it"
            auto -> if (ui.hearing) "Stop when you're done" else "Go ahead"
            else -> "Tap again to send"
        }
        // The words it heard, as soon as the box has them, so a mishearing is seen before the answer.
        TalkUi.Phase.THINKING -> ui.heard?.let { "\u201C$it\u201D" } ?: "Sending what you said"
        TalkUi.Phase.SPEAKING -> null
        TalkUi.Phase.OFFLINE -> ui.road?.label ?: "No Wi-Fi, phone not near"
    }

    /** The button along the bottom edge, named by what a tap on it does. */
    fun modeButton(setting: WatchSettings.Mode, paused: Boolean): String = when {
        setting == WatchSettings.Mode.TAP -> "Auto listen"
        paused -> "Resume"
        else -> "Pause"
    }

    /** What was answered to the last thing said, to fill the screen under the small brain: the lines
     * after the owner's last words. Only among the [fresh] newest lines, the ones added while this
     * screen has been open, so opening the app shows the brain and not yesterday's answer. A new
     * talk's time line with nothing under it yet does not end the answer: auto listen begins one by
     * itself after 20 s of quiet, with the answer still being read. */
    fun reply(lines: List<TalkUi.Line>, fresh: Int): List<TalkUi.Line> =
        lines.takeLast(fresh.coerceIn(0, lines.size))
            .dropLastWhile { it.kind == TalkUi.Kind.DIVIDER }
            .takeLastWhile { it.kind != TalkUi.Kind.YOU && it.kind != TalkUi.Kind.DIVIDER }

    /** The reply takes the screen once there is one and keeps it until the next thing is said. Under
     * [auto] listen that includes the mic it opens by itself (the small brain shows it); a mic the
     * owner opened with a tap gets the large brain. Not while the line is down or the thing said came
     * to nothing, when the large brain says so (the talk's own note is in History). */
    fun showsReply(
        phase: TalkUi.Phase,
        reply: List<TalkUi.Line>,
        auto: Boolean,
        miss: TalkUi.Miss? = null,
        transcribing: Boolean = false,
    ): Boolean =
        reply.isNotEmpty() && miss == null && phase != TalkUi.Phase.OFFLINE && (auto || phase != TalkUi.Phase.LISTENING) &&
            // The next thing has been said: the old answer makes way before the box has its words.
            !(phase == TalkUi.Phase.THINKING && transcribing)

    /** What a tap on the brain does, for a screen reader to say after the state. */
    fun tapDoes(phase: TalkUi.Phase, auto: Boolean = true): String = when (phase) {
        TalkUi.Phase.IDLE -> "talk"
        TalkUi.Phase.THINKING, TalkUi.Phase.SPEAKING -> "cut in"
        TalkUi.Phase.LISTENING -> if (auto) "stop" else "send"
        TalkUi.Phase.OFFLINE -> "stop"
    }

    /** Which of the two scrolling things a turn of the crown moves: true for the answer under the
     * small brain, false for the page it sits on. Down, the answer is read to its end and then the
     * page goes on to History and Settings; up, the page comes back to its top first and then the
     * answer scrolls back. Deciding by the way of the turn is what lets a read answer be scrolled
     * back up: the page at its top has nowhere to go. */
    fun crownTurnsAnswer(down: Boolean, compact: Boolean, pageAtTop: Boolean, answerHasMore: Boolean, answerAtTop: Boolean): Boolean =
        compact && pageAtTop && if (down) answerHasMore else !answerAtTop
}
