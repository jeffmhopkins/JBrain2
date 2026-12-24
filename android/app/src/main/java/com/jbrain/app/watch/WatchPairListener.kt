package com.jbrain.app.watch

import com.google.android.gms.tasks.Tasks
import com.google.android.gms.wearable.MessageEvent
import com.google.android.gms.wearable.Wearable
import com.google.android.gms.wearable.WearableListenerService
import com.jbrain.app.App
import com.jbrain.app.Trail
import com.jbrain.boxlink.PairTalk
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** The phone's half of pairing a watch with no walk ([PairTalk]): a watch of this app with no pairing
 * asks, the phone gets a code from the box and sends it, and once the watch has joined it lets the new
 * device in, when the box's words for it are the ones the watch sent. Google Play services binds this
 * only for this app's own messages; the box still sees an owner's confirmed phone ask for each code,
 * exactly as Add a watch does. */
class WatchPairListener : WearableListenerService() {
    private val app get() = application as App
    private val trail by lazy { Trail.of(this) }

    override fun onMessageReceived(event: MessageEvent) {
        when (event.path) {
            PairTalk.ASK -> give(event.sourceNodeId)
            // Its own thread: waiting for the box to list the watch would hold Play services' delivery.
            PairTalk.JOINED -> PairTalk.readWords(event.data)?.let { words ->
                thread(name = "watch-let-in") { letIn(event.sourceNodeId, words) }
            }
        }
    }

    private fun give(watch: String) {
        if (app.pairing.certificate == null || !app.pairing.confirmed) return say(watch, PairTalk.CANT, "Pair your phone with the box first, then open JBrain on the watch again.")
        val before = try {
            devices()?.map { it.id }?.toSet()
        } catch (e: IOException) {
            null
        } ?: return say(watch, PairTalk.CANT, "Your phone can't reach the box right now. Try again on home Wi-Fi.")
        val qr = try {
            val (status, body) = app.box.call("POST", BoxAnswers.SHOW, "{}")
            when (status) {
                200 -> BoxAnswers.qrText(body)
                409 -> return say(watch, PairTalk.CANT, "Another device is joining the box right now. Try again in a few minutes.")
                else -> null
            }
        } catch (e: IOException) {
            null
        } ?: return say(watch, PairTalk.CANT, "The box didn't give a pairing code. Try again in a minute.")
        synchronized(pending) { pending[watch] = before }
        trail.note("watch.auto_code")
        say(watch, PairTalk.CODE, PairTalk.code(qr, app.pairing.homeAddress))
    }

    /** The device that joined since the code went out, let in only if its words are the watch's. */
    private fun letIn(watch: String, words: List<String>) {
        val before = synchronized(pending) { pending.remove(watch) }
            ?: return say(watch, PairTalk.CANT, "Your phone lost track of this watch's code. Open JBrain on the watch again.")
        val until = System.currentTimeMillis() + FIND_MS
        while (System.currentTimeMillis() < until) {
            val joined = runCatching { devices() }.getOrNull()?.let { BoxAnswers.joined(it, before) }
            if (joined != null) {
                if (joined.words != words) {
                    trail.note("watch.auto_words_differ")
                    return say(watch, PairTalk.CANT, "The box's words for this watch didn't match. Use Add a watch on the phone.")
                }
                val status = runCatching { app.box.call("POST", BoxAnswers.confirm(joined.id)).first }.getOrNull()
                trail.note("watch.auto_confirm", "status" to (status ?: -1))
                return if (status == 204) {
                    say(watch, PairTalk.DONE, ByteArray(0))
                } else {
                    say(watch, PairTalk.CANT, "The box didn't let the watch in. Try again, or use Add a watch.")
                }
            }
            Thread.sleep(POLL_MS)
        }
        say(watch, PairTalk.CANT, "The box never saw the watch join. Try again on home Wi-Fi.")
    }

    private fun devices(): List<BoxAnswers.Device>? {
        val (status, body) = app.box.call("GET", BoxAnswers.DEVICES)
        return if (status == 200) BoxAnswers.devices(body) else null
    }

    private fun say(watch: String, path: String, text: String) = say(watch, path, text.toByteArray())

    private fun say(watch: String, path: String, data: ByteArray) {
        runCatching { Tasks.await(Wearable.getMessageClient(this).sendMessage(watch, path, data), SEND_S, TimeUnit.SECONDS) }
            .onFailure { trail.failed("watch.auto_send_failed", it) }
    }

    private companion object {
        /** Each watch's devices before its code went out, until it says it joined. */
        val pending = HashMap<String, Set<String>>()
        const val FIND_MS = 30_000L
        const val POLL_MS = 1_500L
        const val SEND_S = 15L
    }
}
