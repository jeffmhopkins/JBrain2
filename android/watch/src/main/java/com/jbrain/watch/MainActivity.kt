package com.jbrain.watch

import android.Manifest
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

/** The one screen. Opened from the launcher, the complication or the tile, a paired watch starts
 * talking at once ("you tap … and just start talking"); an unpaired one shows the pairing. */
class MainActivity : ComponentActivity() {
    private val box by lazy { WatchBox.of(this) }

    private sealed interface Shown {
        data object Talk : Shown
        data object Unpaired : Shown
        data object CanJoin : Shown
        data object Joining : Shown
        data class Words(val words: List<String>) : Shown
        data class Problem(val text: String, val again: Boolean) : Shown
        data object NeedsMic : Shown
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
            when (val s = shown) {
                Shown.Talk -> TalkScreen(ui, onTap = ::tapped, onAddNetwork = ::addNetwork)
                Shown.Unpaired -> Message("Pair from your phone", "In the JBrain app: Settings → Devices → Add a watch.")
                Shown.CanJoin -> Message("Join your box", "Your phone passed this watch a pairing code. Joining works on home Wi-Fi.", "Join") { join() }
                Shown.Joining -> Message("Joining…", "Asking the box for this watch's own key.")
                is Shown.Words -> Words(s.words) {
                    box.pairing.wordsSeen = true
                    shown = Shown.Talk
                    startTalk()
                }
                is Shown.Problem -> Message("Not joined", s.text, if (s.again) "Try again" else null, problem = true) { join() }
                Shown.NeedsMic -> Message("jerv needs the mic", "Allow the microphone to talk.", "Allow") { ask(mic = true, then = ::startTalk) }
            }
            LaunchedEffect(ui.notLetIn) {
                if (ui.notLetIn) {
                    Talks.set { it.copy(notLetIn = false) }
                    shown = Shown.Words(box.pairing.words)
                }
            }
        }
        route()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        route()
    }

    /** Where to begin: the words not yet looked at, a talk, or the pairing. */
    private fun route() {
        val pairing = box.pairing
        shown = when {
            pairing.paired && !pairing.wordsSeen -> Shown.Words(pairing.words)
            pairing.paired -> Shown.Talk.also { if (!TalkService.talking) ask(mic = true, then = ::startTalk) }
            Handover.file(filesDir).exists() -> Shown.CanJoin
            else -> Shown.Unpaired
        }
    }

    private fun tapped() = if (TalkService.talking) TalkService.stop(this) else ask(mic = true, then = ::startTalk)

    private fun startTalk() {
        shown = Shown.Talk
        TalkService.start(this)
    }

    private fun join() {
        ask(mic = false) {
            shown = Shown.Joining
            thread(name = "join") {
                val next = try {
                    Shown.Words(Joining.join(box))
                } catch (e: Enrollment.Refused) {
                    Shown.Problem(problem(e.problem), again = e.problem == Enrollment.Problem.UNREACHABLE)
                } catch (e: Exception) {
                    Shown.Problem("Something went wrong making this watch's key.", again = true)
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
    }
}
