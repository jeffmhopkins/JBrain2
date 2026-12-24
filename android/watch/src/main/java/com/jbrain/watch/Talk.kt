package com.jbrain.watch

import android.media.AudioManager
import android.os.SystemClock
import java.io.BufferedOutputStream
import java.io.IOException
import java.net.Socket
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread

/** One talk: listening, a turn to the box for each thing said, the answer spoken, and listening
 * again, until about 20 s of quiet, "thanks", or [stop] (a tap). The mic is muted from the end of
 * what the owner said until jerv has finished speaking, so the watch never hears itself (version 1:
 * no talking over it). Where the owner has set a screen lock it stops when the watch locks: [locked]
 * is asked as it listens (always false with no lock).
 * [ended] once it is over, for the service to go. */
class Talk(
    private val box: WatchBox,
    private val audio: AudioManager,
    mode: WatchSettings.Mode,
    private val voiceOn: Boolean,
    private val locked: () -> Boolean,
    private val ended: (why: String, reply: String?, heardAny: Boolean, mode: WatchSettings.Mode) -> Unit,
) {
    @Volatile private var mode = mode
    @Volatile private var switched = false
    @Volatile private var running = false
    private val over = AtomicBoolean(false)
    /** Each turn's own line, so a turn that ends closes only its own; [stop] cuts them all. */
    private val lines = ConcurrentHashMap.newKeySet<Socket>()
    @Volatile private var talkId: String? = null
    @Volatile private var lastHeard = 0L
    @Volatile private var endAfterAnswer = false
    @Volatile private var lastReply: String? = null
    private val endpointer = Endpointer()
    private val ear = Ear()
    private lateinit var voice: Voice
    private var startedAt = 0L
    @Volatile private var sent = 0

    /** The turn whose reply a tap cut: tied to that turn, so a tap as it ends cannot reach the next. */
    @Volatile private var cutTurn: Utterance? = null

    fun start() {
        if (locked()) {
            Talks.add(TalkUi.Kind.NOTE, "Unlock the watch to talk.")
            return finish("locked")
        }
        running = true
        // A tap soon after the last answer carries that talk on, so the box still has what was said,
        // and it reads on under the same line.
        talkId = carried?.takeIf { SystemClock.elapsedRealtime() - it.second < CARRY_MS }?.first
        carried = null
        Talks.begin(
            java.time.LocalDateTime.now().format(java.time.format.DateTimeFormatter.ofPattern("EEE h:mm a")),
            divider = talkId == null,
        )
        box.net.ask()
        lastHeard = SystemClock.elapsedRealtime()
        startedAt = SystemClock.elapsedRealtime()
        voice = Voice(audio)
        if (!voice.ready) {
            Talks.add(TalkUi.Kind.NOTE, "The mic or speaker isn't free right now.")
            return finish("audio")
        }
        if (voiceOn) runCatching { voice.makeAudible() }
        thread(name = "talk-mic") { listen() }
    }

    /** The talk screen's own switch. To tap to talk while it is only listening: the mic goes off now,
     * the talk kept on the box for the next tap; mid-turn, once that answer is over. */
    fun switchTo(next: WatchSettings.Mode) {
        mode = next
        switched = true
        if (next == WatchSettings.Mode.TAP && running && !ear.muted && !ear.hearing) stop("answered")
    }

    /** A tap on a reply: the voice and the line are cut and the talk listens at once. The answer
     * already shown stays; the box still keeps the whole of it in the Watch chat. False when there
     * is no reply to cut, for the tap to mean what it always did. */
    fun interrupt(): Boolean {
        val phase = Talks.ui.value.phase
        if (!running || (phase != TalkUi.Phase.SPEAKING && phase != TalkUi.Phase.THINKING)) return false
        // Under the ear's lock, as the turn's end reads it: a tap as the turn gives the mic back is
        // either its cut or no cut at all.
        synchronized(ear) { cutTurn = ear.muting() ?: return false }
        if (::voice.isInitialized) runCatching { voice.cut() }
        lines.forEach { runCatching { it.close() } }
        return true
    }

    /** A tap: the voice is cut and the talk ends. */
    fun stop(why: String = "tap") {
        if (over.get()) return
        running = false
        lines.forEach { runCatching { it.close() } }
        finish(why)
    }

    private fun listen() {
        val frame = ShortArray(Endpointer.FRAME)
        var lockCheckedAt = 0L
        voice.listen()
        while (running) {
            if (!voice.hear(frame)) break
            val now = SystemClock.elapsedRealtime()
            // A watch taken off or locked mid-talk is no longer the owner's to talk from.
            if (now - lockCheckedAt >= LOCK_CHECK_MS) {
                lockCheckedAt = now
                if (locked()) {
                    stop("locked")
                    break
                }
            }
            if (Talking.offerAddNetwork(box.net.askedAt, now, box.net.wifiUp) != Talks.ui.value.addNetwork) {
                Talks.set { it.copy(addNetwork = !it.addNetwork) }
            }
            if (ear.muted) continue
            if (ear.takeFresh()) endpointer.reset()
            when (val out = endpointer.feed(frame.copyOf())) {
                is Endpointer.Out.Quiet -> if (Talking.quietTooLong(lastHeard, now)) {
                    stop("quiet")
                    break
                }
                is Endpointer.Out.Began -> {
                    lastHeard = now
                    val said = ear.began(out.held)
                    thread(name = "talk-turn") { turn(said) }
                }
                is Endpointer.Out.Speech -> ear.speech(out.frame)
                is Endpointer.Out.Ended -> {
                    lastHeard = now
                    // Muted until the turn is over, unless it is over already (no road at all).
                    if (!out.short) {
                        sent++
                        // Only real speech clears the last miss: a cough the endpointer drops does not.
                        if (Talks.ui.value.miss != null) Talks.set { it.copy(miss = null) }
                    }
                    if (ear.ended(out.short)) {
                        Talks.set { it.copy(phase = TalkUi.Phase.THINKING, doing = null) }
                    } else if (mode == WatchSettings.Mode.TAP && switched) {
                        // Switched to tap mid-speech, and it was only a cough: nothing to wait for.
                        stop("answered")
                        break
                    }
                }
            }
            // The meter only when it moves visibly: the screen redraws for each change.
            if (kotlin.math.abs(endpointer.level - Talks.ui.value.level) > 0.05f) Talks.set { it.copy(level = endpointer.level) }
        }
        // The mic gave out (or the talk ended): speech half-heard is never finished, so drop it.
        ear.close()
        if (running) stop("mic")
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
            // Only the turn that muted the mic gives it back; one for a dropped cough says nothing.
            val gaveBack: Boolean
            val wasCut: Boolean
            synchronized(ear) {
                gaveBack = ear.turnOver(heard)
                wasCut = cutTurn === heard
                if (wasCut) cutTurn = null
            }
            if (gaveBack && running) {
                lastHeard = SystemClock.elapsedRealtime()
                if (Talks.ui.value.phase != TalkUi.Phase.OFFLINE) Talks.set { it.copy(phase = TalkUi.Phase.LISTENING, doing = null) }
                if (endAfterAnswer) {
                    stop("thanks")
                } else if (mode == WatchSettings.Mode.TAP && !wasCut) {
                    // Cut off by a tap, the owner is about to say something else: listen for it.
                    stop("answered")
                }
            }
        }
    }

    private fun tryTurn(heard: Utterance) {
        var tries = 0
        while (running && !heard.isDropped) {
            val outcome = try {
                once(heard)
            } catch (e: IOException) {
                if (!running || heard.isDropped || cutTurn === heard) return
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
        lines += opened.raw
        try {
            // A stop that came while this line was dialing has already cut the others.
            if (!running) return Outcome.DONE
            return over(opened, heard)
        } finally {
            lines -= opened.raw
            runCatching { opened.tls.close() }
            runCatching { opened.raw.close() }
        }
    }

    private fun over(opened: WatchBox.Line, heard: Utterance): Outcome {
        val tls = opened.tls
        Talks.set { it.copy(road = opened.road) }
        val input = tls.inputStream.buffered()
        val head = TalkWire.answer(input) {
            val out = BufferedOutputStream(tls.outputStream, 8 * 1024)
            out.write(TalkWire.head(talkId, voiceOn))
            val next = heard.reader()
            while (true) {
                val pcm = next() ?: break
                out.write(TalkWire.chunk(pcm))
                out.flush()
            }
            if (heard.isDropped) return@answer false
            out.write(TalkWire.LAST)
            out.flush()
            true
        } ?: return Outcome.DONE
        when (head.status) {
            200 -> Unit
            // The watch gave up on the upload (a cough it dropped): nothing was asked.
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
        answer(Jt2Reader(TalkWire.body(input, head)), heard)
        return Outcome.DONE
    }

    private fun note(text: String): Outcome {
        Talks.add(TalkUi.Kind.NOTE, text)
        Talks.set { it.copy(miss = TalkUi.Miss.NO_ANSWER) }
        return Outcome.DONE
    }

    /** Follows the answer as it comes: the words heard, what jerv is doing, its reminders and its
     * voice. */
    private fun answer(reader: Jt2Reader, heard: Utterance) {
        val cut = { cutTurn === heard }
        var said: String? = null
        var whole = false
        try {
            while (running && !cut()) {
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
                    // The whole answer as soon as it comes, as the phone shows it: the voice follows.
                    is Jt2.Answer -> {
                        said = r.text
                        lastReply = r.text
                        Talks.add(TalkUi.Kind.JERV, r.text)
                    }
                    is Jt2.Pcm -> {
                        Talks.set { it.copy(phase = TalkUi.Phase.SPEAKING) }
                        voice.say(r.bytes)
                    }
                    is Jt2.End -> {
                        whole = true
                        if (r.code == Jt2.END_NOTHING) Talks.set { it.copy(miss = TalkUi.Miss.NOT_CAUGHT) }
                        if (r.code == Jt2.END_FAILED && said == null) {
                            Talks.add(TalkUi.Kind.NOTE, r.why.ifBlank { "Something went wrong on the box." })
                            Talks.set { it.copy(miss = TalkUi.Miss.NO_ANSWER) }
                        }
                    }
                    is Jt2.Alive, is Jt2.StepDone, is Jt2.Ids, is Jt2.Spoken -> Unit
                }
            }
            if (cut()) voice.cut() else voice.finish()
        } catch (e: IOException) {
            runCatching { voice.cut() }
            if (!running || cut()) return
        }
        // A cut-off answer is still in the Watch chat; the next turn carries the talk on anew.
        if (!whole && running && !cut()) {
            Talks.add(TalkUi.Kind.NOTE, "Lost the line. Say it again, or read it in the app.")
            Talks.set { it.copy(miss = TalkUi.Miss.NO_ANSWER) }
        }
    }

    /** What the box cannot see of the talk: how the owner was heard against the room, and whether
     * the answers' voice was played. Logged on the box as `watch.talk_report`. */
    private fun report(why: String): String {
        runCatching { voice.cut() }
        val ms = { bytes: Long -> bytes * 1000 / (Endpointer.RATE * 2) }
        return TalkWire.reportPath(
            why,
            linkedMapOf(
                "ms" to SystemClock.elapsedRealtime() - startedAt,
                "began" to endpointer.began.toLong(),
                "sent" to sent.toLong(),
                "short" to endpointer.shorts.toLong(),
                "floor" to endpointer.roomLevel.toLong(),
                "threshold" to endpointer.beginBar.toLong(),
                "peak" to endpointer.peak.toLong(),
                "voiced" to endpointer.voicedMean.toLong(),
                "received_ms" to ms(voice.receivedBytes),
                "played_ms" to voice.playedFrames * 1000 / Endpointer.RATE,
                "volume" to runCatching { voice.volume.toLong() }.getOrDefault(0L),
                "volume_max" to runCatching { voice.volumeMax.toLong() }.getOrDefault(0L),
                "out" to voice.routedTo.toLong(),
                "errors" to voice.errors.toLong(),
            ),
        )
    }

    private fun offline() {
        Talks.set { it.copy(phase = TalkUi.Phase.OFFLINE, miss = TalkUi.Miss.NO_ANSWER) }
        Talks.add(TalkUi.Kind.NOTE, "I can't reach the box right now. Try again near your phone or on Wi-Fi.")
    }

    /** The box is told the talk is over, Wi-Fi let go, the mic and speaker given back. */
    private fun finish(why: String) {
        if (!over.compareAndSet(false, true)) return
        running = false
        ear.close()
        val id = talkId
        talkId = null
        // Answered in tap mode: the talk is left open on the box for the next tap to carry on.
        val carry = why == "answered" && id != null
        if (carry) carried = id!! to SystemClock.elapsedRealtime()
        val report = if (::voice.isInitialized) report(why) else null
        thread(name = "talk-end") {
            if (!carry) id?.let(TalkWire::endPath)?.let { path -> runCatching { box.call("DELETE", path) } }
            report?.let { path -> runCatching { box.call("POST", path) } }
            // Unless a new talk began meanwhile, which goes on with the same Wi-Fi.
            if (!TalkService.talking) box.net.release()
        }
        if (::voice.isInitialized) runCatching { voice.cut() }
        if (::voice.isInitialized) thread(name = "talk-close") {
            // After the mic thread's last read.
            Thread.sleep(100)
            runCatching { voice.close() }
        }
        Talks.set { it.copy(phase = TalkUi.Phase.IDLE, level = 0f, doing = null, addNetwork = false) }
        ended(why, lastReply, sent > 0, mode)
    }

    private companion object {
        const val TRIES = 2

        /** Well under the 30 s the box keeps a talk after its stream ends: the watch counts from the
         * end of the voice, which plays on past it. */
        const val CARRY_MS = 18_000L

        @Volatile private var carried: Pair<String, Long>? = null

        /** The box says something at least every 8 s (ALIVE), so this much silence is a dead line. */
        const val READ_MS = 30_000

        /** How often the listening asks whether the watch has locked: often enough to stop within a
         * second, rarely enough that the system call costs nothing. */
        const val LOCK_CHECK_MS = 1_000L
    }
}
