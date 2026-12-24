package com.jbrain.watch

import android.Manifest
import android.app.KeyguardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioManager
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import com.jbrain.boxlink.Enrollment
import kotlin.concurrent.thread

/** The one screen. Opened from the complication or the tile, a paired watch starts talking at once
 * ("you tap … and just start talking"); from the launcher, or by anything else, it shows the talk
 * screen and waits for the owner's tap ([Launch]). An unpaired one shows the pairing. */
class MainActivity : ComponentActivity() {
    private val box by lazy { WatchBox.of(this) }
    private val keyguard by lazy { getSystemService(KeyguardManager::class.java) }

    private sealed interface Shown {
        data object Talk : Shown
        data object Unpaired : Shown
        data object CanJoin : Shown
        data object Joining : Shown
        data class Words(val words: List<String>) : Shown
        data class Problem(val text: String, val again: Boolean) : Shown
        data object NeedsMic : Shown
        data object Locked : Shown
        data object Settings : Shown
        data object History : Shown
    }

    private val settings by lazy { WatchSettings(this) }
    private var voiceOn by mutableStateOf(true)

    /** How a talk listens right now: the setting, or tap to talk while auto listen is [paused]. */
    private var listenMode by mutableStateOf(WatchSettings.Mode.LISTEN)

    /** The setting itself, which a pause leaves alone. */
    private var setMode by mutableStateOf(WatchSettings.Mode.LISTEN)

    /** Auto listen held off from the talk screen's button, until it is taken up again or the app is
     * opened afresh. */
    private var paused by mutableStateOf(false)
    private var volume by mutableStateOf(0)
    private val audio by lazy { getSystemService(AudioManager::class.java) }

    private var shown by mutableStateOf<Shown>(Shown.Unpaired)

