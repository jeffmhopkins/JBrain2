package com.jbrain.app.dictate

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.graphics.drawable.GradientDrawable
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.ExtractedTextRequest
import android.view.inputmethod.InputMethodManager
import android.widget.HorizontalScrollView
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.inputmethodservice.InputMethodService
import com.jbrain.app.App
import com.jbrain.app.R
import com.jbrain.app.Trail
import com.jbrain.app.notify.BoxSession
import java.util.concurrent.Executors
import org.json.JSONObject

/** JBrain as the phone's voice typing: the input method a typing keyboard's mic key opens (see
 * `res/xml/dictate_method.xml`). It listens as soon as it shows, cuts phrases at each pause
 * ([Ear.Cutter]), has the box hear each one, and types the words at the cursor of whatever app is
 * open. The keyboard button, or a password or number field, goes straight back to the typing one.
 *
 * Its presets (Clean up, Shorten, More formal) send the selection, or the whole field, to the
 * box's model (`POST /api/keyboard/rewrite`) and put the answer in its place; Undo puts the
 * original back while the rewrite is still just behind the cursor.
 *
 * The box out of reach stops the mic rather than keep hearing what can't be typed: the phrases
 * not yet heard wait, in order, for Try again, and nothing else is kept. */
class DictateIme : InputMethodService() {
    private enum class State { LISTENING, PAUSED, FAILED, NO_MIC, UNPAIRED }

    private val main = Handler(Looper.getMainLooper())
    private val sender = Executors.newSingleThreadExecutor()
    private val asker = Executors.newSingleThreadExecutor()

    /** The last rewrite, for Undo: what was there, and what replaced it. */
    private class Rewrite(val original: String, val replacement: String)
    private var lastRewrite: Rewrite? = null
    @Volatile private var rewriting = false
    private val trail by lazy { Trail.of(this) }

    private lateinit var status: TextView
    private lateinit var meter: ProgressBar
    private lateinit var mic: ImageButton

    private var state = State.PAUSED
    private var why = ""

    @Volatile private var recording: Thread? = null

    // Touched on the sender thread only: phrases waiting for the box once it failed.
    private val waiting = ArrayDeque<Heard>()
    private var stalled = false

    // The main thread's own view of the same, so showing again doesn't listen past a failure.
    private var stalledShown = false

    // Main thread only: phrases handed to the sender and not yet through it.
    private var inFlight = 0

    /** The keyboard key was tapped while phrases were still out: go once they land. */
    private var leaving = false

    /** The field a phrase was heard for: its words go nowhere else. A new one each time a field
     * starts, compared by identity, since every input on a web page shares one view id. */
    private class Field(val pkg: String?, val id: Int)
    private class Heard(val phrase: Ear.Phrase, val field: Field)

    // No field to type into (a kept-out one): never matches, unlike -1, a view with no id.
    private val none = Field(null, -1)
    private var field = none

    private val goBack = Runnable { if (leaving) switchBack() }

    /** The last phrase this typed, so ⌫ takes it back whole while it is still just behind the cursor. */
    private var lastTyped: String? = null

