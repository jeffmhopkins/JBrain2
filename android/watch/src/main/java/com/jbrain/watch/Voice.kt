package com.jbrain.watch

import android.annotation.SuppressLint
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.os.SystemClock

/** The watch's mic and speaker, at the box's own 16 kHz mono 16-bit. */
class Voice(private val audio: AudioManager) {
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
                // Media, not ASSISTANT: the assistant's stream has no volume the owner can turn up
                // on the watch, and the first talks played their answers without a sound heard.
                .setUsage(AudioAttributes.USAGE_MEDIA)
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
        .apply {
            // The watch's own speaker, never a headset that is paired but not worn.
            audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
                .firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }
                ?.let(::setPreferredDevice)
        }

    @Volatile private var written = 0L

    /** For the talk's report: the answers' voice that came, what the speaker played of it, and
     * writes it refused. */
    @Volatile var receivedBytes = 0L
        private set
    @Volatile var playedFrames = 0L
        private set
    @Volatile var errors = 0
        private set

    val volume: Int get() = audio.getStreamVolume(AudioManager.STREAM_MUSIC)

    fun makeAudible() {
        Talking.audibleVolume(volume, volumeMax)?.let { audio.setStreamVolume(AudioManager.STREAM_MUSIC, it, 0) }
    }
    val volumeMax: Int get() = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)

    /** The speaker the voice went to, as an AudioDeviceInfo type; 0 when it was routed nowhere. */
    @Volatile var routedTo = 0
        private set

    val ready: Boolean get() = mic.state == AudioRecord.STATE_INITIALIZED && speaker.state == AudioTrack.STATE_INITIALIZED

    fun listen() = mic.startRecording()

    /** One frame from the mic, or false when it has stopped. */
    fun hear(frame: ShortArray): Boolean = mic.read(frame, 0, frame.size) == frame.size

    /** Plays [pcm], returning once the speaker has taken it: so the caller runs at the voice's pace. */
    fun say(pcm: ByteArray) {
        if (speaker.playState != AudioTrack.PLAYSTATE_PLAYING) speaker.play()
        receivedBytes += pcm.size
        speaker.routedDevice?.let { routedTo = it.type }
        var at = 0
        while (at < pcm.size) {
            val n = speaker.write(pcm, at, pcm.size - at)
            if (n <= 0) {
                errors++
                return
            }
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

    /** Stops the voice where it is. A voice still sounding is faded out first: stopped mid-wave,
     * the speaker clicks (owner, 2026-12-24). Synchronized: a tap's cut and the turn's own can meet. */
    @Synchronized
    fun cut() {
        runCatching { playedFrames += speaker.playbackHeadPosition.toLong().coerceAtMost(written / 2) }
        // Apart from the stop, so a fade that fails still leaves the voice stopped.
        runCatching {
            if (speaker.playState == AudioTrack.PLAYSTATE_PLAYING && speaker.playbackHeadPosition.toLong() < written / 2) {
                for (gain in fade()) {
                    speaker.setVolume(gain)
                    Thread.sleep(FADE_MS / FADE_STEPS)
                }
                // The mixer takes a gain at its next cycle: silence reaches it before the stop does.
                Thread.sleep(MIXER_MS)
            }
        }
        runCatching {
            speaker.pause()
            speaker.flush()
        }
        runCatching { speaker.setVolume(1f) }
        written = 0
    }

    fun close() {
        runCatching { mic.stop() }
        mic.release()
        cut()
        speaker.release()
    }

    companion object {
        /** Long enough to round off the wave, short enough that a cut still feels at once. */
        const val FADE_MS = 30L
        const val FADE_STEPS = 6
        const val MIXER_MS = 20L

        /** The speaker's gains on the way down, ending silent. */
        fun fade(steps: Int = FADE_STEPS): List<Float> = (steps - 1 downTo 0).map { it.toFloat() / steps }
    }
}
