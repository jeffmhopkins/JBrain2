package com.jbrain.watchspike

import android.Manifest
import android.app.Activity
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Bundle
import android.os.SystemClock
import android.view.Gravity
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlin.concurrent.thread
import kotlin.math.abs

/** The three questions wave 0 asks of the real watch (docs/plans/WATCH_APP_PLAN.md). Each answer
 * goes to [Results], which the phone app reads back over the same wireless-debugging link it
 * installed this with, so the owner reports nothing by hand. */
class MainActivity : Activity() {
    private lateinit var results: Results
    private lateinit var status: TextView
    private val build get() = packageManager.getPackageInfo(packageName, 0).longVersionCode

    private val installAnswers = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (val code = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
                PackageInstaller.STATUS_PENDING_USER_ACTION ->
                    intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)?.let(::startActivity)
                PackageInstaller.STATUS_SUCCESS -> Unit
                else -> {
                    val why = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE).orEmpty()
                    results.put("self_update", "refused $code $why")
                    say("The watch refused its own update ($code). $why")
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        results = Results(filesDir.resolve(Results.FILE))
        registerReceiver(installAnswers, IntentFilter(ACTION_INSTALLED), Context.RECEIVER_NOT_EXPORTED)
        results.put("build", build.toString())
        // Build 2 running where build 1 asked for it is the whole answer.
        if (build == 2L && results.get("self_update") == "started") results.put("self_update", "ok")

        status = text("", 13f)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            // A round screen: the corners are off the glass.
            val side = (resources.displayMetrics.widthPixels * 0.14).toInt()
            setPadding(side, side / 2, side, side)
            addView(text("JBrain watch test\nbuild $build", 16f))
            if (build == 1L) {
                addView(button("1. Update myself to build 2") { selfUpdate() })
            } else {
                addView(text("Self-update: ${results.get("self_update") ?: "not tried"}", 13f))
            }
            addView(button("2. Time Wi-Fi") { timeWifi() })
            addView(button("3. Mic and speaker") { micAndSpeaker() })
            addView(status)
        }
        setContentView(ScrollView(this).apply { addView(column) })
        say(if (build == 2L) "Build 2 is running." else "Tap each test in turn.")
    }

    override fun onDestroy() {
        unregisterReceiver(installAnswers)
        wifi?.let(getSystemService(ConnectivityManager::class.java)::unregisterNetworkCallback)
        super.onDestroy()
    }

    private fun selfUpdate() {
        val allowed = packageManager.canRequestPackageInstalls()
        results.put("can_install", allowed.toString())
        results.put("self_update", "started")
        say("Installing build 2…")
        thread {
            val outcome = runCatching {
                val installer = packageManager.packageInstaller
                val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
                params.setAppPackageName(packageName)
                val id = installer.createSession(params)
                installer.openSession(id).use { session ->
                    assets.open("next.apk").use { input ->
                        session.openWrite("next.apk", 0, -1).use { out ->
                            input.copyTo(out)
                            session.fsync(out)
                        }
                    }
                    // Mutable: the installer adds its answer to it.
                    val answer = PendingIntent.getBroadcast(
                        this, id, Intent(ACTION_INSTALLED).setPackage(packageName),
                        PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                    )
                    session.commit(answer.intentSender)
                }
            }
            outcome.exceptionOrNull()?.let {
                results.put("self_update", "failed ${it.javaClass.simpleName} ${it.message}")
                say("It failed before the watch could answer: ${it.message}")
            }
        }
    }

    private var wifi: ConnectivityManager.NetworkCallback? = null

    private fun timeWifi() {
        val net = getSystemService(ConnectivityManager::class.java)
        val now = net.getNetworkCapabilities(net.activeNetwork)
        results.put("wifi_before", transports(now))
        wifi?.let(net::unregisterNetworkCallback)
        val started = SystemClock.elapsedRealtime()
        say("Asking for Wi-Fi…")
        val request = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .build()
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                val ms = SystemClock.elapsedRealtime() - started
                results.put("wifi_ms", ms.toString())
                say("Wi-Fi came up in $ms ms.")
                // Let it go at once, as a talk would when it ends.
                net.unregisterNetworkCallback(this)
                wifi = null
            }

            override fun onUnavailable() {
                results.put("wifi_ms", "none in 30 s")
                say("No Wi-Fi in 30 s. Is a saved network in range?")
                wifi = null
            }
        }
        wifi = callback
        net.requestNetwork(request, callback, WIFI_WAIT_MS)
    }

    private fun transports(caps: NetworkCapabilities?): String = when {
        caps == null -> "none"
        caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "wifi"
        caps.hasTransport(NetworkCapabilities.TRANSPORT_BLUETOOTH) -> "bluetooth"
        caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "cellular"
        else -> "other"
    }

    private fun micAndSpeaker() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), MIC)
            return
        }
        results.put("echo_canceler", AcousticEchoCanceler.isAvailable().toString())
        results.put("noise_suppressor", NoiseSuppressor.isAvailable().toString())
        val audio = getSystemService(AudioManager::class.java)
        results.put(
            "speaker",
            audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
                .any { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }.toString(),
        )
        say("Talk for 3 seconds…")
        thread {
            runCatching {
                val pcm = record()
                val peak = pcm.maxOfOrNull { abs(it.toInt()) } ?: 0
                results.put("mic_peak", peak.toString())
                say("Playing it back…")
                play(pcm)
                say("Did you hear yourself? Tell Claude, or it is in the results either way.")
            }.onFailure {
                results.put("mic", "failed ${it.javaClass.simpleName} ${it.message}")
                say("The mic or speaker failed. It is in the results.")
            }
        }
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, grants: IntArray) {
        if (code == MIC && grants.firstOrNull() == PackageManager.PERMISSION_GRANTED) micAndSpeaker()
        else if (code == MIC) results.put("mic", "refused")
    }

    @Suppress("MissingPermission") // asked for just before
    private fun record(): ShortArray {
        val size = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        // The source a talk would use: the phone-call path, which is where a watch damps its own echo.
        val rec = AudioRecord(
            MediaRecorder.AudioSource.VOICE_COMMUNICATION, RATE,
            AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(size, RATE),
        )
        val pcm = ShortArray(RATE * SECONDS)
        rec.startRecording()
        var at = 0
        while (at < pcm.size) {
            val n = rec.read(pcm, at, pcm.size - at)
            if (n <= 0) break
            at += n
        }
        rec.stop()
        rec.release()
        return pcm
    }

    private fun play(pcm: ShortArray) {
        val track = AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ASSISTANT)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build(),
            )
            .setAudioFormat(
                AudioFormat.Builder()
                    .setSampleRate(RATE)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build(),
            )
            .setTransferMode(AudioTrack.MODE_STATIC)
            .setBufferSizeInBytes(pcm.size * 2)
            .build()
        track.write(pcm, 0, pcm.size)
        track.play()
        Thread.sleep(SECONDS * 1000L + 300)
        track.release()
    }

    private fun say(words: String) = runOnUiThread { status.text = words }

    private fun text(words: String, size: Float) = TextView(this).apply {
        text = words
        textSize = size
        gravity = Gravity.CENTER
        setPadding(0, 8, 0, 8)
    }

    private fun button(label: String, run: () -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        setOnClickListener { run() }
    }

    private companion object {
        const val ACTION_INSTALLED = "com.jbrain.watchspike.INSTALLED"
        const val WIFI_WAIT_MS = 30_000
        const val MIC = 1
        const val RATE = 16_000
        const val SECONDS = 3
    }
}
