// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.Manifest
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Binder
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.Process
import android.os.SystemClock
import android.text.InputType
import android.view.inputmethod.EditorInfo
import helium314.keyboard.latin.utils.InputTypeUtils
import android.view.inputmethod.ExtractedTextRequest
import com.jbrain.voice.IHeard
import com.jbrain.voice.IVoice
import helium314.keyboard.latin.utils.Log
import helium314.keyboard.latin.settings.Settings
import helium314.keyboard.latin.utils.prefs
import java.io.IOException
import kotlin.math.log10
import kotlin.math.sqrt

/** Voice typing inside the keyboard, as Gboard's mic key does it: the keys stay up and the strip
 * above them says it is listening ([JBrainBar]). This keyboard records, as the input method on
 * screen may, and hands the audio to the JBrain app (`IVoice`), which cuts it into phrases, streams
 * each to the owner's box while it is still being said, and hands back the words; this keyboard
 * has no internet permission, so that is its only road out. The AI presets (Clean up, Shorten,
 * More formal) go the same way. */
class JBrainVoice(private val ime: LatinIME) {
    enum class State { OFF, STARTING, LISTENING }

    var state = State.OFF
        private set

    /** The meter, 0..1, while listening. */
    var level = 0f
        private set

    /** When [level] was last heard, so each reading is drawn once. */
    var levelAt = 0L
        private set

    /** Sound has come from the mic this listening. Until it does the mic may still be starting, or
     * held by another app, and a tap looks like it did nothing (owner, 2026-12-27). */
    var hearing = false
        private set

    /** The mic was tapped on and is not hearing yet: the app still binding, or the mic silent. */
    val connecting: Boolean get() = state == State.STARTING || (state == State.LISTENING && !hearing)

    /** Phrases said and still at the box being heard (the JBrain app counts them): the mic shows
     * it, through a pause and after a stop, until the last words land. */
    var transcribing = 0
        private set

    /** A short line for the strip (what failed, what was done), or null for the usual words. */
    var note: String? = null
        private set

    /** Something the strip shows changed. */
    var changed: () -> Unit = {}

    private val main = Handler(Looper.getMainLooper())
    private var service: IVoice? = null
    private var bound = false
    private var startWhenBound = false

    /** Bumped when the keyboard leaves a field: words still coming for it are dropped, while words
     * from a listening just stopped in the same field still land. */
    private var session = 0

    /** Each mic thread's own token: a quick stop and start can't leave an old one recording. */
    @Volatile private var micId = 0
    private var rewriteId = 0
    private var lastRewrite: Rewrite? = null
    /** The preset being rewritten (its button shows busy), or null. */
    var rewriting: String? = null
        private set(now) {
            if (field == now) return
            field = now
            changed()
        }

