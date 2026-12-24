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
    private val mic: WatchSettings.Mic,
    private val locked: () -> Boolean,
    private val tuned: TalkTuning = TalkTuning(),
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
    private val levels = tuned.levels(mic)
    private val endpointer = Endpointer(endFrames = tuned.holdFrames, maxEndFrames = tuned.holdMaxFrames, mic = levels)
    private val ear = Ear { Utterance(gain = levels.gain) }
    @Volatile private var added = 0
    private lateinit var voice: Voice
    private var startedAt = 0L
    @Volatile private var sent = 0

    /** A talk the owner ends by hand (tap to talk): what is recorded from the tap until [send]. */
    @Volatile private var capturing = false
    @Volatile private var sendAsked = false
    private var voicedAt = 0L

    /** Mic thread only: speech heard while jerv thinks, not yet enough to be more of the question. */
    private var adding: MutableList<ShortArray>? = null
    private var addingVoiced = 0

    /** Mic thread only: what is being said began as an answered question carried on. */
    private var carriedOn = false

    /** The turn the box has heard to its end and begun on: the box runs one turn at a time and does
     * not drop one whose line is cut, so past this the question can no longer be asked again whole. */
    @Volatile private var asked: Utterance? = null

    /** The turn jerv has begun to speak for: past that the mic hears jerv, not the owner. */
    @Volatile private var answering: Utterance? = null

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
        // The line first: voice still arriving during the fade would start the speaker up again.
        lines.forEach { runCatching { it.close() } }
        if (::voice.isInitialized) runCatching { voice.cut() }
        return true
    }

    /** Tap to talk's second tap, or the finger lifted after a hold: what was recorded is sent. False
     * when nothing is being recorded by hand, for the tap to mean what it does otherwise. */
    fun send(): Boolean {
        // A finger lifted before the mic's first frame counts too: it ends the recording as it opens.
        if (!running || !(capturing || (mode == WatchSettings.Mode.TAP && !ear.muted && !ear.hearing))) return false
        sendAsked = true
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
            val muted = ear.muted
            if (muted && !canAddMore()) {
                // Jerv is answering: what was half heard as more of the question is not.
                if (adding != null) {
                    adding = null
                    endpointer.reset()
                }
                continue
            }
            if (!muted && ear.takeFresh()) endpointer.reset()
            val heard = frame.copyOf()
            val out = endpointer.feed(heard)
            if (endpointer.voiceNow) voicedAt = now
            if (muted) {
                // Muted for jerv's answer, but until it comes the owner may still be adding to what
                // he said: the short pause that ended it keeps replies quick, and this takes in the
                // rest. Not at the first sound: a knock or a sleeve must not cost him his question,
                // so the turn is cut only once this much more has been said.
                when (out) {
                    is Endpointer.Out.Began -> {
                        adding = out.held.toMutableList()
                        addingVoiced = 0
                    }
                    // The pause that would end it comes as speech too: only a voice counts.
                    is Endpointer.Out.Speech -> adding?.let {
                        it.add(out.frame)
                        if (endpointer.voiceNow) addingVoiced++
                    }
                    is Endpointer.Out.Ended -> adding = null
                    is Endpointer.Out.Quiet -> Unit
                }
                adding?.takeIf { addingVoiced >= ADD_FRAMES }?.let {
                    adding = null
                    more(it, now)
                }
            } else if (capturing || (mode == WatchSettings.Mode.TAP && !ear.hearing)) {
                // Not over something auto listen is still hearing (a switch to tap mid-sentence):
                // that is let finish by its own pause.
                if (!byHand(heard, now)) break
            } else if (!bySound(out, now)) {
                break
            }
            show(now)
        }
        // The mic gave out (or the talk ended): speech half-heard is never finished, so drop it.
        ear.close()
        if (running) stop("mic")
    }

    /** Auto listen: the endpointer says where what is said begins and ends. False once the talk is
     * stopped. */
    private fun bySound(heard: Endpointer.Out, now: Long): Boolean {
        // A question carried on is longer than the detector knows: it is sent before the box's
        // minute, as a recording by hand is.
        val out = if (heard is Endpointer.Out.Speech && ear.heardFrames >= HAND_MAX_FRAMES) {
            endpointer.forget()
            Endpointer.Out.Ended(short = false)
        } else {
            heard
        }
        when (out) {
            is Endpointer.Out.Quiet -> if (Talking.quietTooLong(lastHeard, now, tuned.quietMs)) {
                stop("quiet")
                return false
            }
            is Endpointer.Out.Began -> {
                lastHeard = now
                val said = ear.began(out.held)
                Talks.set { it.copy(heard = null) }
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
                // More of a question is never a cough: the question it carries would go with it.
                val short = out.short && !carriedOn
                carriedOn = false
                if (out.short && !short) sent++
                if (ear.ended(short)) {
                    Talks.set { it.copy(phase = TalkUi.Phase.THINKING, doing = null, heard = null, hearing = false, wrapping = false) }
                } else if (mode == WatchSettings.Mode.TAP && switched) {
                    // Switched to tap mid-speech, and it was only a cough: nothing to wait for.
                    stop("answered")
                    return false
                }
            }
        }
        return true
    }

    /** Tap to talk: everything from the tap is what was said, until [send] (a second tap, or the
     * finger lifted). No pause ends it and no loudness is asked of it, so a quiet voice at arm's
     * length is sent whole. The line is dialed at the tap, while the owner speaks. False once the
     * talk is stopped. */
    private fun byHand(frame: ShortArray, now: Long): Boolean {
        // Its turn is over already (no road to the box): nothing is left to record for.
        if (capturing && !ear.hearing) {
            capturing = false
            sendAsked = false
            stop("offline")
            return false
        }
        if (!capturing) {
            capturing = true
            lastHeard = now
            val said = ear.began(emptyList())
            Talks.set { it.copy(heard = null) }
            thread(name = "talk-turn") { turn(said) }
        }
        ear.speech(frame)
        val frames = ear.heardFrames
        if (!sendAsked && frames < HAND_MAX_FRAMES) {
            // Left open with nobody speaking: the same 20 s that ends a quiet auto listen.
            if (voicedAt < lastHeard && Talking.quietTooLong(lastHeard, now, tuned.quietMs)) {
                stop("quiet")
                return false
            }
            return true
        }
        capturing = false
        sendAsked = false
        lastHeard = now
        // Two taps in a breath are a change of mind, not a question.
        val short = frames < HAND_MIN_FRAMES
        if (!ear.ended(short)) {
            stop("tap")
            return false
        }
        sent++
        Talks.set { it.copy(phase = TalkUi.Phase.THINKING, doing = null, heard = null, miss = null, hearing = false, wrapping = false) }
        return true
    }

    /** Only auto listen, and only until jerv has begun to answer the turn that holds the mic. */
    private fun canAddMore(): Boolean =
        mode == WatchSettings.Mode.LISTEN && Talks.ui.value.phase == TalkUi.Phase.THINKING &&
            ear.muting().let { it != null && it !== answering }

    /** The owner went on after his pause: the turn asking the first part is cut, as a tap would cut
     * it, and one that asks all of it begins. */
    private fun more(held: List<ShortArray>, now: Long) {
        val next = synchronized(ear) {
            val muting = ear.muting()
            // Too late to ask it again whole. The detector has still learned from it: speech this
            // soon after a pause lengthens the next one (GrowBot's adaptive hold), so the owner
            // is cut off once, not every time.
            val pair = if (muting === answering || muting === asked) null else ear.more(held)
            if (pair == null) {
                endpointer.forget()
                return
            }
            cutTurn = pair.first
            pair.second
        }
        lines.forEach { runCatching { it.close() } }
        // Whatever the cut turn heard (a "thanks" ahead of the rest) is no longer the whole of it.
        endAfterAnswer = false
        carriedOn = true
        lastHeard = now
        sent--
        added++
        Talks.set { it.copy(phase = TalkUi.Phase.LISTENING, doing = null, heard = null) }
        thread(name = "talk-turn") { turn(next) }
    }

    /** The meter and the colour of a voice, only when they move visibly: the screen redraws for
     * each change. The colour holds through the gaps between syllables. */
    private fun show(now: Long) {
        val ui = Talks.ui.value
        val open = ui.phase == TalkUi.Phase.LISTENING
        val hearing = open && voicedAt > 0 && now - voicedAt < VOICE_SHOWN_MS
        // Auto listen only: by hand, a pause is the owner's own and ends nothing.
        val wrapping = open && !hearing && !capturing && ear.hearing
        if (hearing != ui.hearing || wrapping != ui.wrapping || kotlin.math.abs(endpointer.level - ui.level) > 0.05f) {
            Talks.set { it.copy(level = endpointer.level, hearing = hearing, wrapping = wrapping) }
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
                        asked = heard
                        Talks.add(TalkUi.Kind.YOU, r.text)
                        Talks.set { it.copy(heard = r.text) }
                        if (Talking.isThanks(r.text, tuned.thanks)) endAfterAnswer = true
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
                        answering = heard
                        said = r.text
                        lastReply = r.text
                        Talks.add(TalkUi.Kind.JERV, r.text)
                    }
                    is Jt2.Pcm -> {
                        // From the first sound the speaker makes, the mic hears jerv, not the owner.
                        answering = heard
                        // Voice ahead of the answer is the box saying it is still looking: the
                        // screen does not claim the answer has begun.
                        if (said != null) Talks.set { it.copy(phase = TalkUi.Phase.SPEAKING) }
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
                "more" to added.toLong(),
                "mic" to mic.ordinal.toLong(),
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
        Talks.set { it.copy(phase = TalkUi.Phase.IDLE, level = 0f, hearing = false, wrapping = false, heard = null, doing = null, addNetwork = false) }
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

        /** A recording by hand under 0.3 s is two taps and no question; at 55 s it is sent as it is,
         * under the minute the box takes. */
        const val HAND_MIN_FRAMES = 15
        const val HAND_MAX_FRAMES = 55 * 50

        /** This much more said (0.24 s) is the owner going on, not a knock. */
        const val ADD_FRAMES = 12

        /** How long the voice's colour outlasts its last sound. */
        const val VOICE_SHOWN_MS = 300L
    }
}
