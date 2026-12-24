package com.jbrain.watch

import android.os.Build
import com.jbrain.boxlink.BoxClient
import com.jbrain.boxlink.DeviceKey
import com.jbrain.boxlink.Enrollment

/** The watch's own pairing, from the code the phone handed over: a new P-384 key in the Keystore
 * (no screen lock needed: owner, 2026-12-24), the enrollment the phone app makes after a scan
 * ([BoxClient.pair], word for word the same), and the six words to compare in Device settings → Phones & watch. The box's pairing site is on the home network only, so
 * the request goes out over the watch's Wi-Fi, bound to it. */
object Joining {
    /** Wi-Fi this long in coming is not home Wi-Fi in range. Generous: next to its phone a watch
     * brings Wi-Fi up only on request, and that can take a while. */
    private const val WIFI_MS = 45_000L

    /** Which part failed, in words: "isn't on home Wi-Fi" alone sent the owner looking at the wrong
     * thing, with the watch on the Wi-Fi all along (2026-12-24). */
    fun unreachable(cause: Throwable?): String = when (cause) {
        null -> "The watch's Wi-Fi didn't come up. Check the watch is on your home Wi-Fi, then try again."
        is java.net.UnknownHostException -> "The watch is on Wi-Fi but can't find the box by its name there (${cause.message ?: "no name"})."
        is java.net.SocketTimeoutException -> "The watch is on Wi-Fi but the box didn't answer in time. Try again."
        else -> "The watch is on Wi-Fi but couldn't reach the box (${cause.javaClass.simpleName}${cause.message?.let { ": " + it.takeLast(60) } ?: ""})."
    }

    /** Why a join failed, for the screen. */
    fun problem(p: Enrollment.Problem, cause: Throwable?) = when (p) {
        Enrollment.Problem.NOT_OUR_BOX -> "That code isn't from your box. Try again from the phone."
        Enrollment.Problem.EXPIRED -> "The code ran out. Try again."
        Enrollment.Problem.UNREACHABLE -> unreachable(cause)
        Enrollment.Problem.FAILED -> "The box couldn't add this watch. Try again."
    }

    /** The words, once the box has let the watch in; throws [Enrollment.Refused] with why not. */
    fun join(box: WatchBox): List<String> {
        val file = Handover.live(box.appFiles) ?: throw Enrollment.Refused(Enrollment.Problem.EXPIRED)
        val text = runCatching { file.readText() }.getOrNull() ?: throw Enrollment.Refused(Enrollment.Problem.FAILED)
        val qr = try {
            Handover.read(text, Enrollment.pin(box.ownerCa))
        } catch (e: Enrollment.Refused) {
            Handover.spend(box.appFiles)
            throw e
        } ?: run {
            Handover.spend(box.appFiles)
            throw Enrollment.Refused(Enrollment.Problem.NOT_OUR_BOX)
        }
        val wifi = box.net.awaitWifi(WIFI_MS) ?: run {
            // The request stays open otherwise, and Wi-Fi held up costs the battery.
            box.net.release()
            throw Enrollment.Refused(Enrollment.Problem.UNREACHABLE)
        }
        try {
            // A watch added again: its old pairing is the box's to remove, and no use here once this
            // code is spent, so it goes before the new key is made rather than lingering beside it.
            box.pairing.forget()
            val key = DeviceKey.create()
            val address = Handover.address(box.appFiles)
            val client = BoxClient.overLan(WatchNet.over(wifi), address)
            val (paired, cert) = BoxClient.pair(client, qr, key, Build.MODEL, box.ownerCa)
            box.pairing.save(paired, cert, key, Handover.homeHost(qr), qr.away)
            address?.let { box.pairing.lastAddress = it }
            Handover.spend(box.appFiles)
            return paired.words
        } catch (e: Enrollment.Refused) {
            // One that never reached the box can be tried again; any other answer spent the code.
            if (e.problem != Enrollment.Problem.UNREACHABLE) Handover.spend(box.appFiles)
            throw e
        } catch (e: Exception) {
            // Whether or not the box spent the code, it is not to be tried again from here.
            Handover.spend(box.appFiles)
            throw e
        } finally {
            box.net.release()
        }
    }
}