    override fun onCreateInputView(): View {
        val pad = (12 * resources.displayMetrics.density).toInt()
        fun button(icon: Int, label: String, tap: () -> Unit) = ImageButton(this).apply {
            setImageResource(icon)
            contentDescription = label
            setBackgroundResource(android.R.drawable.list_selector_background)
            setPadding(pad, pad, pad, pad)
            setOnClickListener { tap() }
        }
        status = TextView(this).apply {
            gravity = Gravity.CENTER
            setTextColor(getColor(R.color.text))
            textSize = 16f
        }
        meter = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply { max = 100 }
        mic = button(R.drawable.ic_dictate_mic, getString(R.string.dictate_toggle)) { toggle() }
        val chip = { label: String, tap: () -> Unit ->
            android.widget.Button(this, null, android.R.attr.borderlessButtonStyle).apply {
                text = label
                isAllCaps = false
                textSize = 14f
                setTextColor(getColor(R.color.text))
                minHeight = (40 * resources.displayMetrics.density).toInt()
                minimumHeight = minHeight
                background = GradientDrawable().apply {
                    cornerRadius = 20 * resources.displayMetrics.density
                    setColor(getColor(R.color.surface))
                    setStroke((1 * resources.displayMetrics.density).toInt(), getColor(R.color.border))
                }
                setPadding(pad + pad / 2, 0, pad + pad / 2, 0)
                setOnClickListener { tap() }
            }
        }
        val presets = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            val gap = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                .apply { marginEnd = pad / 2 }
            addView(chip(getString(R.string.dictate_clean_up)) { rewrite("clean_up") }, gap)
            addView(chip(getString(R.string.dictate_shorten)) { rewrite("shorten") }, gap)
            addView(chip(getString(R.string.dictate_formal)) { rewrite("formal") }, gap)
            addView(chip(getString(R.string.dictate_undo)) { undoRewrite() }, gap)
        }
        val presetRow = HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            addView(presets)
            setPadding(0, pad / 2, 0, pad / 2)
        }
        val row = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            val weight = { LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
            addView(button(R.drawable.ic_dictate_keyboard, getString(R.string.dictate_keyboard)) { backToKeyboard() }, weight())
            addView(mic, weight())
            addView(button(R.drawable.ic_dictate_backspace, getString(R.string.dictate_delete)) { delete() }, weight())
            addView(button(R.drawable.ic_dictate_enter, getString(R.string.dictate_enter)) { enter() }, weight())
        }
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(getColor(R.color.surface_2))
            setPadding(pad, pad, pad, pad)
            addView(status)
            addView(meter)
            addView(presetRow)
            addView(row)
            setOnClickListener { if (state == State.NO_MIC) askForMic() }
            status.setOnClickListener { if (state == State.NO_MIC) askForMic() else if (state == State.FAILED) retry() }
        }
    }

    // The voice panel is a strip, never a fullscreen editor, landscape included.
    override fun onEvaluateFullscreenMode() = false

    override fun onStartInputView(info: EditorInfo, restarting: Boolean) {
        super.onStartInputView(info, restarting)
        stay()
        // HeliBoard may leave a half-typed word composing; the first phrase would replace it.
        currentInputConnection?.finishComposingText()
        if (Ear.keepsOut(info.inputType)) {
            field = none
            forget()
            trail.note("dictate.kept_out", "class" to (info.inputType and android.text.InputType.TYPE_MASK_CLASS))
            backToKeyboard()
            return
        }
        // The same field again (back from the typing keyboard, say) keeps what waits for it.
        val same = field !== none && field.pkg == info.packageName && field.id == info.fieldId
        if (!same) {
            field = Field(info.packageName, info.fieldId)
            lastTyped = null
            lastRewrite = null
            forget()
        }
        // A field that asks for an incognito keyboard: nothing is heard until the owner taps the mic.
        if (Ear.isPrivate(info.imeOptions)) {
            stopMic()
            note(R.string.dictate_private)
            show(State.PAUSED, keepNote = true)
            return
        }
        listen()
    }

    /** A new field: phrases waiting for an old one would land nowhere, so they go. */
    private fun forget() {
        stalledShown = false
        if (state == State.FAILED) state = State.PAUSED
        runCatching { sender.execute { waiting.clear(); stalled = false } }
    }

    /** Talking again (or a new field) calls off a pending switch back to the typing keyboard. */
    private fun stay() {
        leaving = false
        main.removeCallbacks(goBack)
    }

    override fun onFinishInputView(finishingInput: Boolean) {
        stopMic()
        super.onFinishInputView(finishingInput)
    }

    override fun onDestroy() {
        stopMic()
        main.removeCallbacks(goBack)
        sender.shutdown()
        asker.shutdown()
        super.onDestroy()
    }

    private fun listen() {
        stay()
        when {
            (application as App).identity() == null -> show(State.UNPAIRED)
            checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED -> show(State.NO_MIC)
            stalledShown -> show(State.FAILED)
            else -> startMic()
        }
    }

    private fun toggle() = when (state) {
        State.LISTENING -> {
            stopMic()
            show(State.PAUSED)
        }
        State.FAILED -> retry()
        State.NO_MIC -> askForMic()
        else -> listen()
    }

    @SuppressLint("MissingPermission") // checked by listen()
    private fun startMic() {
        if (recording != null) return show(State.LISTENING)
        val min = AudioRecord.getMinBufferSize(Ear.RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val record = runCatching {
            AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, Ear.RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, maxOf(min, Ear.RATE)).takeIf { it.state == AudioRecord.STATE_INITIALIZED }
        }.getOrNull()
        if (record == null) {
            why = getString(R.string.dictate_mic_busy)
            show(State.FAILED)
            return
        }
        trail.note("dictate.listen")
        show(State.LISTENING)
        val heardFor = field
        recording = Thread({ hear(record, heardFor) }, "dictate-mic").apply { start() }
    }

    private fun stopMic() {
        recording?.let {
            recording = null
            it.join(500)
        }
    }

    private fun hear(record: AudioRecord, heardFor: Field) {
        val cutter = Ear.Cutter(gate = GateSetting.load(this), room = rooms.recall())
        val chunk = ShortArray(Ear.FRAME * 5)
        val me = Thread.currentThread()
        try {
            record.startRecording()
            while (recording === me) {
                val n = record.read(chunk, 0, chunk.size)
                if (n <= 0) {
                    trail.note("dictate.mic_lost", "code" to n)
                    break
                }
                cutter.push(FloatArray(n) { chunk[it] / 32768f }).forEach { send(Heard(it, heardFor)) }
                rooms.remember(cutter.room)
                val level = (cutter.level * 100).toInt()
                main.post { if (state == State.LISTENING) meter.progress = level }
                if (cutter.nowMs - cutter.lastVoiceMs > Ear.IDLE_OFF_MS) {
                    trail.note("dictate.idle_off")
                    main.post { if (recording === me) { recording = null; show(State.PAUSED) } }
                    break
                }
            }
            cutter.flush()?.let { send(Heard(it, heardFor)) }
        } catch (e: Throwable) {
            // Uncaught on this thread it would end the whole app, its services with it.
            runCatching { trail.failed("dictate.mic_failed", e) }
        } finally {
            runCatching { record.stop() }
            record.release()
            // Ended by itself (the mic lost, an error): the screen must not go on saying Listening.
            main.post {
                if (recording === me) {
                    recording = null
                    if (state == State.LISTENING) show(State.PAUSED)
                }
            }
        }
    }

    private fun send(heard: Heard) {
        main.post { inFlight++; refresh() }
        val queued = runCatching {
            sender.execute {
                if (stalled) waiting.addLast(heard) else hand(heard)
                main.post { landed() }
            }
        }
        if (queued.isFailure) main.post { landed() }
    }

    private fun landed() {
        inFlight--
        refresh()
        if (leaving && inFlight <= 0) switchBack()
    }

    /** On the sender thread: one phrase to the box and its words to the field. */
    private fun hand(heard: Heard) {
        val failure = try {
            val (code, body) = (application as App).box.post(PATH, "application/octet-stream", heard.phrase.pcm, TIMEOUT_MS)
            when {
                code == 200 -> {
                    val text = try {
                        JSONObject(body).optString("text").trim()
                    } catch (_: org.json.JSONException) {
                        // Not the exception itself: its message would carry the body into the trail.
                        trail.note("dictate.bad_answer")
                        ""
                    }
                    if (text.isNotEmpty()) main.post { type(text, heard.field) }
                    null
                }
                // That one clip was refused (empty, too long): dropped, so it can't hold up the rest.
                code in 400..499 -> {
                    trail.note("dictate.phrase_refused", "status" to code)
                    null
                }
                code == 503 -> R.string.dictate_no_stt
                else -> R.string.dictate_failed
            }
        } catch (e: BoxSession.Refused) {
            trail.failed("dictate.refused", e)
            R.string.dictate_refused
        } catch (e: Exception) {
            trail.failed("dictate.failed", e)
            R.string.dictate_unreachable
        }
        if (failure == null) return
        trail.note("dictate.stalled", "phrase_ms" to heard.phrase.endMs - heard.phrase.startMs)
        stalled = true
        waiting.addFirst(heard)
        main.post {
            stalledShown = true
            stopMic()
            why = getString(failure)
            show(State.FAILED)
        }
    }

    private fun retry() {
        sender.execute {
            stalled = false
            val again = waiting.toList()
            waiting.clear()
            again.forEach { if (stalled) waiting.addLast(it) else hand(it) }
            val clear = !stalled
            main.post {
                if (!clear) return@post
                stalledShown = false
                if (state == State.FAILED) listen()
            }
        }
        why = getString(R.string.dictate_retrying)
        noted = null
        status.text = why
    }

    private fun type(text: String, heardFor: Field) {
        val ic = currentInputConnection ?: return
        if (heardFor !== field || Ear.keepsOut(currentInputEditorInfo?.inputType ?: 0)) {
            trail.note("dictate.field_gone")
            return
        }
        val before = ic.getTextBeforeCursor(CONTEXT, 0)?.toString().orEmpty()
        val after = ic.getTextAfterCursor(CONTEXT, 0)?.toString().orEmpty()
        val selected = !ic.getSelectedText(0).isNullOrEmpty()
        val place = Ear.place(before, after, selected, Spoken.apply(text))
        ic.beginBatchEdit()
        if (place.deleteBefore > 0 || place.deleteAfter > 0) ic.deleteSurroundingText(place.deleteBefore, place.deleteAfter)
        ic.commitText(place.text, 1)
        ic.endBatchEdit()
        lastTyped = place.text
    }

    /** The selection if there is one, else the whole field, rewritten by the box's model. */
    private fun rewrite(preset: String) {
        val ic = currentInputConnection ?: return
        if (rewriting) return
        val editor = currentInputEditorInfo
        if (Ear.keepsOut(editor?.inputType ?: 0)) return
        if (Ear.isPrivate(editor?.imeOptions ?: 0)) return note(R.string.dictate_private_rewrite)
        val selected = ic.getSelectedText(0)?.toString().orEmpty()
        val whole = ic.getExtractedText(ExtractedTextRequest(), 0)?.text?.toString()
        val text = selected.ifEmpty { whole.orEmpty() }
        if (text.isBlank()) return note(R.string.dictate_rewrite_empty)
        if (text.length > MAX_REWRITE) return note(R.string.dictate_rewrite_long)
        // A phrase landing mid-rewrite would be lost under the replacement.
        stopMic()
        if (state == State.LISTENING) show(State.PAUSED)
        rewriting = true
        note(R.string.dictate_rewriting)
        val heardFor = field
        val body = JSONObject().put("text", text).put("preset", preset).toString()
        asker.execute {
            val result = runCatching { (application as App).box.call("POST", REWRITE, body, REWRITE_TIMEOUT_MS) }
            main.post {
                rewriting = false
                val (code, answer) = result.getOrElse {
                    trail.failed("dictate.rewrite_failed", it)
                    return@post note(R.string.dictate_unreachable_rewrite)
                }
                val out = if (code == 200) runCatching { JSONObject(answer).getString("text") }.getOrNull() else null
                if (out.isNullOrEmpty()) {
                    trail.note("dictate.rewrite_refused", "status" to code)
                    return@post note(R.string.dictate_rewrite_failed)
                }
                replace(text, out, wasSelection = selected.isNotEmpty(), heardFor)
            }
        }
    }

    private fun replace(original: String, out: String, wasSelection: Boolean, heardFor: Field) {
        val ic = currentInputConnection ?: return
        if (heardFor !== field || Ear.keepsOut(currentInputEditorInfo?.inputType ?: 0)) return
        ic.finishComposingText()
        ic.beginBatchEdit()
        if (!wasSelection) {
            val now = ic.getExtractedText(ExtractedTextRequest(), 0)?.text?.toString()
            // Changed while the box was thinking: replacing it all would throw that away.
            if (now != original) {
                ic.endBatchEdit()
                return note(R.string.dictate_rewrite_moved)
            }
            ic.setSelection(0, original.length)
        } else if (ic.getSelectedText(0)?.toString() != original) {
            ic.endBatchEdit()
            return note(R.string.dictate_rewrite_moved)
        }
        ic.commitText(out, 1)
        ic.endBatchEdit()
        lastRewrite = Rewrite(original, out)
        lastTyped = null
        trail.note("dictate.rewrote", "chars" to original.length)
        note(R.string.dictate_rewritten)
    }

    private fun undoRewrite() {
        val ic = currentInputConnection ?: return
        val last = lastRewrite ?: return note(R.string.dictate_nothing_to_undo)
        if (ic.getTextBeforeCursor(last.replacement.length, 0)?.toString() != last.replacement) {
            lastRewrite = null
            return note(R.string.dictate_undo_moved)
        }
        ic.beginBatchEdit()
        ic.deleteSurroundingText(last.replacement.length, 0)
        ic.commitText(last.original, 1)
        ic.endBatchEdit()
        lastRewrite = null
        note(R.string.dictate_undone)
    }

    /** A line in the status for what just happened, until the next change of state; the mic
     * goes on as it was. */
    private fun note(text: Int) {
        noted = getString(text)
        if (::status.isInitialized) status.text = noted
    }

    private var noted: String? = null

    private fun delete() {
        val ic = currentInputConnection ?: return
        val last = lastTyped
        lastTyped = null
        if (last != null && ic.getTextBeforeCursor(last.length, 0)?.toString() == last && ic.getSelectedText(0).isNullOrEmpty()) {
            ic.deleteSurroundingText(last.length, 0)
        } else {
            sendDownUpKeyEvents(KeyEvent.KEYCODE_DEL)
        }
    }

    private fun enter() {
        val info = currentInputEditorInfo
        val action = (info?.imeOptions ?: 0) and EditorInfo.IME_MASK_ACTION
        val noAction = (info?.imeOptions ?: 0) and EditorInfo.IME_FLAG_NO_ENTER_ACTION != 0
        if (!noAction && action != EditorInfo.IME_ACTION_NONE && action != EditorInfo.IME_ACTION_UNSPECIFIED) {
            sendDefaultEditorAction(true)
        } else {
            sendDownUpKeyEvents(KeyEvent.KEYCODE_ENTER)
        }
    }

    /** The phrase being said, and any still with the box, land first: tapping the key just as one
     * finishes is the usual way out. */
    private fun backToKeyboard() {
        stopMic()
        if (inFlight > 0 && field !== none) {
            leaving = true
            note(R.string.dictate_finishing)
            main.removeCallbacks(goBack)
            main.postDelayed(goBack, TIMEOUT_MS.toLong())
            return
        }
        switchBack()
    }

    private fun switchBack() {
        stay()
        if (!switchToPreviousInputMethod()) getSystemService(InputMethodManager::class.java).showInputMethodPicker()
    }

    private fun askForMic() {
        startActivity(
            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, android.net.Uri.fromParts("package", packageName, null))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    private fun show(next: State, keepNote: Boolean = false) {
        state = next
        if (!keepNote) noted = null
        refresh()
    }

    private fun refresh() {
        if (!::status.isInitialized) return
        status.text = when (state) {
            State.LISTENING -> getString(if (inFlight > 0) R.string.dictate_hearing else R.string.dictate_listening)
            State.PAUSED -> getString(if (inFlight > 0) R.string.dictate_hearing else R.string.dictate_paused)
            State.FAILED -> why
            State.NO_MIC -> getString(R.string.dictate_no_mic)
            State.UNPAIRED -> getString(R.string.dictate_unpaired)
        }
        noted?.let { status.text = it }
        meter.visibility = if (state == State.LISTENING) View.VISIBLE else View.INVISIBLE
        if (state != State.LISTENING) meter.progress = 0
        mic.alpha = if (state == State.LISTENING) 1f else 0.5f
    }

    internal companion object {
        /** The room this mic last heard, kept for the next listening ([Ear.RoomMemory]). */
        val rooms = Ear.RoomMemory()

        const val PATH = "/api/dictate"
        const val REWRITE = "/api/keyboard/rewrite"
        // The box's own cap (keyboard/rewrite.py MAX_CHARS).
        const val MAX_REWRITE = 4000
        // A local model on a few thousand characters; the box gives up first (api/keyboard.py).
        const val REWRITE_TIMEOUT_MS = 90_000
        // The box gives a phrase 20 s; a little more for the road there and back.
        const val TIMEOUT_MS = 25_000
        // Enough around the cursor to find the word it sits in and the spaces either side.
        const val CONTEXT = 64
    }
}