    private val permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        val then = afterAsking ?: return@registerForActivityResult
        afterAsking = null
        // Without the local network a talk still goes by the tunnel; without the mic there is none.
        if (askedMic && !has(Manifest.permission.RECORD_AUDIO)) shown = Shown.NeedsMic else then()
    }
    private var afterAsking: (() -> Unit)? = null
    private var askedMic = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Talks.load(Talks.file(this))
        voiceOn = settings.voice
        listenMode = settings.mode
        setMode = listenMode
        volume = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
        setContent {
            val ui by Talks.ui.collectAsState()
            val update by SelfUpdate.shown.collectAsState()
            val pairing by AutoPair.shown.collectAsState()
            LaunchedEffect(pairing) {
                if (pairing == AutoPair.State.Done && shown == Shown.Unpaired) {
                    AutoPair.forget()
                    shown = Shown.Talk
                }
            }
            BackHandler(enabled = shown == Shown.Settings || shown == Shown.History, onBack = ::backToTalk)
            WatchTheme {
                when (val s = shown) {
                    Shown.Talk -> TalkScreen(
                        ui,
                        update,
                        setMode,
                        paused,
                        onTap = ::tapped,
                        onModeButton = ::modeButton,
                        onAddNetwork = ::addNetwork,
                        onHistory = { leaveTalk(Shown.History) },
                        onSettings = { leaveTalk(Shown.Settings) },
                    ) {
                        WatchUpdater.install(this)
                    }
                    Shown.History -> HistoryScreen(ui.lines, onBack = ::backToTalk)
                    Shown.Settings -> SettingsScreen(
                        voiceOn,
                        setMode,
                        volume,
                        audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC),
                        ui.road,
                        onVoice = { voiceOn = it; settings.voice = it },
                        onMode = ::switchMode,
                        onVolume = ::turnVolume,
                        onBack = ::backToTalk,
                    )
                    Shown.Unpaired -> when (val p = pairing) {
                        AutoPair.State.Idle, AutoPair.State.Asking -> Message("Pairing…", "Connecting to your phone. Keep it nearby, on home Wi-Fi.")
                        AutoPair.State.Joining -> Message("Joining…", "Making this watch's own key with your box.")
                        AutoPair.State.Waiting -> Message("Almost there", "Your phone is letting this watch in.")
                        AutoPair.State.Done -> Message("Paired", "")
                        is AutoPair.State.Failed -> Message("Not paired yet", p.why, "Try again", problem = true) {
                            AutoPair.forget()
                            autoPair()
                        }
                    }
                    Shown.CanJoin -> Message(
                        "Join your box",
                        "Your phone passed this watch a pairing code. Tap Join, then check the words shown here against the phone's. Joining works on home Wi-Fi.",
                        "Join",
                    ) { join() }
                    Shown.Joining -> Message("Joining…", "Asking the box for this watch's own key.")
                    is Shown.Words -> Words(s.words) {
                        box.pairing.wordsSeen = true
                        shown = Shown.Talk
                        startTalk()
                    }
                    is Shown.Problem -> Message("Not joined", s.text, if (s.again) "Try again" else null, problem = true) { join() }
                    Shown.NeedsMic -> Message("JBrain needs the mic", "Allow the microphone to talk.", "Allow") { ask(mic = true, then = ::startTalk) }
                    Shown.Locked -> Message("Locked", "Unlock the watch to talk to JBrain.", "Talk") { startTalk() }
                }
            }
            // A talk keeps the screen on: the owner reads the answer as it comes, and the watch's own
            // timeout dimmed it mid-reply.
            LaunchedEffect(ui.phase) {
                if (ui.phase == TalkUi.Phase.IDLE) {
                    window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                } else {
                    window.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                }
            }
            LaunchedEffect(ui.notLetIn) {
                if (ui.notLetIn) {
                    Talks.set { it.copy(notLetIn = false) }
                    shown = Shown.Words(box.pairing.words)
                }
            }
        }
        // A screen rebuilt (turned, or the process back) is not a new tap on the tile.
        route(talkNow = savedInstanceState == null && marked(intent), Launch.mode(intent.getStringExtra(Launch.MODE)))
    }

    override fun onResume() {
        super.onResume()
        WatchUpdater.onScreen = true
        TalkService.onEnded = { end ->
            // After the old talk's mic has closed (100 ms on), so the new one can have it.
            window.decorView.postDelayed({
                if (end.mode == WatchSettings.Mode.LISTEN && listenMode == WatchSettings.Mode.LISTEN &&
                    Talking.listenAgain(end.why, end.heardAny, end.idleInARow, onScreen = onScreenNow())
                ) {
                    listenNow(again = true)
                }
            }, RELISTEN_AFTER_MS)
        }
        // Auto listen means the mic is live while the screen is open, not only after a tap.
        if (listenMode == WatchSettings.Mode.LISTEN) listenNow()
        // Off the talk's way: its own request, on a screen being opened, at most daily.
        if (box.pairing.paired && !keyguard.isDeviceLocked) WatchUpdater.checkIfDue(this)
        if (box.pairing.paired) UpdateJob.book(this)
    }

    override fun onPause() {
        TalkService.onEnded = null
        WatchUpdater.onScreen = false
        super.onPause()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        route(talkNow = marked(intent), Launch.mode(intent.getStringExtra(Launch.MODE)))
    }

    // Recents replays the tile's old intent: that is not a new tap either.
    private fun marked(intent: Intent) =
        intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0 &&
            Launch.talkNow(intent.getStringExtra(Launch.EXTRA), box.launchToken)

    /** Where to begin: a code just handed over (ahead of any old pairing, which joining replaces: the
     * phone sends one only to a watch being added), the words not yet looked at, the talk screen
     * (talking at once when [talkNow]), or the pairing. */
    private fun route(talkNow: Boolean, mode: WatchSettings.Mode?) {
        val pairing = box.pairing
        shown = when {
            Handover.live(filesDir) != null -> Shown.CanJoin
            pairing.paired && !pairing.wordsSeen -> Shown.Words(pairing.words)
            pairing.paired -> Shown.Talk.also {
                if (talkNow && !TalkService.talking) ask(mic = true) { startTalk(mode) }
            }
            else -> Shown.Unpaired.also { autoPair() }
        }
    }

    /** The phone is asked for a code, once the local network the join needs is allowed. */
    private fun autoPair() {
        if (AutoPair.shown.value != AutoPair.State.Idle) return
        ask(mic = false) {
            if (has(Manifest.permission.ACCESS_LOCAL_NETWORK)) AutoPair.ask(this) else shown = Shown.Problem(LOCAL_NETWORK_DENIED, again = false)
        }
    }

    private fun tapped() {
        when {
            TalkService.interrupt() -> Unit
            TalkService.talking -> TalkService.stop(this)
            else -> ask(mic = true, then = ::startTalk)
        }
    }

    private fun switchMode(mode: WatchSettings.Mode) {
        paused = false
        listenMode = mode
        setMode = mode
        settings.mode = mode
        TalkService.switchTo(mode)
        if (mode == WatchSettings.Mode.LISTEN) listenNow()
    }

    /** The talk screen's one button: auto listen on, held off, or taken up again ([Face.modeButton]). */
    private fun modeButton() {
        when {
            setMode == WatchSettings.Mode.TAP -> switchMode(WatchSettings.Mode.LISTEN)
            paused -> switchMode(WatchSettings.Mode.LISTEN)
            else -> {
                paused = true
                listenMode = WatchSettings.Mode.TAP
                // An open mic with nothing asked is closed; an answer on its way is let finish.
                if (Talks.ui.value.phase == TalkUi.Phase.LISTENING) TalkService.stop(this) else TalkService.switchTo(WatchSettings.Mode.TAP)
            }
        }
    }

    /** To History or Settings, where a mic left open would listen unseen. */
    private fun leaveTalk(to: Shown) {
        if (Talks.ui.value.phase == TalkUi.Phase.LISTENING) TalkService.stop(this)
        shown = to
    }

    private fun backToTalk() {
        shown = Shown.Talk
        if (listenMode == WatchSettings.Mode.LISTEN) listenNow()
    }

    private fun turnVolume(up: Boolean) {
        audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, if (up) AudioManager.ADJUST_RAISE else AudioManager.ADJUST_LOWER, 0)
        volume = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
    }

    private fun startTalk() = startTalk(null)

    /** Without asking: a screen opening must not put a permission prompt up by itself. */
    private fun listenNow(again: Boolean = false) {
        if (shown == Shown.Talk && box.pairing.paired && !TalkService.talking && !keyguard.isDeviceLocked &&
            has(Manifest.permission.RECORD_AUDIO)
        ) {
            TalkService.start(this, again = again)
        }
    }

    private fun onScreenNow() = lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)

    /** [mode] from a tile button for this talk alone; null follows the setting. */
    private fun startTalk(mode: WatchSettings.Mode?) {
        when {
            keyguard.isDeviceLocked -> shown = Shown.Locked
            else -> {
                shown = Shown.Talk
                // Paused, the setting still says auto: the talk is told what it is to be.
                TalkService.start(this, mode ?: listenMode)
            }
        }
    }

    private fun join() {
        ask(mic = false) {
            if (!has(Manifest.permission.ACCESS_LOCAL_NETWORK)) {
                shown = Shown.Problem(LOCAL_NETWORK_DENIED, again = true)
                return@ask
            }
            shown = Shown.Joining
            thread(name = "join") {
                val next = try {
                    Shown.Words(Joining.join(box))
                } catch (e: Enrollment.Refused) {
                    Shown.Problem(Joining.problem(e.problem, e.cause), again = e.problem == Enrollment.Problem.UNREACHABLE)
                } catch (e: Exception) {
                    Shown.Problem("Something went wrong making this watch's key. Start Add a watch again on the phone.", again = false)
                }
                runOnUiThread { shown = next }
            }
        }
    }

    /** The mic for a talk, and the local network for the home road (a runtime permission from API 37). */
    private fun ask(mic: Boolean, then: () -> Unit) {
        val wanted = (if (mic) listOf(Manifest.permission.RECORD_AUDIO) else emptyList())
            .plus(Manifest.permission.ACCESS_LOCAL_NETWORK)
            .filterNot(::has)
        if (wanted.isEmpty()) return then()
        afterAsking = then
        askedMic = mic
        permissions.launch(wanted.toTypedArray())
    }

    private fun has(permission: String) = checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    /** The watch's own Add network screen: asking for Wi-Fi only joins a network already saved. */
    private fun addNetwork() {
        val wear = Intent(ADD_NETWORK)
        val intent = if (wear.resolveActivity(packageManager) != null) wear else Intent(Settings.ACTION_WIFI_SETTINGS)
        runCatching { startActivity(intent) }
    }

    private companion object {
        const val RELISTEN_AFTER_MS = 400L
        /** From the Wear OS network guide. */
        const val ADD_NETWORK = "com.google.android.clockwork.settings.connectivity.wifi.ADD_NETWORK_SETTINGS"

        const val LOCAL_NETWORK_DENIED =
            "Joining talks to the box on your home network, which needs the local network permission. " +
                "Allow it for JBrain (Settings → Apps → JBrain → Permissions), then try again."
    }
}
