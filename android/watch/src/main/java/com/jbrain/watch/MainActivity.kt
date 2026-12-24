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
    private var mic by mutableStateOf(WatchSettings.Mic.MEDIUM)

    /** The setting, and a pause of it that lasts as long as this screen does. */
    private var choice by mutableStateOf(ListenChoice(WatchSettings.Mode.LISTEN))
    private val listenMode get() = choice.now

    /** How many lines the talks held when the screen was made: the answers since are this opening's. */
    private var seen by mutableStateOf(0)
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
        mic = settings.mic
        choice = ListenChoice(settings.mode)
        seen = Talks.ui.value.added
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
                        choice,
                        seen,
                        onTap = ::tapped,
                        onHold = ::held,
                        onRelease = ::released,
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
                        choice.setting,
                        volume,
                        audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC),
                        mic,
                        ui.road,
                        onVoice = { voiceOn = it; settings.voice = it },
                        onMode = ::switchMode,
                        onVolume = ::turnVolume,
                        // Kept for the next talk: the one open behind Settings ends with its answer.
                        onMic = { up -> mic = mic.step(up); settings.mic = mic },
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

    override fun onStart() {
        super.onStart()
        // Come back to after a while away, the screen shows the brain, not an old answer.
        if (Talks.ui.value.phase == TalkUi.Phase.IDLE) seen = Talks.ui.value.added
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
        // A talk left to end with its answer ([onStop]) is this screen's again.
        if (shown == Shown.Talk && TalkService.talking && listenMode == WatchSettings.Mode.LISTEN) TalkService.switchTo(listenMode)
        // Auto listen means the mic is live while the screen is open, not only after a tap.
        if (listenMode == WatchSettings.Mode.LISTEN) listenNow()
        // Off the talk's way: its own request, on a screen being opened, at most daily.
        if (box.pairing.paired && !keyguard.isDeviceLocked) {
            WatchUpdater.checkIfDue(this)
            TalkTuning.refreshIfDue(this)
        }
        if (box.pairing.paired) UpdateJob.book(this)
    }

    override fun onPause() {
        TalkService.onEnded = null
        WatchUpdater.onScreen = false
        super.onPause()
    }

    /** No longer showing: the talk does not go on behind the watch face ([Talking.leave]). */
    override fun onStop() {
        val screenOn = getSystemService(android.os.PowerManager::class.java).isInteractive
        if (!isChangingConfigurations) {
            when (Talking.leave(Talks.ui.value.phase, screenOn)) {
                Talking.Leave.STOP -> TalkService.stop(this)
                // Tap to talk ends with its answer, so the mic is not opened again.
                Talking.Leave.AFTER_ANSWER -> TalkService.switchTo(WatchSettings.Mode.TAP)
                Talking.Leave.NOTHING -> Unit
            }
        }
        holding = false
        super.onStop()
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
                if (talkNow) opened(mode)
                if (talkNow && !TalkService.talking) ask(mic = true, then = ::startTalk)
            }
            else -> Shown.Unpaired.also { autoPair() }
        }
    }

    /** A tile button's word on how to listen ([ListenChoice.opened]), taken before the talk is asked
     * for, so a lock or a permission prompt on the way does not lose it. A talk already going is told
     * of auto listen; "Tap to talk" leaves one alone, since that would close a mic it is hearing with. */
    private fun opened(by: WatchSettings.Mode?) {
        val live = TalkService.talking
        if (live && by != WatchSettings.Mode.LISTEN) return
        val next = choice.opened(by)
        if (next.setting != choice.setting) settings.mode = next.setting
        choice = next
        if (live) TalkService.switchTo(listenMode)
    }

    /** The phone is asked for a code, once the local network the join needs is allowed. */
    private fun autoPair() {
        if (AutoPair.shown.value != AutoPair.State.Idle) return
        ask(mic = false) {
            if (has(Manifest.permission.ACCESS_LOCAL_NETWORK)) AutoPair.ask(this) else shown = Shown.Problem(LOCAL_NETWORK_DENIED, again = false)
        }
    }

    /** Tap to talk held down: the talk begins under the finger, and lifting it sends ([released]).
     * Only from rest and only in tap to talk; auto listen ends what is said by itself. */
    private fun held() {
        // Anywhere else a slow press is still a press: it does what a tap does.
        if (TalkService.talking || listenMode != WatchSettings.Mode.TAP) return tapped()
        holding = true
        ask(mic = true, then = ::startTalk)
    }

    private fun released() {
        if (!holding) return
        holding = false
        TalkService.send()
    }

    private var holding = false

    private fun tapped() {
        when {
            // Tap to talk's second tap: what was said goes to the box.
            TalkService.send() -> Unit
            TalkService.interrupt() -> Unit
            TalkService.talking -> TalkService.stop(this)
            else -> ask(mic = true, then = ::startTalk)
        }
    }

    /** The Settings switch. The open talk is told only on the talk screen: behind Settings it is
     * left to end with its answer, and [backToTalk] takes it from there. */
    private fun switchMode(mode: WatchSettings.Mode) = choose(choice.set(mode))

    private fun modeButton() = choose(choice.button())

    private fun choose(next: ListenChoice) {
        val was = choice
        choice = next
        if (next.setting != was.setting) settings.mode = next.setting
        if (shown != Shown.Talk) return
        when {
            next.auto -> {
                TalkService.switchTo(WatchSettings.Mode.LISTEN)
                listenNow()
            }
            // A pause: an open mic with nothing asked is closed, a thing being said or an answer on
            // its way is let finish ([Talk.switchTo]).
            else -> TalkService.switchTo(WatchSettings.Mode.TAP)
        }
    }

    /** To History or Settings, where a mic left open would listen unseen: closed if it is open now,
     * and not to open again after an answer on its way ([Talk.switchTo] does both). */
    private fun leaveTalk(to: Shown) {
        TalkService.switchTo(WatchSettings.Mode.TAP)
        if (to == Shown.Settings) volume = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
        shown = to
    }

    private fun backToTalk() {
        shown = Shown.Talk
        // A talk still answering was told to end with its answer ([leaveTalk]): told again what it is.
        TalkService.switchTo(listenMode)
        if (choice.auto) listenNow()
    }

    private fun turnVolume(up: Boolean) {
        audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, if (up) AudioManager.ADJUST_RAISE else AudioManager.ADJUST_LOWER, 0)
        volume = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
    }


    /** Without asking: a screen opening must not put a permission prompt up by itself. */
    private fun listenNow(again: Boolean = false) {
        if (shown == Shown.Talk && box.pairing.paired && !TalkService.talking && !keyguard.isDeviceLocked &&
            has(Manifest.permission.RECORD_AUDIO)
        ) {
            TalkService.start(this, listenMode, again)
        }
    }

    private fun onScreenNow() = lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)

    private fun startTalk() {
        when {
            keyguard.isDeviceLocked -> shown = Shown.Locked
            else -> {
                shown = Shown.Talk
                // Paused, the setting still says auto: the talk is told what it is to be.
                TalkService.start(this, listenMode)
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
