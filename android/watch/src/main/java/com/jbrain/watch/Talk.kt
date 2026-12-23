package com.jbrain.watch

import android.os.SystemClock
import java.io.BufferedOutputStream
import java.io.IOException
import java.net.Socket
import kotlin.concurrent.thread

/** One talk: listening, a turn to the box for each thing said, the answer spoken, and listening
 * again, until about 20 s of quiet, "thanks", or [stop] (a tap). The mic is muted from the end of
 * what the owner said until jerv has finished speaking, so the watch never hears itself (version 1:
 * no talking over it). [ended] once it is over, for the service to go. */
class Talk(private val box: WatchBox, private val ended: (why: String) -> Unit) {
    @Volatile private var running = false
    @Volatile private var busy = false
    @Volatile private var line: Socket? = null
    @Volatile private var talkId: String? = null
    @Volatile private var lastHeard = 0L
    @Volatile private var endAfterAnswer = false
    @Volatile private var freshEar = false
    private val endpointer = Endpointer()
    /** Held while a turn's end and the mic's end of speech decide between them who unmutes. */
    private val turns = Any()
    private lateinit var voice: Voice

    fun start() {
        running = true
        Talks.begin()
        box.net.ask()
        lastHeard = SystemClock.elapsedRealtime()
        voice = Voice()
        if (!voice.ready) {
            Talks.add(TalkUi.Kind.NOTE, "The mic or speaker isn't free right now.")
            return finish("audio")
        }
        thread(name = "talk-mic") { listen() }
    }

    /** A tap: the voice is cut and the talk ends. */
    fun stop(why: String = "tap") {
        if (!running) return
        running = false
        runCatching { line?.close() }
        finish(why)
    }

    private fun listen() {
        val frame = ShortArray(Endpointer.FRAME)
        var heard: Utterance? = null
        voice.listen()
        while (running) {
            if (!voice.hear(frame)) break
            val now = SystemClock.elapsedRealtime()
            if (Talking.offerAddNetwork(box.net.askedAt, now, box.net.wifiUp) != Talks.ui.value.addNetwork) {
                Talks.set { it.copy(addNetwork = !it.addNetwork) }
            }
            if (busy) continue
            if (freshEar) {
                freshEar = false
                endpointer.reset()
            }
            when (val out = endpointer.feed(frame.copyOf())) {
                is Endpointer.Out.Quiet -> if (Talking.quietTooLong(lastHeard, now)) {
                    stop("quiet")
                    break
                }
                is Endpointer.Out.Began -> {
                    lastHeard = now
                    heard = Utterance().also { u ->
                        out.held.forEach(u::add)
                        thread(name = "talk-turn") { turn(u) }
                    }
                }
                is Endpointer.Out.Speech -> heard?.add(out.frame)
                is Endpointer.Out.Ended -> {
                    lastHeard = now
                    val said = heard
                    if (out.short || said == null) {
                        said?.drop()
                    } else {
                        // Muted until the turn is over, unless it is over already (no road at all).
                        synchronized(turns) {
                            if (!said.isDropped) {
                                busy = true
                                Talks.set { it.copy(phase = TalkUi.Phase.THINKING, doing = null) }
                            }
                            said.finish()
                        }
                    }
                    heard = null
                }
            }
            // The meter only when it moves visibly: the screen redraws for each change.
            if (kotlin.math.abs(endpointer.level - Talks.ui.value.level) > 0.05f) Talks.set { it.copy(level = endpointer.level) }
        }
    }

    /** One turn. A line that fails before the answer begins is dialed once more, the road looked for
     * anew, and the speech sent again from its start; the talk's id carries it on. */
    private fun turn(heard: Utterance) {
        try {
            tryTurn(heard)
        } catch (e: Exception) {
            // The talk was stopped under it (the speaker released, the line closed), or worse.
            if (running) offline()
        } finally {
            runCatching { line?.close() }
            line = null
            synchronized(turns) {
                heard.drop()
                busy = false
            }
            if (running) {
                // The tail of jerv's own voice is not the owner starting again.
                freshEar = true
                lastHeard = SystemClock.elapsedRealtime()
                if (Talks.ui.value.phase != TalkUi.Phase.OFFLINE) Talks.set { it.copy(phase = TalkUi.Phase.LISTENING, doing = null) }
                if (endAfterAnswer) stop("thanks")
            }
        }
    }

    private fun tryTurn(heard: Utterance) {
        var tries = 0
        while (running && !heard.isDropped) {
            val outcome = try {
                once(heard)
            } catch (e: IOException) {
                if (!running || heard.isDropped) return
                if (++tries < TRIES) {
                    box.lookAgain()
                    continue
                }
                offline()
                return
            }
            when (outcome) {
                Outcome.AGAIN -> continue
                Outcome.DONE -> return
            }
        }
    }

    private enum class Outcome { AGAIN, DONE }

    private fun once(heard: Utterance): Outcome {
        val opened = box.openLine(READ_MS)
        line = opened.raw
        try {
            return over(opened, heard)
        } finally {
            runCatching { opened.tls.close() }
        }
    }