    private class Rewrite(val original: String, val replacement: String)

    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, binder: IBinder) {
            // The package may have been replaced since it was checked at bind.
            if (!genuine()) return unbind()
            service = IVoice.Stub.asInterface(binder)
            if (startWhenBound) {
                startWhenBound = false
                begin()
            }
        }

        override fun onServiceDisconnected(name: ComponentName) {
            service = null
            rewriting = null
            heardAll(0)
            if (state != State.OFF) stop(why = "app_gone")
        }

        // The JBrain app was updated or removed: this binding is over for good; the next show binds afresh.
        override fun onBindingDied(name: ComponentName) = unbind()

        override fun onNullBinding(name: ComponentName) = unbind()
    }

    private fun unbind() {
        noteable = null
        if (bound) runCatching { ime.unbindService(connection) }
        bound = false
        service = null
        rewriting = null
        heardAll(0) // nothing more will come to count it down
        if (state != State.OFF) stop(why = "app_unbound")
    }

    /** The JBrain app is there to hear for it: installed, and signed with this keyboard's own key
     * (the box signs both). Anything else holding its name gets no audio, no text, and no way to
     * type into a field. */
    fun available(): Boolean = genuine() && ime.packageManager.resolveService(Intent().setComponent(SERVICE), 0) != null

    private fun genuine(): Boolean = runCatching {
        ime.packageManager.checkSignatures(ime.packageName, SERVICE.packageName) == PackageManager.SIGNATURE_MATCH
    }.getOrDefault(false)

    /** The JBrain app takes the keyboard's own noise gate (IVoice.listenWith). */
    private fun listensWith(): Boolean = runCatching {
        ime.packageManager.getServiceInfo(SERVICE, PackageManager.GET_META_DATA).metaData?.getBoolean(LISTEN_WITH) == true
    }.getOrDefault(false)

    /** The JBrain app passes on how the text was written (IVoice.rewriteHow). */
    private fun rewritesHow(): Boolean = runCatching {
        ime.packageManager.getServiceInfo(SERVICE, PackageManager.GET_META_DATA).metaData?.getBoolean(REWRITE_HOW) == true
    }.getOrDefault(false)

    /** A callback from the JBrain app itself, not from whatever else got hold of the binder. */
    private fun fromApp(): Boolean = runCatching {
        ime.packageManager.checkSignatures(Process.myUid(), Binder.getCallingUid()) == PackageManager.SIGNATURE_MATCH
    }.getOrDefault(false)

    /** The keyboard came up: the app is bound now, so a tap on the mic starts at once. */
    fun shown() {
        if (!bound && available()) bound = runCatching { ime.bindService(Intent().setComponent(SERVICE), connection, Context.BIND_AUTO_CREATE) }.getOrDefault(false)
        // Only back in the app that asked, and soon after: never a mic that turns on elsewhere.
        val asked = askedIn
        if (asked != null) {
            askedIn = null
            if (granted() && asked.first == ime.currentInputEditorInfo?.packageName && SystemClock.elapsedRealtime() - asked.second < ASK_MS) start()
        }
    }

    /** The keyboard went down or moved to another field: the mic stops, and the words still coming
     * for what was said land only if they would land in the same place, which they can't now. */
    fun hidden() {
        clearLive()
        sentWith.reset()
        phraseSoFar = ""
        phraseShown = ""
        livePrefix = ""
        held = null
        livePaused = false
        stop(why = "hidden")
        session++
        heardAll(0) // the old field's words are dropped now, so nothing would count it down
        note = null
        lastRewrite = null
        lastTyped = null
        placed.clear()
        said.clear()
        swipedWords.clear()
        lastTypedEnd = -1
        if (rewriting != null) {
            rewriting = null
            rewriteId++
        }
    }

    /** The bar's Ask box, open over the app's field: [askDone] closes it. */
    var asking: (() -> Unit)? = null

    /** The field went away or changed under the Ask box: it closes, the keys back to the app. */
    fun askDone() {
        asking?.invoke()
    }

    /** Typing moves between the app's field and the Ask box: the mic stops, and words still
     * coming for what was said are dropped, never landing on the other side. */
    fun crossing() {
        clearLive()
        sentWith.reset()
        phraseSoFar = ""
        phraseShown = ""
        livePrefix = ""
        held = null
        livePaused = false
        stop(why = "crossing")
        session++
        heardAll(0)
        lastTyped = null
        lastTypedEnd = -1
        placed.clear()
    }

    /** Why the AI buttons can't work in this field (a password, a number, a private field), shown;
     * false when they can. */
    fun refusesHere(): Boolean {
        val editor = ime.currentInputEditorInfo
        // A field of key presses (a terminal's) has no text to rewrite, and the box can't be typed
        // into through it.
        val keys = (editor?.inputType ?: 0) and android.text.InputType.TYPE_MASK_CLASS == 0
        if (keys || keepsOut(editor?.inputType ?: 0)) return true.also { show(ime.getString(R.string.jbrain_voice_not_here)) }
        if (isPrivate(editor?.imeOptions ?: 0)) return true.also { show(ime.getString(R.string.jbrain_rewrite_private)) }
        return false
    }

    fun destroyed() {
        hidden()
        unbind()
    }

    // The owner's own stop (the mic tapped off, or left on in silence): with Clean up held on,
    // what this listening typed is cleaned once its last words land.
    fun toggle() = if (state == State.OFF) start() else stop(clean = true, why = "tap")

    fun start() {
        val editor = ime.currentInputEditorInfo
        if (keepsOut(editor?.inputType ?: 0)) return show(ime.getString(R.string.jbrain_voice_not_here))
        if (!granted()) {
            askedIn = (editor?.packageName ?: "") to SystemClock.elapsedRealtime()
            ime.startActivity(Intent(ime, JBrainMicActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            return
        }
        if (!genuine()) return show(ime.getString(R.string.jbrain_voice_no_app))
        note = null
        listenedFrom = SystemClock.elapsedRealtime()
        state = State.STARTING
        hearing = false
        changed()
        if (service == null) {
            startWhenBound = true
            shown()
            if (!bound) {
                state = State.OFF
                startWhenBound = false
                show(ime.getString(R.string.jbrain_voice_no_app))
                return
            }
            // An app that never answers the bind would leave the mic spinning for good.
            val tap = micId
            main.postDelayed({
                if (startWhenBound && micId == tap) {
                    stop(why = "bind_timeout")
                    show(ime.getString(R.string.jbrain_voice_no_app))
                }
            }, BIND_WAIT_MS)
            return
        }
        begin()
    }

    fun stop(clean: Boolean = false, why: String = "other") {
        if (clean && state != State.OFF && JBrainAi.autoClean(ime.prefs())) cleanWhenDone = listening
        startWhenBound = false
        micId++
        main.removeCallbacks(stillTaken)
        if (note == ime.getString(R.string.jbrain_voice_mic_taken)) {
            main.removeCallbacks(clearNote)
            clearNote.run()
        }
        if (state != State.OFF) {
            // Said whenever it ends, so a listening that stopped on its own says why (owner,
            // 2026-12-28: in a long dictation "it won't listen anymore").
            noted("mic_stopped", "why" to why, "listened_ms" to SystemClock.elapsedRealtime() - listenedFrom,
                "waiting" to transcribing, "live" to liveShown, "paused" to livePaused)
            state = State.OFF
            level = 0f
            changed()
        }
    }

    private var listenedFrom = 0L

    /** A line for the JBrain app's trail (IVoice.noted), which the debug API reads: this keyboard
     * can't send it itself. Plain fields only, nothing typed or said. */
    private fun noted(event: String, vararg fields: Pair<String, Any?>) {
        val voice = service ?: return
        if (!notes()) return
        val json = org.json.JSONObject()
        for ((k, v) in fields) json.put(k, v ?: org.json.JSONObject.NULL)
        runCatching { voice.noted(event, json.toString()) }
    }

    private fun notes(): Boolean = noteable ?: runCatching {
        ime.packageManager.getServiceInfo(SERVICE, PackageManager.GET_META_DATA).metaData?.getBoolean(NOTED) == true
    }.getOrDefault(false).also { noteable = it }

    // Read once a binding: an updated app ends it, and the next one reads it afresh.
    private var noteable: Boolean? = null

    private fun begin() {
        val voice = service ?: return stop(why = "no_app")
        // Half-typed words first: a phrase would otherwise land inside the composing one.
        ime.mInputLogic.finishInput()
        runStart = -1
        runMoved = false
        cleanWhenDone = -1
        placed.clear()
        listening++
        val pipe = try {
            ParcelFileDescriptor.createPipe()
        } catch (e: IOException) {
            return stop(why = "no_pipe")
        }
        val mine = session
        try {
            val heard = heard(mine, listening)
            if (listensWith()) voice.listenWith(pipe[0], JBrainAi.gate(ime.prefs()), heard)
            else voice.listen(pipe[0], heard)
        } catch (e: Exception) {
            pipe.forEach { it.close() }
            stop(why = "listen_refused")
            return show(ime.getString(R.string.jbrain_voice_no_app))
        }
        pipe[0].close()
        listenedFrom = SystemClock.elapsedRealtime()
        state = State.LISTENING
        hearing = false
        changed()
        val id = ++micId
        Thread({ record(pipe[1], id) }, "jbrain-mic").start()
    }

    private fun record(out: ParcelFileDescriptor, id: Int) {
        val recording = { micId == id }
        val min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val recorder = try {
            @Suppress("MissingPermission") // asked for in start()
            AudioRecord.Builder()
                .setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION)
                .setAudioFormat(AudioFormat.Builder().setSampleRate(RATE).setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                .setBufferSizeInBytes(maxOf(min, FRAME * 8))
                // Android hands a shared mic to a privacy-sensitive capture over an ordinary one, even one
                // with a screen on top, and between two of them to the latest started; it also keeps the
                // Assistant's hotword from hearing what is dictated.
                .setPrivacySensitive(true)
                .build()
        } catch (e: Exception) {
            null
        }
        val frame = ShortArray(FRAME)
        val bytes = ByteArray(FRAME * 2)
        var quietSince = SystemClock.elapsedRealtime()
        var shownAt = 0L
        var loudest = 0.0
        // Not on the first frame: a capture can read as silenced for a moment as it starts.
        var checkedAt = SystemClock.elapsedRealtime()
        var retook = false
        var muted = false
        var heardSound = false
        var toldSilent = false
        val began = SystemClock.elapsedRealtime()
        try {
            ParcelFileDescriptor.AutoCloseOutputStream(out).use { pipe ->
                if (recorder == null || recorder.state != AudioRecord.STATE_INITIALIZED) throw IOException("no mic")
                recorder.startRecording()
                while (recording()) {
                    val n = recorder.read(frame, 0, FRAME)
                    if (n <= 0) throw IOException("mic gave out")
                    var sum = 0.0
                    for (i in 0 until n) {
                        val s = frame[i].toInt()
                        bytes[2 * i] = s.toByte()
                        bytes[2 * i + 1] = (s shr 8).toByte()
                        sum += (s / 32768.0) * (s / 32768.0)
                    }
                    pipe.write(bytes, 0, n * 2)
                    val rms = sqrt(sum / n)
                    val now = SystemClock.elapsedRealtime()
                    if (!heardSound && rms > SOUND) {
                        heardSound = true
                        main.post {
                            if (recording() && !hearing) {
                                hearing = true
                                if (note == ime.getString(R.string.jbrain_voice_mic_silent)) {
                                    main.removeCallbacks(clearNote)
                                    clearNote.run()
                                }
                                changed()
                            }
                        }
                    }
                    // Still nothing but zeros: say so once, rather than spin on in silence.
                    if (!heardSound && !toldSilent && !muted && now - began > SILENT_MS) {
                        toldSilent = true
                        main.post { if (recording() && !hearing) show(ime.getString(R.string.jbrain_voice_mic_silent)) }
                    }
                    // A mic left on in a pocket is what this guards against; the silence of a mic another
                    // app holds isn't that.
                    if (rms > QUIET || muted) quietSince = now
                    if (now - quietSince > IDLE_OFF_MS) main.post { if (recording()) stop(clean = true, why = "idle") }
                    if (now - checkedAt > SILENCED_CHECK_MS) {
                        checkedAt = now
                        // Another app holding the mic leaves this one reading zeros with no error, so ask.
                        val silenced = recorder.activeRecordingConfiguration?.isClientSilenced == true
                        if (silenced && !retook) {
                            // Starting again makes this the latest capture, which wins the mic from any
                            // capture but a call; once per press, so two apps can't trade it back and forth.
                            retook = true
                            recorder.stop()
                            recorder.startRecording()
                            // A start the mic refused leaves it stopped, and the next read would say the
                            // mic gave out; it is held, not gone, so wait for it to let go.
                            if (recorder.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                                main.post { if (recording()) micTaken(true) }
                                while (recording() && recorder.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                                    Thread.sleep(SILENCED_CHECK_MS)
                                    recorder.startRecording()
                                }
                                main.post { if (recording()) micTaken(false) }
                                quietSince = SystemClock.elapsedRealtime()
                            }
                        } else if (silenced != muted) {
                            muted = silenced
                            if (!silenced) quietSince = now
                            main.post { if (recording()) micTaken(silenced) }
                        }
                    }
                    loudest = maxOf(loudest, rms)
                    if (now - shownAt > METER_MS) {
                        shownAt = now
                        // In decibels, over the span a voice on this raw mic actually covers: a quiet
                        // room (-56 dBFS) to speech close up (-28), so the ring swings with each word.
                        // The loudest frame since the last reading, so a syllable between two isn't missed.
                        val shown = ((20 * log10(maxOf(loudest, 1e-6)) - METER_FLOOR_DB) / METER_SPAN_DB).coerceIn(0.0, 1.0).toFloat()
                        loudest = 0.0
                        main.post {
                            if (state == State.LISTENING) {
                                level = shown
                                levelAt = SystemClock.elapsedRealtime()
                                changed()
                            }
                        }
                    }
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "mic: ${e.message}")
            main.post {
                if (recording()) {
                    stop(why = "mic_failed")
                    show(ime.getString(R.string.jbrain_voice_no_mic))
                }
            }
        } finally {
            runCatching { recorder?.stop() }
            recorder?.release()
        }
    }

    /** Shown for as long as another app has the mic, so a still ring says why. */
    private fun micTaken(taken: Boolean) {
        val words = ime.getString(R.string.jbrain_voice_mic_taken)
        main.removeCallbacks(stillTaken)
        if (taken) {
            show(words)
            main.postDelayed(stillTaken, NOTE_MS / 2)
        } else if (note == words) {
            clearNote.run()
        }
    }

    // Re-shown only over its own words, so a note from the box isn't covered.
    private val stillTaken: Runnable = Runnable {
        val mine = note == null || note == ime.getString(R.string.jbrain_voice_mic_taken)
        if (state != State.LISTENING) return@Runnable
        if (mine) micTaken(true) else main.postDelayed(stillTaken, NOTE_MS / 2)
    }

    private fun heard(mine: Int, listen: Int) = object : IHeard.Stub() {
        // Answers counted down against phrases landed tell a phrase answered with nothing heard
        // (never told as a phrase), which still counts toward a send's phrases.
        private var counted = 0
        private var landed = 0

        override fun phrase(text: String) {
            if (fromApp()) main.post {
                if (mine == session) {
                    landed++
                    val after = sentWith.forPhrase(listen, text, SystemClock.uptimeMillis())
                    val lands = after.text
                    if (after.cut > 0) noted("phrase_dropped", "chars" to after.cut, "kept" to lands.orEmpty().length, "dropped" to sentWith.dropped)
                    // An earlier phrase landing leaves the one still being said as it is.
                    if (!after.earlier) {
                        phraseSoFar = ""
                        phraseShown = ""
                        livePrefix = ""
                    }
                    if (lands == null) {
                        livePaused = false
                        // Live words the rest of it showed in the next message go with it.
                        clearLive()
                        return@post
                    }
                    // One edit: the live words taken out and the final ones put in apart had the
                    // field draw without them a moment, and the text flashed (owner, 2026-12-28).
                    val connection = ime.mInputLogic.mConnection
                    connection.beginBatchEdit()
                    try {
                        clearLive()
                        livePaused = false
                        type(withHeld(lands))
                    } finally {
                        connection.endBatchEdit()
                    }
                }
            }
        }

        override fun status(what: String) {
            if (fromApp()) main.post {
                // A note from a listening that has since been followed by another is stale.
                if (mine == session && listen == listening) {
                    // A falling back mid-listening still answers the phrase that went: the window
                    // stays, and closes on its own.
                    phraseSoFar = ""
                    phraseShown = ""
                    livePrefix = ""
                    noted("trouble", "what" to what, "live" to liveShown)
                    clearLive()
                    typeHeld()
                    trouble(what)
                }
            }
        }
        override fun rewritten(text: String) = Unit

        // Words from an earlier listening still land (never lost), but its count and end don't
        // touch the one that followed it.
        override fun done() {
            if (fromApp()) main.post {
                if (mine == session && listen == listening) {
                    sentWith.reset()
                    phraseSoFar = ""
                    phraseShown = ""
                    livePrefix = ""
                    clearLive()
                    livePaused = false
                    typeHeld()
                    heardAll(0)
                    if (cleanWhenDone == listen) {
                        cleanWhenDone = -1
                        cleanDictated()
                    }
                }
            }
        }

        override fun working(phrases: Int) {
            if (fromApp()) main.post {
                if (mine == session) {
                    val answered = counted - phrases
                    if (answered > 0) {
                        repeat(answered - landed) { sentWith.blank(listen) }
                        landed = maxOf(0, landed - answered)
                    }
                    // A phrase ended since the last live words: they were its, now waiting too.
                    if (phrases > counted && listen == listening) liveEnded = true
                    counted = phrases
                }
                if (mine == session && listen == listening) {
                    // None still out: every phrase said before a send has been answered, an empty
                    // one with no words to drop included, so the next message's are its own.
                    heardAll(phrases)
                }
            }
        }

        override fun partial(text: String) {
            if (fromApp()) main.post { if (mine == session) live(text, listen) }
        }
    }

    private fun heardAll(waiting: Int) {
        if (transcribing == waiting) return
        transcribing = waiting
        changed()
    }

    private fun trouble(what: String) {
        val words = when (what) {
            "no_stt" -> R.string.jbrain_voice_no_stt
            "refused" -> R.string.jbrain_voice_refused
            "unreachable" -> R.string.jbrain_voice_unreachable
            "on_phone" -> R.string.jbrain_voice_on_phone
            "on_phone_box_failed" -> R.string.jbrain_voice_on_phone_box_failed
            "nothing_heard" -> R.string.jbrain_voice_nothing_heard
            else -> R.string.jbrain_voice_failed
        }
        show(ime.getString(words))
    }

    private fun show(words: String) {
        note = words
        changed()
        main.removeCallbacks(clearNote)
        main.postDelayed(clearNote, noteMs(words))
    }

    /** The note shown is read again: as long again before it goes. */
    fun noteAgain() {
        val words = note ?: return
        main.removeCallbacks(clearNote)
        main.postDelayed(clearNote, noteMs(words))
    }

    private val clearNote = Runnable {
        note = null
        changed()
    }

    // ---- Live words: the phrase being said, as Gboard shows it ----

    // Shown as composing text (underlined, not yet the field's own), so taking it away leaves the
    // field exactly as it was; the phrase's own words then land through [type] as ever. Where it
    // goes is read once, when a phrase's first words show, because the text before the cursor
    // includes the composing text itself from then on.
    private var liveShown = false
    /** What the field shows as live words now, so a field changed under them is noticed. */
    private var liveText = ""
    private var liveBefore = ""
    private var liveAfter = ""
    /** Where the live words start in the field, so the field's own late word of them is known. */
    private var liveStart = -1
    /** The owner typed while a phrase was showing: no more live words until it lands. */
    private var livePaused = false

    private fun live(heard: String, listen: Int = listening) {
        if (heard.isEmpty()) {
            phraseSoFar = ""
            return clearLive()
        }
        // A late guess for the phrase that just ended carries on its words; a new phrase's doesn't.
        if (!samePhrase(phraseSoFar, heard) || phraseSoFar.isBlank()) liveEnded = false
        phraseSoFar = heard
        // Words of this phrase that already went with a sent message never show again; the rest of
        // what is said shows in the next one.
        val text = sentWith.forLive(listen, heard, SystemClock.uptimeMillis())
        if (text.isBlank()) return clearLive()
        // Not while paused: nothing new shows, and a prefix moved under what the box holds would
        // read an erased box as a send ([showsPhrase]).
        if (!livePaused) livePrefix = heard.substring(0, heard.length - text.length)
        val connection = ime.mInputLogic.mConnection
        if (livePaused || !connection.isConnected || keepsOut(ime.currentInputEditorInfo?.inputType ?: 0)) return
        if (liveShown && !stillShown()) return forgetLive("live")
        if (!liveShown) {
            ime.mInputLogic.finishInput()
            // Suggestions for a word the cursor sat on would stay up over the bar for a word no
            // longer being composed, and one picked would land beside it.
            ime.jbrainClearSuggestions()
            // A selection or a cursor inside a word: the phrase replaces it when it lands, and
            // showing it beside what it will replace would only mislead.
            if (connection.hasSelection()) return
            liveBefore = connection.getTextBeforeCursor(CONTEXT, 0)?.toString().orEmpty()
            liveAfter = connection.getTextAfterCursor(CONTEXT, 0)?.toString().orEmpty()
            liveStart = connection.expectedSelectionStart
        }
        val place = place(liveBefore, liveAfter, false, text, ime::jbrainKnowsWord)
        if (place.deleteBefore > 0 || place.deleteAfter > 0) return
        liveTarget = place.text.trimEnd()
        main.removeCallbacks(easeOn)
        val ease = JBrainAi.easeMs(ime.prefs())
        if (!liveShown) liveText = ""
        val from = easedFrom(liveText, liveTarget)
        val coming = words(liveTarget.substring(from.length))
        if (ease <= 0 || coming <= 1) return showLive(liveTarget)
        // What still stands stays; the words after it come in one by one (a few at a time past a
        // step's floor), all of them within [ease], so a burst never falls behind the speaker. The
        // first step replaces what showed at once: an empty set between would be read, when the
        // field answers late, as the owner moving the cursor.
        easeAt = from
        val steps = minOf(coming.toLong(), (ease / EASE_MIN_STEP_MS).coerceAtLeast(1)).toInt()
        easeWords = (coming + steps - 1) / steps
        easeStep = ease.toLong() / steps
        easeOn.run()
    }

    private fun showLive(text: String) {
        liveText = text
        phraseShown = "$livePrefix$text"
        ime.mInputLogic.mConnection.setComposingText(liveText, 1)
        liveShown = true
    }

    /** The live words still to show, eased toward one word at a time. */
    private var liveTarget = ""
    private var easeAt = ""
    private var easeWords = 1
    private var easeStep = 0L
    private val easeOn: Runnable = Runnable {
        if (livePaused || !ime.mInputLogic.mConnection.isConnected) return@Runnable
        if (liveShown && !stillShown()) return@Runnable forgetLive("ease")
        var next = easeAt
        repeat(easeWords) { next = nextWord(next, liveTarget) }
        easeAt = next
        showLive(next)
        if (next.length < liveTarget.length) main.postDelayed(easeOn, easeStep)
    }

    // The live words still sit just before the cursor; anything else (the app rewrote the field)
    // means they are no longer the keyboard's to touch. Asked of the field itself: the typing
    // engine's cache always ends with what the keyboard set.
    private fun stillShown(): Boolean =
        ime.jbrainTypingConnection()?.getTextBeforeCursor(liveText.length, 0)?.toString() == liveText

    private fun forgetLive(where: String) {
        main.removeCallbacks(easeOn)
        // The live words left in the field as they stand, underlined, until a key or a move.
        noted("live_lost", "where" to where, "chars" to liveText.length)
        liveShown = false
        livePaused = true
    }

    /** The message the live words were in went (Enter sent it, or the app emptied the box): the
     * words stay as they were sent, and that phrase's late answer is dropped, not typed into the
     * empty box after it (owner, 2026-12-29: "the message sent, and then the message was
     * rewritten as the keyboard finished the dictation"). */
    private val sentWith = SentWith()

    private fun sent(how: String) {
        main.removeCallbacks(easeOn)
        val connection = ime.mInputLogic.mConnection
        // Everything of the open phrase the box showed: what it shows now, and what an earlier send
        // took, so the phrase's later words are told from those even as speech carries on.
        val words = phraseShown
        if (connection.isConnected) connection.finishComposingText()
        if (how == "enter") typeHeld() else held = null
        noted("sent_over", "how" to how, "chars" to words.length, "waiting" to transcribing, "live" to liveShown, "heard" to phraseSoFar.length)
        // Only words the box showed went; a phrase it never showed lands in the next message whole.
        // The phrase shown, if it had ended, is one of those still out, not one after them.
        val before = if (liveEnded) maxOf(0, transcribing - 1) else transcribing
        if (words.isNotEmpty()) sentWith.sent(listening, words, before, SystemClock.uptimeMillis())
        // The words that went are no longer the box's: emptied again, it sent nothing more.
        livePrefix = phraseShown
        sentAt = SystemClock.uptimeMillis()
        liveShown = false
        livePaused = false
        // Nothing said before the send is cleaned from wherever the next message's words are.
        runMoved = true
    }

    /** What the open phrase's live guesses last said, shown or not, and how much of it was shown
     * in the box (what a send took); emptied as it lands. */
    private var phraseSoFar = ""
    private var phraseShown = ""
    /** The front of the live guess not shown, because a sent message already took it. */
    private var livePrefix = ""

    /** Words are still coming for this field: a send now takes some of them with it. */
    private fun inFlight(): Boolean = liveShown || phraseSoFar.isNotEmpty() || transcribing > 0

    private var sentAt = 0L

    // The phrase whose live words last showed has ended, and is being transcribed.
    private var liveEnded = false

    /** The box holds live words of the open phrase that haven't gone with a send: a box emptied
     * now went with them. Not just after a send, when the app empties it late. */
    private fun showsPhrase(): Boolean =
        phraseShown.length > livePrefix.length && SystemClock.uptimeMillis() - sentAt >= SENT_SETTLE_MS

    /** The app restarted the field (some empty the box that way on Send): an empty one is sent. */
    fun restarted() {
        if (!showsPhrase()) return
        val text = ime.jbrainTypingConnection()?.getExtractedText(ExtractedTextRequest().apply { hintMaxChars = 1 }, 0)?.text
        noted("box_restarted", "empty" to (text?.isEmpty()), "live" to liveShown)
        if (text != null && text.isEmpty()) sent("cleared")
    }

    // The box was last seen empty with words still coming, and taken as sent: told once.
    private var emptiedTold = false

    /** The app emptied the box while words were still coming (its own Send), whatever the keyboard
     * was showing: asked of every update, before any is taken for the keyboard's own late echo, so
     * no filter can hide it (owner, 2026-12-29: a send while a long phrase carried on came back). */
    private fun boxEmptied(selStart: Int, selEnd: Int, composingStart: Int) {
        if (selStart != 0 || selEnd != 0 || composingStart >= 0) {
            emptiedTold = false
            return
        }
        // The keyboard's own clears leave the box holding none of the phrase.
        if (emptiedTold || !showsPhrase()) return
        val field = ime.jbrainTypingConnection() ?: return
        // Asked twice: a WebView can answer the text around the cursor from before its last set.
        if (!emptied(selStart, selEnd, composingStart, field.getTextBeforeCursor(1, 0), field.getTextAfterCursor(1, 0)) ||
            field.getExtractedText(ExtractedTextRequest().apply { hintMaxChars = 1 }, 0)?.text?.isEmpty() != true) return
        emptiedTold = true
        sent("cleared")
    }

    private fun clearLive() {
        main.removeCallbacks(easeOn)
        if (!liveShown) return
        val connection = ime.mInputLogic.mConnection
        if (!connection.isConnected) return forgetLive("clear")
        // Not just before the cursor as set (the app changed a letter, or put the cursor past a
        // space it added), the live words are still the field's composing span, and an empty
        // set takes that span out wherever it is; a field the app rewrote has none, and the set
        // adds nothing. Left as they stood, they stayed underlined beside the final words
        // (owner, 2026-12-28).
        val shown = stillShown()
        if (!shown) noted("live_lost", "where" to "clear", "chars" to liveText.length, "cleared" to true)
        liveShown = false
        // Taken out of the box: a send now would not take them.
        phraseShown = livePrefix
        connection.setComposingText("", 1)
        connection.finishComposingText()
        // Where the cursor lands is known only when the words sat where they were set.
        if (shown) placed(liveStart)
    }

    /** The live words left in the field as typed, and taken off the front of their phrase as a
     * send's are ([sentWith]): its later guesses and its final hearing carry only what follows. */
    private fun keepLive() {
        main.removeCallbacks(easeOn)
        val words = phraseShown
        ime.mInputLogic.mConnection.finishComposingText()
        noted("live_kept", "chars" to liveText.length, "waiting" to transcribing)
        val before = if (liveEnded) maxOf(0, transcribing - 1) else transcribing
        if (words.isNotEmpty()) sentWith.sent(listening, words, before, SystemClock.uptimeMillis(), kept = true)
        livePrefix = phraseShown
        liveShown = false
    }

    // Punctuation pressed while a phrase's words were still coming in: it goes at that phrase's end,
    // where it was meant, not before words already said (owner, 2026-12-27).
    // With the live words it was pressed over, so an earlier phrase landing first doesn't take it,
    // and how many phrases have landed since: a second one takes it even if its words changed.
    private var held: String? = null
    private var heldOver = ""
    private var heldPassed = 0

    /** A punctuation key or a space while live words show: held for the end of their phrase, so
     * the key isn't typed now. Typed now, a space put the cursor before the words still coming,
     * took the live words away, and the phrase landed after it (owner, 2026-12-27). Two spaces
     * are a period and a space, as the keyboard's own double-space does. */
    fun holds(code: Int): Boolean {
        // Enter as the field's send: the message goes as it shows, live words and held keys in it,
        // and the late answers of phrases said before it are not typed into the box it left.
        if (code == '\n'.code && !newLineEnter() && inFlight()) {
            sent("enter")
            return false
        }
        // Only while words can still come: live words left up by an app that died are typed over.
        if (!liveShown || (state == State.OFF && transcribing == 0)) return false
        val now = held
        if (code == ' '.code) {
            when {
                now == null -> {
                    heldOver = liveText
                    heldPassed = 0
                    held = " "
                }
                // The double-space period, if the keyboard's own setting has it.
                now == " " && Settings.getValues().mUseDoubleSpacePeriod -> held = DOUBLE_SPACE
                !now.endsWith(' ') -> held = "$now "
            }
            return true
        }
        // Enter as a new line, not the field's send: typed now it went before the words still
        // coming, and the phrase landed after it (owner, 2026-12-28).
        if (code == '\n'.code && newLineEnter()) return holdsNewLine()
        if (code !in HELD_KEYS) return false
        val mark = String(Character.toChars(code))
        if (now == null) {
            heldOver = liveText
            heldPassed = 0
        }
        held = now?.trimEnd(' ')?.plus(mark) ?: mark
        return true
    }

    /** A new line (Enter in a field where it is one, or Shift+Enter) held as [holds] holds a key. */
    fun holdsNewLine(): Boolean {
        if (!liveShown || (state == State.OFF && transcribing == 0)) return false
        val now = held
        if (now == null) {
            heldOver = liveText
            heldPassed = 0
        }
        held = (now ?: "") + "\n"
        return true
    }

    private fun newLineEnter(): Boolean {
        val editor = ime.currentInputEditorInfo ?: return false
        val action = InputTypeUtils.getImeOptionsActionIdFromEditorInfo(editor)
        return action == EditorInfo.IME_ACTION_NONE
    }

    private fun withHeld(text: String): String {
        val mark = held ?: return text
        if (!samePhrase(heldOver, text) && heldPassed++ == 0) return text
        held = null
        return endWith(text, mark)
    }

    // A phrase dropped or never sent: the key still lands, now.
    private fun typeHeld() {
        val mark = held ?: return
        held = null
        val connection = ime.mInputLogic.mConnection
        if (connection.isConnected) connection.commitText(mark.replace(DOUBLE_SPACE, ". "), 1)
    }

    /** A key was pressed: live words step aside so the key lands where the owner meant. */
    fun typing() {
        clearLive()
        afterKey()
    }

    /** Backspace (or delete-word) over live words: they become the field's own text, so the key
     * erases them a letter at a time as anywhere else, and their phrase's final hearing brings
     * back only the words said after them. Stepped aside, the whole phrase went at one press and
     * then came back as it landed (owner, 2026-12-31: "I backspace it all ... and it refills it"). */
    fun erasing() {
        if (liveShown && ime.mInputLogic.mConnection.isConnected && stillShown()) keepLive() else clearLive()
        afterKey()
    }

    private fun afterKey() {
        typeHeld()
        if (state != State.OFF || transcribing > 0) livePaused = true
    }

    /** The owner moved the cursor while live words showed (LatinIME's selection update, before
     * the typing engine sees it, which would commit them as text): they are taken out of the
     * composing span, wherever it is, and the cursor put back where the owner left it, shifted
     * for the words taken out before it. True when that was done, so the update is not handled
     * again; the field's answer to it arrives as a fresh one. */
    fun cursorMoved(selStart: Int, selEnd: Int, composingStart: Int, composingEnd: Int): Boolean {
        // The field telling, late, of an earlier set of these live words: the cursor at the end of
        // a span that starts where they do. Live words change faster than some fields answer, and a
        // shorter guess between two longer ones reads as a move; taken for one, the words stopped
        // for the rest of the phrase. Swallowed whole, so the typing engine's cache isn't set back.
        // Checked with no live words showing too: the field's late word of the last live set can
        // arrive after its phrase has landed, and is no move. Handled here only while they show.
        if (ownUpdate(liveStart, selStart, selEnd, composingStart, composingEnd)) return liveShown
        // The field telling, late, of a cursor the keyboard itself set (a phrase typed, live words
        // cleared) while it still sits where the keyboard last put it. Read as a move it stopped
        // Clean up held on, and the typing engine, told of it, took up the last word again and
        // offered suggestions for it, only on the times the field answered late (owner,
        // 2026-12-27). Swallowed, so neither happens.
        val cache = ime.mInputLogic.mConnection
        if (cache.expectedSelectionEnd == cache.expectedSelectionStart &&
            lateOwn(placed, cache.expectedSelectionStart, SystemClock.uptimeMillis(), selStart, selEnd, composingStart, composingEnd) &&
            cursorIs(cache.expectedSelectionStart)) return true
        placed.clear() // a real move: none of the keyboard's earlier cursors can still be late
        // Anything else moved the cursor (a tap, an arrow, the app): the next phrase starts a run of
        // its own, and what was said before the move is not cleaned from wherever it now is.
        runMoved = true
        if (!liveShown) return false
        liveShown = false
        livePaused = true
        val connection = ime.mInputLogic.mConnection
        val ic = ime.jbrainTypingConnection() ?: return false
        // Only a composing span that is still exactly the live words is taken out. Anything else
        // is let go as it stands, so the next key can't replace it.
        if (composingStart < 0 || composingEnd - composingStart != liveText.length) {
            connection.finishComposingText()
            return false
        }
        val cut = liveText.length
        fun after(at: Int) = if (at >= composingEnd) at - cut else if (at > composingStart) composingStart else at
        phraseShown = livePrefix
        ic.beginBatchEdit()
        ic.setComposingText("", 1)
        ic.setSelection(after(selStart), after(selEnd))
        ic.endBatchEdit()
        // Edited past the typing engine's cache, which still holds the live words: read afresh.
        connection.resetCachesUponCursorMoveAndReturnSuccess(after(selStart), after(selEnd), false)
        return true
    }

    // ---- The words into the field ----

    // The last phrase typed and where it ended: a WebView (the box's own page) can answer the text
    // before the cursor from before that phrase landed, which ran two phrases together.
    private var lastTyped: String? = null
    private var lastTypedEnd = -1
    // Where this listening's words begin, for Clean up held on: from the first phrase's first word
    // to the cursor, with whatever the owner typed at its end in between. A move of the cursor
    // ([cursorMoved]) starts it again at the next phrase, so other text is never swept in.
    private var runStart = -1
    private var runMoved = false
    // Each listening's own number, so a late answer for an earlier one is never taken for it.
    private var listening = 0
    // The listening whose words are cleaned once its last ones land; -1 for none.
    private var cleanWhenDone = -1

    // What this field was given by voice and by swipe, so Clean up knows which slips to look for
    // where (owner, 2026-12-27). Matched against the text when it is sent, so whatever was since
    // deleted or retyped simply isn't found.
    private val said = Recent()
    private val swipedWords = Recent()

    /** A swiped word went into the field. */
    fun swiped(word: String) = swipedWords.keep(word.trim())

    /** A cursor the keyboard set, and when. */
    class Placed(val at: Int, val ms: Long)

    // Bare cursors the keyboard set (live words cleared, a phrase typed) and when, oldest first,
    // the last one where it stands now; taken off as the field tells of them.
    private val placed = ArrayList<Placed>()

    private fun placed(at: Int) {
        if (placed.lastOrNull()?.at == at) return
        placed += Placed(at, SystemClock.uptimeMillis())
        if (placed.size > MAX_PLACED) placed.removeAt(0)
    }

    // The field asked where its cursor is now: history alone would swallow a real tap at a spot
    // the keyboard set, should the field's word of its last cursor never come as set.
    private fun cursorIs(at: Int): Boolean {
        val now = ime.jbrainTypingConnection()?.getExtractedText(ExtractedTextRequest().apply { hintMaxChars = 0 }, 0)
            ?: return false
        return now.selectionStart == now.selectionEnd && now.startOffset + now.selectionStart == at
    }

    /** Every selection update, the belated ones too: the field's word of the keyboard's last cursor
     * means none before it can still come. */
    fun selectionReported(selStart: Int, selEnd: Int, composingStart: Int) {
        if (selStart == selEnd && placed.lastOrNull()?.at == selStart) placed.clear()
        boxEmptied(selStart, selEnd, composingStart)
    }

    private fun type(text: String) {
        val connection = ime.mInputLogic.mConnection
        if (!connection.isConnected || keepsOut(ime.currentInputEditorInfo?.inputType ?: 0)) return
        ime.mInputLogic.finishInput()
        var before = connection.getTextBeforeCursor(CONTEXT, 0)?.toString().orEmpty()
        val after = connection.getTextAfterCursor(CONTEXT, 0)?.toString().orEmpty()
        val selected = connection.hasSelection()
        val at = connection.expectedSelectionStart
        val last = lastTyped
        if (last != null && at == lastTypedEnd && !before.endsWith(last)) before += last
        val place = place(before, after, selected, text, ime::jbrainKnowsWord)
        connection.beginBatchEdit()
        // Through the cache-keeping connection, so where the cursor is stays known to it.
        if (place.deleteBefore > 0) connection.deleteTextBeforeCursor(place.deleteBefore)
        if (place.deleteAfter > 0) ime.jbrainTypingConnection()?.deleteSurroundingText(0, place.deleteAfter)
        connection.commitText(place.text, 1)
        connection.endBatchEdit()
        val landed = at - place.deleteBefore + (place.text.length - place.text.trimStart().length)
        if (runStart < 0 || landed < runStart || runMoved) runStart = landed
        runMoved = false
        lastTyped = place.text
        said.keep(place.text.trim())
        lastTypedEnd = at - place.deleteBefore + place.text.length
        placed(lastTypedEnd)
        ime.jbrainClearSuggestions()
        lastRewrite = null
    }

    // ---- The AI presets ----

    fun canUndo() = lastRewrite != null && rewriting == null

    /** The selection if there is one, else the whole field, rewritten by the box's model: with a
     * preset, or as the owner's own button's [instruction] asks. */
    fun rewrite(preset: String, instruction: String? = null, key: String = preset, writes: Boolean = false) {
        // The app's field, even with the Ask box open: that is the text being rewritten.
        val ic = ime.jbrainAppConnection() ?: return
        val editor = ime.currentInputEditorInfo
        if (rewriting != null || keepsOut(editor?.inputType ?: 0)) return
        if (isPrivate(editor?.imeOptions ?: 0)) return show(ime.getString(R.string.jbrain_rewrite_private))
        val voice = service ?: return show(ime.getString(R.string.jbrain_voice_no_app)).also { shown() }
        ime.mInputLogic.finishInput()
        val selected = ic.getSelectedText(0)?.toString().orEmpty()
        val read = ic.getExtractedText(ExtractedTextRequest().apply { hintMaxChars = 1 }, 0)?.text?.toString()
        val whole = read.orEmpty()
        val text = selected.ifEmpty { whole }
        // Ask in an empty box writes what it asks for, where there is nothing to rewrite (owner,
        // 2026-12-27); the box is told of no text at all, not of stray spaces. Only a box read as
        // empty: a field that can't say what it holds, or a blank highlight, is not one.
        if (writes && instruction != null && selected.isEmpty() && whole.isBlank() &&
            (read != null || (ic.getTextBeforeCursor(1, 0)?.isEmpty() == true && ic.getTextAfterCursor(1, 0)?.isEmpty() == true)))
            return send(voice, "", preset, instruction, key) { out -> replace(whole, out, wasSelection = false) }
        if (text.isBlank()) return show(ime.getString(R.string.jbrain_rewrite_empty))
        if (text.length > MAX_REWRITE) return show(ime.getString(R.string.jbrain_rewrite_long))
        send(voice, text, preset, instruction, key) { out -> replace(text, out, wasSelection = selected.isNotEmpty()) }
    }

    /** What this listening said, cleaned as the Clean up button would, once its last words have
     * landed: only from its first word to the cursor, and only while the field still reads so. */
    private fun cleanDictated() {
        val start = runStart
        runStart = -1
        val ic = ime.jbrainAppConnection() ?: return
        val editor = ime.currentInputEditorInfo
        val connection = ime.mInputLogic.mConnection
        if (start < 0 || runMoved || rewriting != null || state != State.OFF) return
        if (keepsOut(editor?.inputType ?: 0) || isPrivate(editor?.imeOptions ?: 0)) return
        val voice = service ?: return
        val end = connection.expectedSelectionStart
        if (connection.hasSelection() || end <= start || end - start > MAX_REWRITE) return
        val text = ic.getTextBeforeCursor(end - start, 0)?.toString() ?: return
        if (text.length != end - start || text.isBlank()) return
        send(voice, text, CLEAN_UP, null, CLEAN_UP) { out -> replaceBefore(text, out) }
    }

    private fun send(voice: IVoice, text: String, preset: String, instruction: String?, key: String, landed: (String) -> Unit) {
        // A phrase landing mid-rewrite would be lost under the replacement.
        stop(why = "rewrite")
        // The tapped button shows it is working; the bar keeps every other button where it is.
        main.removeCallbacks(clearNote)
        note = null
        rewriting = key
        val mine = ++rewriteId
        // A reply that never comes (the app ended mid-rewrite) must not leave the presets stuck.
        main.postDelayed({
            if (rewriting != null && rewriteId == mine) {
                rewriting = null
                // A JBrain app older than the own button drops the call without a word.
                show(ime.getString(if (instruction != null) R.string.jbrain_custom_no_answer else R.string.jbrain_voice_unreachable))
            }
        }, REWRITE_WAIT_MS)
        val answer = object : IHeard.Stub() {
            override fun phrase(text: String) = Unit
            override fun status(what: String) {
                if (!fromApp()) return
                main.post {
                    if (rewriteId != mine || rewriting == null) return@post
                    rewriting = null
                    trouble(what)
                }
            }
            override fun rewritten(out: String) {
                if (!fromApp()) return
                main.post {
                    if (rewriteId != mine || rewriting == null) return@post
                    rewriting = null
                    landed(out)
                }
            }
            override fun done() = Unit
            override fun working(phrases: Int) = Unit
            override fun partial(text: String) = Unit
        }
        try {
            // As JSON for the box: {"said": [...], "swiped": [...]}.
            val how = how(text, said.all(), swipedWords.all())?.let { (s, w) ->
                org.json.JSONObject().put("said", org.json.JSONArray(s)).put("swiped", org.json.JSONArray(w)).toString()
            }
            when {
                how != null && rewritesHow() -> voice.rewriteHow(text, preset, instruction, how, answer)
                instruction != null -> voice.rewriteAs(text, instruction, answer)
                else -> voice.rewrite(text, preset, answer)
            }
        } catch (e: Exception) {
            rewriting = null
            show(ime.getString(R.string.jbrain_voice_no_app))
        }
    }

    private fun replace(original: String, out: String, wasSelection: Boolean) {
        val ic = ime.jbrainAppConnection() ?: return
        placed.clear() // the field's word of this edit is a move the typing engine must hear
        ic.beginBatchEdit()
        if (!wasSelection) {
            val now = ic.getExtractedText(ExtractedTextRequest().apply { hintMaxChars = 1 }, 0)?.text?.toString() ?: ""
            // Changed while the box was thinking: replacing it all would throw that away.
            if (now != original) {
                ic.endBatchEdit()
                return show(ime.getString(R.string.jbrain_rewrite_moved))
            }
            ic.setSelection(0, original.length)
        } else if (ic.getSelectedText(0)?.toString() != original) {
            ic.endBatchEdit()
            return show(ime.getString(R.string.jbrain_rewrite_moved))
        }
        ic.commitText(out, 1)
        ic.endBatchEdit()
        lastRewrite = Rewrite(original, out)
        lastTyped = null
        changed() // the text changing is the answer; Undo lights up beside it
    }

    /** [original], just before the cursor, swapped for [out]; Undo puts it back as for a button. */
    private fun replaceBefore(original: String, out: String) {
        val ic = ime.jbrainAppConnection() ?: return
        placed.clear() // the field's word of this edit is a move the typing engine must hear
        ic.beginBatchEdit()
        if (ic.getTextBeforeCursor(original.length, 0)?.toString() != original) {
            ic.endBatchEdit()
            return show(ime.getString(R.string.jbrain_rewrite_moved))
        }
        // The space either side is the field's, not the words': a model trims it, and the cleaned
        // words would then run into the text after them.
        val lead = original.takeWhile(Char::isWhitespace)
        val trail = original.takeLastWhile(Char::isWhitespace)
        val words = lead + out.trim() + trail
        ic.deleteSurroundingText(original.length, 0)
        ic.commitText(words, 1)
        ic.endBatchEdit()
        lastRewrite = Rewrite(original, words)
        lastTyped = null
        changed()
    }

    /** Clean up held on or off (a long press on it). Only its ring says so: a note would cover
     * the bar's buttons (owner, 2026-12-27). */
    fun toggleAutoClean() {
        JBrainAi.setAutoClean(ime.prefs(), !JBrainAi.autoClean(ime.prefs()))
        changed()
    }

    fun undo() {
        // Greyed while a rewrite is out: the text it would put back is about to be replaced.
        if (rewriting != null) return
        val ic = ime.jbrainAppConnection() ?: return
        val last = lastRewrite ?: return show(ime.getString(R.string.jbrain_nothing_to_undo))
        lastRewrite = null
        if (ic.getTextBeforeCursor(last.replacement.length, 0)?.toString() != last.replacement) {
            return show(ime.getString(R.string.jbrain_undo_moved))
        }
        ic.beginBatchEdit()
        ic.deleteSurroundingText(last.replacement.length, 0)
        ic.commitText(last.original, 1)
        ic.endBatchEdit()
        changed()
    }

    private fun granted() = ime.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    /** What to do to the field so a phrase lands at the cursor, as the JBrain composer's
     * `placePhrase` does: a selection is replaced, a cursor strictly inside a word replaces that
     * word (a misheard word is fixed by tapping into it and saying it again), and otherwise the
     * words go in with a space either side. */
    class Place(val deleteBefore: Int, val deleteAfter: Int, val text: String)

    companion object {
        private const val TAG = "JBrainVoice"
        val SERVICE = ComponentName("com.jbrain.app", "com.jbrain.app.dictate.VoiceService")
        private const val LISTEN_WITH = "com.jbrain.voice.LISTEN_WITH"
        private const val REWRITE_HOW = "com.jbrain.voice.REWRITE_HOW"
        private const val NOTED = "com.jbrain.voice.NOTED"
        /** Two spaces held: the double-space period. */
        const val DOUBLE_SPACE = "  "
        // A step any shorter reads as words arriving together, the jump easing is to smooth.
        private const val EASE_MIN_STEP_MS = 30L
        private val HELD_KEYS = setOf('.'.code, ','.code, '?'.code, '!'.code)

        /** The longest start of [target] that [shown] already has, ending at a word's end. */
        fun easedFrom(shown: String, target: String): String {
            var same = 0
            while (same < shown.length && same < target.length && shown[same] == target[same]) same++
            if (same == target.length) return target
            if (same == shown.length && (same == 0 || target[same].isWhitespace())) return shown
            while (same > 0 && !target[same - 1].isWhitespace()) same--
            return target.substring(0, same).trimEnd()
        }

        /** [shown] and the next word of [target] after it. */
        fun nextWord(shown: String, target: String): String {
            var at = shown.length
            while (at < target.length && target[at].isWhitespace()) at++
            while (at < target.length && !target[at].isWhitespace()) at++
            return target.substring(0, at)
        }

        fun words(text: String): Int = text.split(' ', '\n').count { it.isNotEmpty() }

        /** The box is empty, with nothing composing in it: whatever showed there was sent. */
        fun emptied(selStart: Int, selEnd: Int, composingStart: Int, before: CharSequence?, after: CharSequence?): Boolean =
            selStart == 0 && selEnd == 0 && composingStart < 0 && before.isNullOrEmpty() && after.isNullOrEmpty()

        /** The phrases a sent message took with it. Every answer that lands after the send is one
         * of them until the one whose live words were sent (answers land in the order said), or a
         * few, or a while: a phrase begun after the send is the next message's. */
        class SentWith {
            private var words: String? = null
            private var listen = -1
            private var waiting = 0
            private var until = 0L
            private var kept = false
            var dropped = 0
                private set

            /** What a phrase landing leaves to type ([text], null for nothing) and how many of its
             * characters went with the sent message ([cut]). */
            class Landing(val text: String?, val cut: Int, val earlier: Boolean = false)

            /** [shown] the open phrase's words the sent box held (empty for none), [waiting] how
             * many phrases were still being heard. */
            fun sent(listening: Int, shown: String, waiting: Int, now: Long, kept: Boolean = false) {
                words = shown
                this.kept = kept
                listen = listening
                this.waiting = waiting
                until = now + SENT_FOR_MS
                dropped = 0
            }

            fun active(now: Long): Boolean = words != null && now <= until

            fun reset() {
                words = null
            }

            /** A phrase answered with nothing heard: one fewer still to land. */
            fun blank(listening: Int) {
                if (words == null || listening != listen) return
                dropped++
                if (dropped > waiting) words = null
            }

            private fun mine(listening: Int, now: Long, settle: Boolean): String? {
                val sentWords = words ?: return null
                // Another listening's phrase (the mic started again in the next field) is its own;
                // only an answer of that listening closes the window, a live guess just passes.
                if (listening != listen) return null
                if (now > until) {
                    words = null
                    return null
                }
                return sentWords.takeIf { settle || it.isNotEmpty() }
            }

            /** A live guess with the words a send took taken off its front. */
            fun forLive(listening: Int, heard: String, now: Long): String {
                val sentWords = mine(listening, now, false)
                if (sentWords.isNullOrEmpty()) return heard
                return afterSent(sentWords, heard) ?: if (samePhrase(sentWords, heard)) afterWords(heard, wordCount(sentWords)) else heard
            }

            fun forPhrase(listening: Int, landing: String, now: Long): Landing {
                val sentWords = mine(listening, now, true) ?: return Landing(landing, 0)
                if (sentWords.isEmpty()) {
                    words = null
                    return Landing(landing, 0)
                }
                dropped++
                // The phrase that went, carried on past the send: only what came after goes in.
                val rest = afterSent(sentWords, landing)
                    // Heard too differently to line up, but every phrase still out before it has
                    // landed, so this is it: as many words as went, off its front. Before then, an
                    // earlier phrase must not be taken for it.
                    ?: if (dropped > waiting) afterWords(landing, wordCount(sentWords)) else null
                if (rest != null) {
                    words = null
                    return Landing(rest.ifBlank { null }, landing.length - rest.length)
                }
                // An earlier phrase still out, said before the send: it was in the box already. Kept
                // words (a backspace, [keepLive]) leave it in the field, where the next phrase's live words
                // had taken its place, so it still lands.
                if (kept) return Landing(landing, 0, earlier = true)
                return Landing(null, landing.length, earlier = true)
            }
        }

        fun wordCount(text: String): Int = Regex("\\S+").findAll(text).count()

        /** [text] after its first [n] words. */
        fun afterWords(text: String, n: Int): String {
            val tokens = Regex("\\S+").findAll(text).toList()
            return if (n >= tokens.size) "" else text.substring(tokens[n].range.first)
        }

        private fun alike(a: String, b: String) = a.isNotEmpty() && b.isNotEmpty() && (b.startsWith(a) || a.take(2) == b.take(2))

        private fun plainWord(w: String) = w.lowercase().filter { it.isLetterOrDigit() || it == '\'' }

        /** What [landing] says after the words [sent] already held, or null when it doesn't begin
         * with them. A hearing revises a word here and there ("gonna" to "going to"), so most of
         * them, in order, is enough. */
        fun afterSent(sent: String, landing: String): String? {
            val was = sent.split(Regex("\\s+")).map(::plainWord).filter { it.isNotEmpty() }
            if (was.isEmpty()) return null
            val tokens = Regex("\\S+").findAll(landing).toList()
            val now = tokens.map { plainWord(it.value) }
            var i = 0
            var j = 0
            var matched = 0
            while (i < was.size && j < now.size) {
                when {
                    now[j].isEmpty() -> j++
                    was[i] == now[j] -> { i++; j++; matched++ }
                    j + 1 < now.size && was[i] == now[j + 1] -> { i++; j += 2; matched++ }
                    i + 1 < was.size && was[i + 1] == now[j] -> { i += 2; j++; matched++ }
                    // The last live word, cut short or heard again ("si" to "six"), is that word.
                    i == was.size - 1 && alike(was[i], now[j]) -> { i++; j++; matched++ }
                    // Dropped or merged by the final hearing ("uh"), it takes no new word with it.
                    i == was.size - 1 -> i++
                    else -> { i++; j++ }
                }
            }
            // A short send can't spare a word in ten: one word of three may differ, none of two.
            val need = when {
                was.size <= 2 -> was.size
                was.size == 3 -> 2
                else -> (was.size * 7 + 9) / 10
            }
            if (matched < need) return null
            return if (j >= tokens.size) "" else landing.substring(tokens[j].range.first)
        }

        private const val SENT_FOR_MS = 15_000L
        private const val SENT_SETTLE_MS = 2_000L

        /** The phrase landing is the one whose live words showed: their first words begin alike
         * (the final hearing may change the rest, "gonna" to "Going"). */
        fun samePhrase(live: String, landing: String): Boolean {
            fun first(t: String) = t.trim().takeWhile { it.isLetterOrDigit() || it == '\'' }.lowercase()
            // Live words that start with no word ("$5", a quote) can't be told apart: taken as these.
            return first(live).isEmpty() || first(live).take(2) == first(landing).take(2)
        }

        /** [text] ending in [mark] in place of the recognizer's own punctuation at its end: "is
         * this working." and "?" make "is this working?". */
        fun endWith(text: String, mark: String): String {
            // New lines held go after the rest, the phrase's own punctuation kept if no mark was.
            val breaks = mark.filter { it == '\n' }
            if (breaks.isNotEmpty()) {
                val marks = mark.filter { it != '\n' }
                val ended = if (marks.isBlank() && marks != DOUBLE_SPACE) text else endWith(text, marks)
                return ended.trimEnd() + breaks
            }
            val words = text.trimEnd()
            // A space alone: after the phrase, its own punctuation kept. Two: a period, unless the
            // phrase ends a sentence already ("Is it?" stays a question).
            if (mark == DOUBLE_SPACE) return if (words.endsWith('.') || words.endsWith('?') || words.endsWith('!')) "$words " else "${words.trimEnd(',', ';', ':')}. "
            if (mark.isBlank()) return "$words "
            val bare = words.trimEnd('.', ',', '?', '!', ';', ':')
            // A space held after the mark stands for the phrase's own trailing space.
            val tail = text.substring(words.length).ifEmpty { if (mark.endsWith(' ')) " " else "" }
            return (if (bare.isEmpty()) words else bare) + mark.trimEnd() + tail
        }
        // Enough for a message's worth of phrases and swiped words.
        private const val RECENT = 60

        /** The last [RECENT] pieces of text, oldest first. */
        class Recent {
            private val items = ArrayDeque<String>()
            fun keep(piece: String) {
                if (piece.isEmpty()) return
                items.addLast(piece)
                if (items.size > RECENT) items.removeFirst()
            }
            fun all(): List<String> = items.toList()
            fun clear() = items.clear()
        }

        /** How [text] was written: the phrases said and the words swiped that still stand in it,
         * once each; null when none do (all typed, or written before this keyboard came up). */
        fun how(text: String, said: List<String>, swiped: List<String>): Pair<List<String>, List<String>>? {
            val inSaid = said.filter { it.isNotBlank() && text.contains(it) }.distinct()
            val inSwiped = swiped.filter { w ->
                w.isNotBlank() && Regex("(?<![\\p{L}\\p{N}])" + Regex.escape(w) + "(?![\\p{L}\\p{N}])").containsMatchIn(text)
            }.distinct()
            if (inSaid.isEmpty() && inSwiped.isEmpty()) return null
            return inSaid to inSwiped
        }
        private const val RATE = 16_000
        private const val FRAME = RATE * 20 / 1000
        private const val METER_MS = 50L
        private const val METER_FLOOR_DB = -56.0
        private const val METER_SPAN_DB = 28.0
        private const val SILENCED_CHECK_MS = 500L
        // A mic giving any sound at all, even a still room (about -56 dBFS reads 0.0016), against
        // the exact zeros of one still starting or held by another app.
        private const val SOUND = 0.00003
        private const val SILENT_MS = 3_000L
        private const val BIND_WAIT_MS = 8_000L
        private const val IDLE_OFF_MS = 120_000L
        // Raw, under the app's lift: speech at arm's length is about -45 dBFS here.
        private const val QUIET = 0.003
        private const val NOTE_MS = 4_000L

        /** Long enough for the bar's scroll to bring [words]' end into view: it waits about 1.2 s,
         * then moves about four characters a second, past the ~30 that fit. */
        fun noteMs(words: String): Long = (2_000L + maxOf(0, words.length - 30) * 250L).coerceIn(NOTE_MS, 20_000L)
        private const val CONTEXT = 64
        private const val MAX_REWRITE = 4000
        private const val MAX_PLACED = 8
        // A field's late word comes within frames; a tap on the same spot comes much later.
        const val LATE_MS = 1_500L
        const val CLEAN_UP = "clean_up"

        /** The app the mic permission was asked for in, and when: granted, listening starts as the
         * keyboard comes back there. */
        @Volatile var askedIn: Pair<String, Long>? = null
        private const val ASK_MS = 60_000L
        private const val REWRITE_WAIT_MS = 100_000L

        /** A field's selection update that only reports live words the keyboard set: a cursor at
         * the end of a composing span starting at [liveStart]. A tap anywhere else is the owner's. */
        fun ownUpdate(liveStart: Int, selStart: Int, selEnd: Int, composingStart: Int, composingEnd: Int): Boolean =
            liveStart >= 0 && composingStart == liveStart && composingEnd > composingStart &&
                selStart == selEnd && selEnd == composingEnd

        /** A field's late word of a cursor the keyboard set: a bare cursor (no composing span) at
         * one of [placed], set within [LATE_MS], while the cursor is still at the last of them.
         * Updates come in order, so that one and those before it are taken off: a later tap there
         * is the owner's own. */
        fun lateOwn(placed: MutableList<Placed>, expected: Int, now: Long, selStart: Int, selEnd: Int, composingStart: Int, composingEnd: Int): Boolean {
            if (selStart != selEnd || (composingStart >= 0 && composingEnd > composingStart)) return false
            if (placed.lastOrNull()?.at != expected) return false
            val i = placed.indexOfFirst { it.at == selStart }
            if (i < 0 || i == placed.size - 1 || now - placed[i].ms > LATE_MS) return false
            repeat(i + 1) { placed.removeAt(0) }
            return true
        }

        fun place(before: String, after: String, selected: Boolean, phrase: String, knows: (String) -> Boolean = { false }): Place {
            var cutBefore = 0
            var cutAfter = 0
            if (!selected && isWord(before.lastOrNull()) && isWord(after.firstOrNull())) {
                cutBefore = before.takeLastWhile(::isWord).length
                cutAfter = after.takeWhile(::isWord).length
            }
            val head = before.dropLast(cutBefore)
            val tail = after.drop(cutAfter)
            // A mark said on its own ("comma") or a new line sits against what came before.
            val lead = if (head.isEmpty() || head.last().isWhitespace() || phrase.firstOrNull()?.let { it in ".,?!;:\n" } == true) "" else " "
            // Nor a space before a mark that follows ("word, then").
            val trail = if (tail.isEmpty() || tail.first().isWhitespace() || tail.first() in ".,?!;:") "" else " "
            // An engine ends every phrase with a full stop; mid-sentence it would split the sentence.
            val next = tail.trimStart(' ', '\t').firstOrNull()
            val ended = if (next != null && (next.isLetterOrDigit() || next in ".,?!;:")) phrase.removeSuffix(".") else phrase
            val words = if (midSentence(head)) lowerFirst(ended, knows) else ended
            return Place(cutBefore, cutAfter, lead + words + trail)
        }

        /** Words land inside a sentence: after text that doesn't end one. */
        private fun midSentence(head: String): Boolean {
            // Past a closing quote or bracket: `He said "Go."` has ended its sentence.
            val last = head.trimEnd(' ', '\t').trimEnd('"', '\'', '”', '’', ')', ']').lastOrNull() ?: return false
            return last != '\n' && last !in ".?!…"
        }

        /** An engine capitalises every phrase as if it began a sentence. Mid-sentence the first word
         * goes lowercase when that is a plain word ([knows], the keyboard's dictionaries); a name
         * ("Paula"), "I" and its forms, and a word cased inside ("NASA", "iPhone") keep theirs. */
        private fun lowerFirst(phrase: String, knows: (String) -> Boolean): String {
            val word = phrase.takeWhile(::isWord)
            if (word.isEmpty() || !word.first().isUpperCase()) return phrase
            if (word == "I" || word.startsWith("I'") || word.startsWith("I’")) return phrase
            if (word.drop(1).any { it.isUpperCase() }) return phrase
            val lower = word.lowercase()
            return if (knows(lower)) lower + phrase.drop(word.length) else phrase
        }

        private fun isWord(c: Char?) = c != null && (c.isLetterOrDigit() || c == '\'' || c == '’')

        /** A field that asks for an incognito keyboard: nothing in it is sent for a rewrite. */
        fun isPrivate(imeOptions: Int): Boolean = imeOptions and EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING != 0

        /** Passwords, and numbers, dates and phone numbers, which a spoken phrase would only garble. */
        fun keepsOut(inputType: Int): Boolean {
            val cls = inputType and InputType.TYPE_MASK_CLASS
            val variation = inputType and InputType.TYPE_MASK_VARIATION
            return when (cls) {
                InputType.TYPE_CLASS_TEXT -> variation == InputType.TYPE_TEXT_VARIATION_PASSWORD ||
                    variation == InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD ||
                    variation == InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD
                InputType.TYPE_CLASS_NUMBER, InputType.TYPE_CLASS_PHONE, InputType.TYPE_CLASS_DATETIME -> true
                else -> false
            }
        }
    }
}
