package com.jbrain.watch

import android.content.Context
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.wearable.MessageEvent
import com.google.android.gms.wearable.Wearable
import com.google.android.gms.wearable.WearableListenerService
import com.jbrain.boxlink.Enrollment
import com.jbrain.boxlink.PairTalk
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/** The watch pairing by itself ([PairTalk]): with no pairing it asks the phone app over their
 * Bluetooth link, joins with the code the phone sends, tells the phone its key's words, and is let
 * in. The code is checked against the owner CA as a handed-over one is ([Joining]), so the words are
 * the phone's check and never the owner's to read. */
object AutoPair {
    sealed interface State {
        data object Idle : State
        data object Asking : State
        data object Joining : State
        data object Waiting : State
        data object Done : State
        data class Failed(val why: String) : State
    }

    private val state = MutableStateFlow<State>(State.Idle)
    val shown: StateFlow<State> = state

    /** Asks every phone connected to this watch; only the owner's has this app to answer. */
    fun ask(context: Context) {
        val app = context.applicationContext
        if (state.value in setOf(State.Asking, State.Joining, State.Waiting)) return
        state.value = State.Asking
        thread(name = "auto-pair") {
            val phones = runCatching {
                Tasks.await(Wearable.getNodeClient(app).connectedNodes, SEND_S, TimeUnit.SECONDS)
            }.getOrNull().orEmpty()
            if (phones.isEmpty()) {
                state.value = State.Failed("Your phone isn't connected to this watch. Keep it nearby with Bluetooth on, then try again.")
                return@thread
            }
            phones.forEach { send(app, it.id, PairTalk.ASK, ByteArray(0)) }
            Thread.sleep(ANSWER_MS)
            if (state.value == State.Asking) {
                state.value = State.Failed("Your phone didn't answer. Open JBrain on the phone once, then try again.")
            }
        }
    }

    fun forget() {
        state.value = State.Idle
    }

    internal fun received(context: Context, phone: String, event: MessageEvent) {
        when (event.path) {
            PairTalk.CODE -> join(context.applicationContext, phone, event.data)
            PairTalk.DONE -> if (state.value == State.Waiting) state.value = State.Done
            PairTalk.CANT -> state.value = State.Failed(PairTalk.reason(event.data))
        }
    }

    private fun join(app: Context, phone: String, data: ByteArray) {
        if (state.value != State.Asking) return
        val (qr, address) = PairTalk.readCode(data) ?: return
        state.value = State.Joining
        thread(name = "auto-join") {
            val box = WatchBox.of(app)
            Handover.file(app.filesDir).writeText(qr)
            Handover.addressFile(app.filesDir).writeText(address.orEmpty())
            val words = try {
                Joining.join(box)
            } catch (e: Enrollment.Refused) {
                state.value = State.Failed(Joining.problem(e.problem, e.cause))
                return@thread
            } catch (e: Exception) {
                state.value = State.Failed("Something went wrong making this watch's key. Try again.")
                return@thread
            }
            // The phone compares them with the box's: the owner has nothing to read.
            box.pairing.wordsSeen = true
            state.value = State.Waiting
            send(app, phone, PairTalk.JOINED, PairTalk.words(words))
        }
    }

    private fun send(app: Context, node: String, path: String, data: ByteArray) {
        runCatching { Tasks.await(Wearable.getMessageClient(app).sendMessage(node, path, data), SEND_S, TimeUnit.SECONDS) }
    }

    private const val SEND_S = 15L
    private const val ANSWER_MS = 20_000L
}

/** Google Play services' delivery of the phone app's answers. It binds this only for messages from
 * this same app on the phone. */
class PhoneListener : WearableListenerService() {
    override fun onMessageReceived(event: MessageEvent) = AutoPair.received(this, event.sourceNodeId, event)
}