    private fun over(opened: WatchBox.Line, heard: Utterance): Outcome {
        val tls = opened.tls
        Talks.set { it.copy(road = opened.road) }
        val out = BufferedOutputStream(tls.outputStream, 8 * 1024)
        out.write(TalkWire.head(talkId))
        val next = heard.reader()
        while (true) {
            val pcm = next() ?: break
            out.write(TalkWire.chunk(pcm))
            out.flush()
        }
        if (heard.isDropped) return Outcome.DONE
        out.write(TalkWire.LAST)
        out.flush()
        val input = tls.inputStream.buffered()
        val head = TalkWire.readHead(input)
        when (head.status) {
            200 -> Unit
            204 -> return Outcome.DONE
            // That talk is over on the box; this speech begins a new one.
            410 -> {
                talkId = null
                return Outcome.AGAIN
            }
            403 -> {
                box.pairing.wordsSeen = false
                Talks.set { it.copy(notLetIn = true) }
                Talks.add(TalkUi.Kind.NOTE, "The box hasn't let this watch in yet. Check the words in Settings, Devices.")
                running = false
                finish("refused")
                return Outcome.DONE
            }
            429 -> return note("Someone else is talking to jerv right now.")
            413 -> return note("That was too long for me. Try a shorter question.")
            else -> return note("The box had a problem (${head.status}).")
        }
        TalkWire.validId(head.header("x-talk-id"))?.let { talkId = it }
        if (Talks.ui.value.phase == TalkUi.Phase.OFFLINE) Talks.set { it.copy(phase = TalkUi.Phase.THINKING) }
        answer(Jt2Reader(TalkWire.body(input, head)))
        return Outcome.DONE
    }

    private fun note(text: String): Outcome {
        Talks.add(TalkUi.Kind.NOTE, text)
        return Outcome.DONE
    }

    /** Follows the answer as it comes: the words heard, what jerv is doing, its reminders and its
     * voice, the captions keeping up with the voice. */
    private fun answer(reader: Jt2Reader) {
        var said: String? = null
        var group: Jt2.Spoken? = null
        var played = 0L
        var whole = false
        try {
            while (running) {
                when (val r = reader.next() ?: break) {
                    is Jt2.Heard -> {
                        Talks.add(TalkUi.Kind.YOU, r.text)
                        if (Talking.isThanks(r.text)) endAfterAnswer = true
                    }
                    is Jt2.Status -> Talks.set { it.copy(doing = r.text.trimEnd('…', '.')) }
                    is Jt2.StepStart -> if (Talking.isHandOff(r.label)) {
                        Talks.add(TalkUi.Kind.HANDOFF, "→ jerv chat")
                    } else {
                        Talks.set { it.copy(doing = r.label) }
                    }
                    is Jt2.Reminder -> Talks.add(TalkUi.Kind.REMINDER, "⏰ ${r.chip}")
                    is Jt2.Answer -> {
                        said = r.text
                        Talks.add(TalkUi.Kind.JERV, r.text, if (r.speech) 0 else 1000)
                    }
                    is Jt2.Spoken -> {
                        group = r
                        played = 0
                    }
                    is Jt2.Pcm -> {
                        Talks.set { it.copy(phase = TalkUi.Phase.SPEAKING) }
                        voice.say(r.bytes)
                        played += r.bytes.size
                        group?.let { g -> Talks.said(Talking.spokenSoFar(g.from, g.to, g.bytes, played)) }
                    }
                    is Jt2.End -> {
                        whole = true
                        if (r.code == Jt2.END_FAILED && said == null) Talks.add(TalkUi.Kind.NOTE, r.why.ifBlank { "Something went wrong on the box." })
                    }
                    is Jt2.Alive, is Jt2.StepDone, is Jt2.Ids -> Unit
                }
            }
            voice.finish()
        } catch (e: IOException) {
            runCatching { voice.cut() }
            if (!running) return
        }
        Talks.said(1000)
        // A cut-off answer is still in the Watch chat; the next turn carries the talk on anew.
        if (!whole && running) Talks.add(TalkUi.Kind.NOTE, "Lost the line. Say it again, or read it in the app.")
    }

    private fun offline() {
        Talks.set { it.copy(phase = TalkUi.Phase.OFFLINE) }
        Talks.add(TalkUi.Kind.NOTE, "I can't reach the box right now. Try again near your phone or on Wi-Fi.")
    }

    /** The box is told the talk is over, Wi-Fi let go, the mic and speaker given back. */
    private fun finish(why: String) {
        running = false
        val id = talkId
        talkId = null
        thread(name = "talk-end") {
            id?.let(TalkWire::endPath)?.let { path -> runCatching { box.call("DELETE", path) } }
            // Unless a new talk began meanwhile, which goes on with the same Wi-Fi.
            if (!TalkService.talking) box.net.release()
        }
        runCatching { voice.cut() }
        thread(name = "talk-close") {
            // After the mic thread's last read.
            Thread.sleep(100)
            runCatching { voice.close() }
        }
        Talks.set { it.copy(phase = TalkUi.Phase.IDLE, level = 0f, doing = null, addNetwork = false) }
        ended(why)
    }

    private companion object {
        const val TRIES = 2

        /** The box says something at least every 8 s (ALIVE), so this much silence is a dead line. */
        const val READ_MS = 30_000
    }
}
