package com.jbrain.app.watch

import com.jbrain.app.watch.WatchSteps.Outcome
import org.json.JSONObject

/** The watch's calls on the app's bridge ([com.jbrain.app.NativeBridge], capability [CAPABILITY]):
 * the raw steps the box's own Add a watch page walks (docs/plans/ANDROID_APP_PLAN.md design change
 * 11). The page has the box and the walkthrough; this has only what needs the phone: finding the
 * watch, pairing, installing the box's build and handing over a code the page got from the box.
 * The page names no command, file or build: each call does [WatchSteps]' fixed work, and the build
 * comes from the box over the phone's own key. Which device is the watch is kept here, as the
 * six-digit pairing proved it, so the page can't point the pairing code at another one. */
class WatchBridge(private val steps: WatchSteps, private val pins: Pins) {
    /** The host the pairing proved is the watch, kept across walks and restarts. */
    interface Pins {
        var host: String?
    }

    /** Answers [call] with `{ok: true, …}` or `{ok: false, fix, detail}`; [progress] hears an
     * install's way along. Blocking. */
    fun handle(call: String, args: JSONObject, progress: (JSONObject) -> Unit): JSONObject {
        steps.look()
        // An address that doesn't read is no address at all. One typed is only a port for the
        // watch the pairing proved: anything that answers wireless debugging on the Wi-Fi can say
        // yes to it, so the page never points the install or the code at another device by one.
        val pinned = pins.host
        val asked = args.optString("address").takeIf { it.isNotBlank() }?.let(WatchLink::parse)
        val typed = asked?.takeIf { it.host == pinned }
        return when (call) {
            // Finding may dial an address typed, to see the watch at all when mDNS can't.
            "watch.find" -> when (val o = steps.wireless(asked, pinned)) {
                // Not pinned here: a device that knows this phone is the watch only once a pairing said so.
                is Outcome.Ok -> ok().put("paired", o.value != null && o.value == pinned)
                is Outcome.Failed -> failed(o)
            }
            "watch.reach" -> if (steps.connect(typed, pinned) != null) ok() else failed(steps.notFound(typed, pinned))
            "watch.pair" -> {
                val pairing = args.optString("pairing").takeIf { it.isNotBlank() }?.let(WatchLink::parse)
                when (val o = steps.pair(args.optString("code"), pairing)) {
                    is Outcome.Ok -> {
                        pins.host = o.value
                        ok()
                    }
                    is Outcome.Failed -> failed(o)
                }
            }
            "watch.install" -> {
                val at = steps.connect(typed, pinned) ?: return failed(steps.notFound(typed, pinned))
                val outcome = steps.install(at, adding = args.optBoolean("adding", true)) { putting, percent ->
                    progress(JSONObject().put("putting", putting).put("percent", percent))
                }
                when (outcome) {
                    is Outcome.Ok -> ok().put("selfUpdate", outcome.value)
                    is Outcome.Failed -> failed(outcome)
                }
            }
            "watch.handOver" -> {
                val qr = args.optString("qr").takeIf { it.isNotBlank() && it.length <= MAX_QR } ?: return failed(AddWatch.Fix.NO_CODE)
                val at = steps.connect(typed, pinned) ?: return failed(steps.notFound(typed, pinned))
                when (val o = steps.handOver(at, qr)) {
                    is Outcome.Ok -> ok()
                    is Outcome.Failed -> failed(o)
                }
            }
            else -> JSONObject().put("ok", false).put("fix", UNKNOWN)
        }
    }

    private fun ok() = JSONObject().put("ok", true)

    private fun failed(o: Outcome.Failed) = failed(o.fix, o.detail)

    private fun failed(fix: AddWatch.Fix, detail: String = "") =
        JSONObject().put("ok", false).put("fix", fix.name).put("detail", detail)

    companion object {
        /** What the page asks `capabilities()` for. A new call that an older page would misread
         * comes as `watch.v2`, beside this one. */
        const val CAPABILITY = "watch.v1"
        const val UNKNOWN = "UNKNOWN_CALL"
        val CALLS = setOf("watch.find", "watch.reach", "watch.pair", "watch.install", "watch.handOver")

        /** As the box hands it out ([BoxAnswers.qrText]'s own bound). */
        private const val MAX_QR = 8 * 1024
    }
}
