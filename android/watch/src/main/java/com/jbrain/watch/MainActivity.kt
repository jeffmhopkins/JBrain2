package com.jbrain.watch

import android.Manifest
import android.app.KeyguardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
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
        data class CanJoin(val check: String) : Shown
        data object Joining : Shown
        data class Words(val words: List<String>) : Shown
        data class Problem(val text: String, val again: Boolean) : Shown
        data object NeedsMic : Shown
        data object NoLock : Shown
        data object Locked : Shown
    }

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
        setContent {
            val ui by Talks.ui.collectAsState()
            val update by SelfUpdate.shown.collectAsState()
            when (val s = shown) {
                Shown.Talk -> TalkScreen(ui, update, onTap = ::tapped, onAddNetwork = ::addNetwork) { WatchUpdater.install(this) }
                Shown.Unpaired -> Message("Pair from your phone", "In the JBrain app: Settings → Devices → Add a watch.")
                is Shown.CanJoin -> Message(
                    "Join your box",
                    "Your phone passed this watch a pairing code. The phone shows the check ${s.check}: tap Join only if it does. Joining works on home Wi-Fi.",
                    "Join",
                ) { join() }
                Shown.Joining -> Message("Joining…", "Asking the box for this watch's own key.")
                is Shown.Words -> Words(s.words) {
                    box.pairing.wordsSeen = true
                    shown = Shown.Talk
                    startTalk()
                }
                is Shown.Problem -> Message("Not joined", s.text, if (s.again) "Try again" else null, problem = true) { join() }
                Shown.NeedsMic -> Message("jerv needs the mic", "Allow the microphone to talk.", "Allow") { ask(mic = true, then = ::startTalk) }
                Shown.NoLock -> Message(
                    "Set a screen lock",
                    "This watch's key to your box works only while the watch is unlocked, so it needs a screen lock first.",
                    "Try again",
                    problem = true,
                ) { route(talkNow = false) }
                Shown.Locked -> Message("Locked", "Unlock the watch to talk to jerv.", "Talk") { startTalk() }
            }
            LaunchedEffect(ui.notLetIn) {
                if (ui.notLetIn) {
                    Talks.set { it.copy(notLetIn = false) }
                    shown = Shown.Words(box.pairing.words)
                }
            }
        }
        // A screen rebuilt (turned, or the process back) is not a new tap on the tile.
        route(talkNow = savedInstanceState == null && marked(intent))
    }

    override fun onResume() {
        super.onResume()
        // Off the talk's way: its own request, on a screen being opened, at most daily.
        if (box.pairing.paired && keyguard.isDeviceSecure && !keyguard.isDeviceLocked) WatchUpdater.checkIfDue(this)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        route(talkNow = marked(intent))
    }

    // Recents replays the tile's old intent: that is not a new tap either.
    private fun marked(intent: Intent) =
        intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0 &&
            Launch.talkNow(intent.getStringExtra(Launch.EXTRA), box.launchToken)

    /** Where to begin: a code just handed over (ahead of any old pairing, which joining replaces: the
     * phone sends one only to a watch being added), the words not yet looked at, the talk screen
     * (talking at once when [talkNow]), or the pairing. */
    private fun route(talkNow: Boolean) {
        val pairing = box.pairing
        val handedOver = Handover.live(filesDir)?.let { file -> runCatching { file.readText() }.getOrNull() }
        shown = when {
            handedOver != null -> Shown.CanJoin(Enrollment.handoverCheck(handedOver))
            pairing.paired && !keyguard.isDeviceSecure -> Shown.NoLock
            pairing.paired && !pairing.wordsSeen -> Shown.Words(pairing.words)
            pairing.paired -> Shown.Talk.also { if (talkNow && !TalkService.talking) ask(mic = true, then = ::startTalk) }
            else -> Shown.Unpaired
        }
    }

    private fun tapped() = if (TalkService.talking) TalkService.stop(this) else ask(mic = true, then = ::startTalk)

    private fun startTalk() {
        when {
            !keyguard.isDeviceSecure -> shown = Shown.NoLock
            keyguard.isDeviceLocked -> shown = Shown.Locked
            else -> {
                shown = Shown.Talk
                TalkService.start(this)
            }
        }
    }

    private fun join() {
        // The key it makes is held to an unlocked watch, which means nothing on a watch with no lock.
        if (!keyguard.isDeviceSecure) {
            shown = Shown.Problem("Set a screen lock on the watch first: its key to your box works only while the watch is unlocked.", again = true)
            return
        }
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
                    Shown.Problem(problem(e.problem), again = e.problem == Enrollment.Problem.UNREACHABLE)
                } catch (e: Exception) {
                    Shown.Problem("Something went wrong making this watch's key. Start Add a watch again on the phone.", again = false)
                }
                runOnUiThread { shown = next }
            }
        }
    }

    private fun problem(p: Enrollment.Problem) = when (p) {
        Enrollment.Problem.NOT_OUR_BOX -> "That code isn't from your box. Start Add a watch again on the phone."
        Enrollment.Problem.EXPIRED -> "The code ran out. Start Add a watch again on the phone."
        Enrollment.Problem.UNREACHABLE -> "The watch isn't on home Wi-Fi, and joining only works there."
        Enrollment.Problem.FAILED -> "The box couldn't add this watch. Start Add a watch again on the phone."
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
        /** From the Wear OS network guide. */
        const val ADD_NETWORK = "com.google.android.clockwork.settings.connectivity.wifi.ADD_NETWORK_SETTINGS"

        const val LOCAL_NETWORK_DENIED =
            "Joining talks to the box on your home network, which needs the local network permission. " +
                "Allow it for JBrain (Settings → Apps → JBrain → Permissions), then try again."
    }
}
