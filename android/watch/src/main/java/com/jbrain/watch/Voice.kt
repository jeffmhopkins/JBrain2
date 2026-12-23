package com.jbrain.watch

import android.annotation.SuppressLint
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.os.SystemClock

/** The watch's mic and speaker, at the box's own 16 kHz mono 16-bit. */
class Voice {
    private val rate = Endpointer.RATE

    @SuppressLint("MissingPermission") // the talk starts only once the mic is allowed
    private val mic = AudioRecord(
        MediaRecorder.AudioSource.VOICE_RECOGNITION,
        rate,
        AudioFormat.CHANNEL_IN_MONO,
        AudioFormat.ENCODING_PCM_16BIT,
        maxOf(AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT), rate),
    )

    private val speaker = AudioTrack.Builder()
        .setAudioAttributes(
            AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ASSISTANT)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .build(),
        )
        .setAudioFormat(
            AudioFormat.Builder()
                .setSampleRate(rate)
                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .build(),
        )
        .setTransferMode(AudioTrack.MODE_STREAM)
        .setBufferSizeInBytes(maxOf(AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT), rate / 2))
        .build()

    @Volatile private var written = 0L

    val ready: Boolean get() = mic.state == AudioRecord.STATE_INITIALIZED && speaker.state == AudioTrack.STATE_INITIALIZED

    fun listen() = mic.startRecording()

    /** One frame from the mic, or false when it has stopped. */
    fun hear(frame: ShortArray): Boolean = mic.read(frame, 0, frame.size) == frame.size

    /** Plays [pcm], returning once the speaker has taken it: so the caller runs at the voice's pace. */
    fun say(pcm: ByteArray) {
        if (speaker.playState != AudioTrack.PLAYSTATE_PLAYING) speaker.play()
        var at = 0
        while (at < pcm.size) {
            val n = speaker.write(pcm, at, pcm.size - at)
            if (n <= 0) return
            at += n
        }
        written += pcm.size
    }

    /** Waits for what was said to finish playing, then is ready for the next answer. */
    fun finish() {
        val frames = written / 2
        val deadline = SystemClock.elapsedRealtime() + frames * 1000 / rate + 1_000
        while (speaker.playState == AudioTrack.PLAYSTATE_PLAYING &&
            speaker.playbackHeadPosition.toLong() < frames &&
            SystemClock.elapsedRealtime() < deadline
        ) {
            Thread.sleep(20)
        }
        cut()
    }

    /** Stops the voice where it is. */
    fun cut() {
        runCatching {
            speaker.pause()
            speaker.flush()
        }
        written = 0
    }

    fun close() {
        runCatching { mic.stop() }
        mic.release()
        cut()
        speaker.release()
    }
}
