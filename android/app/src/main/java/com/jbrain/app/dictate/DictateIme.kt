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
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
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
 * The box out of reach stops the mic rather than keep hearing what can't be typed: the phrases
 * not yet heard wait, in order, for Try again, and nothing else is kept. */
class DictateIme : InputMethodService() {
    private enum class State { LISTENING, PAUSED, FAILED, NO_MIC, UNPAIRED }

    private val main = Handler(Looper.getMainLooper())
    private val sender = Executors.newSingleThreadExecutor()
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
    private var inFlight = 0

    /** The field a phrase was heard for: its words go nowhere else. */
    private class Field(val pkg: String?, val id: Int)
    private class Heard(val phrase: Ear.Phrase, val field: Field)

    private var field = Field(null, 0)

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
            addView(row)
            setOnClickListener { if (state == State.NO_MIC) askForMic() }
            status.setOnClickListener { if (state == State.NO_MIC) askForMic() else if (state == State.FAILED) retry() }
        }
    }

    override fun onStartInputView(info: EditorInfo, restarting: Boolean) {
        super.onStartInputView(info, restarting)
        field = Field(info.packageName, info.fieldId)
        lastTyped = null
        if (Ear.keepsOut(info.inputType)) {
            trail.note("dictate.kept_out", "class" to (info.inputType and android.text.InputType.TYPE_MASK_CLASS))
            backToKeyboard()
            return
        }
        listen()
    }

    override fun onFinishInputView(finishingInput: Boolean) {
        stopMic()
        super.onFinishInputView(finishingInput)
    }

    override fun onDestroy() {
        stopMic()
        sender.shutdown()
        super.onDestroy()
    }

    private fun listen() {
        when {
            (application as App).identity() == null -> show(State.UNPAIRED)
            checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED -> show(State.NO_MIC)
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
        if (recording != null) return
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
        val cutter = Ear.Cutter()
        val chunk = ShortArray(Ear.FRAME * 5)
        val me = Thread.currentThread()
        try {
            record.startRecording()
            while (recording === me) {
                val n = record.read(chunk, 0, chunk.size)
                if (n <= 0) break
                cutter.push(FloatArray(n) { chunk[it] / 32768f }).forEach { send(Heard(it, heardFor)) }
                val level = (cutter.level * 100).toInt()
                main.post { if (state == State.LISTENING) meter.progress = level }
                if (cutter.nowMs - cutter.lastVoiceMs > Ear.IDLE_OFF_MS) {
                    trail.note("dictate.idle_off")
                    main.post { if (recording === me) { recording = null; show(State.PAUSED) } }
                    break
                }
            }
            cutter.flush()?.let { send(Heard(it, heardFor)) }
        } finally {
            runCatching { record.stop() }
            record.release()
        }
    }

    private fun send(heard: Heard) {
        main.post { inFlight++; refresh() }
        sender.execute {
            if (stalled) waiting.addLast(heard) else hand(heard)
            main.post { inFlight--; refresh() }
        }
    }

    /** On the sender thread: one phrase to the box and its words to the field. */
    private fun hand(heard: Heard) {
        val failure = try {
            val (code, body) = (application as App).box.post(PATH, "application/octet-stream", heard.phrase.pcm, TIMEOUT_MS)
            when (code) {
                200 -> {
                    val text = JSONObject(body).optString("text").trim()
                    if (text.isNotEmpty()) main.post { type(text, heard.field) }
                    null
                }
                503 -> R.string.dictate_no_stt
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
            main.post { if (!stalled && state == State.FAILED) listen() }
        }
        why = getString(R.string.dictate_retrying)
        status.text = why
    }

    private fun type(text: String, heardFor: Field) {
        val ic = currentInputConnection ?: return
        if (heardFor.pkg != field.pkg || heardFor.id != field.id) {
            trail.note("dictate.field_gone")
            return
        }
        val before = ic.getTextBeforeCursor(CONTEXT, 0)?.toString().orEmpty()
        val after = ic.getTextAfterCursor(CONTEXT, 0)?.toString().orEmpty()
        val selected = !ic.getSelectedText(0).isNullOrEmpty()
        val place = Ear.place(before, after, selected, text)
        ic.beginBatchEdit()
        if (place.deleteBefore > 0 || place.deleteAfter > 0) ic.deleteSurroundingText(place.deleteBefore, place.deleteAfter)
        ic.commitText(place.text, 1)
        ic.endBatchEdit()
        lastTyped = place.text
    }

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

    private fun backToKeyboard() {
        stopMic()
        if (!switchToPreviousInputMethod()) getSystemService(InputMethodManager::class.java).showInputMethodPicker()
    }

    private fun askForMic() {
        startActivity(
            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, android.net.Uri.fromParts("package", packageName, null))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    private fun show(next: State) {
        state = next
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
        meter.visibility = if (state == State.LISTENING) View.VISIBLE else View.INVISIBLE
        if (state != State.LISTENING) meter.progress = 0
        mic.alpha = if (state == State.LISTENING) 1f else 0.5f
    }

    private companion object {
        const val PATH = "/api/dictate"
        // The box gives a phrase 20 s; a little more for the road there and back.
        const val TIMEOUT_MS = 25_000
        // Enough around the cursor to find the word it sits in and the spaces either side.
        const val CONTEXT = 64
    }
}
