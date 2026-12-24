package com.jbrain.app.assist

import android.content.Intent
import android.speech.RecognitionService
import android.speech.SpeechRecognizer

/** Android won't list an assistant without a recognition service, though it ignores it from 12 on.
 * Speech is turned into words by the box (the page's dictation), so this one only says no. */
class AssistRecognizer : RecognitionService() {
    override fun onStartListening(intent: Intent?, listener: Callback) = listener.error(SpeechRecognizer.ERROR_CLIENT)
    override fun onCancel(listener: Callback) = Unit
    override fun onStopListening(listener: Callback) = Unit
}
