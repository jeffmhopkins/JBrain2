package com.jbrain.watch

import android.os.Build
import com.jbrain.boxlink.BoxClient
import com.jbrain.boxlink.DeviceKey
import com.jbrain.boxlink.Enrollment

/** The watch's own pairing, from the code the phone handed over: a new P-384 key in the Keystore
 * that signs only while the watch is unlocked, the enrollment the phone app makes after a scan
 * ([BoxClient.pair], word for word the same), and the six words to compare in Settings → Devices. The box's pairing site is on the home network only, so
 * the request goes out over the watch's Wi-Fi, bound to it. */
object Joining {
    /** Wi-Fi this long in coming is not home Wi-Fi in range. */
    private const val WIFI_MS = 20_000L

    /** The words, once the box has let the watch in; throws [Enrollment.Refused] with why not. */
    fun join(box: WatchBox): List<String> {
        val file = Handover.live(box.appFiles) ?: throw Enrollment.Refused(Enrollment.Problem.EXPIRED)
        val text = runCatching { file.readText() }.getOrNull() ?: throw Enrollment.Refused(Enrollment.Problem.FAILED)
        val qr = try {
            Handover.read(text, Enrollment.pin(box.ownerCa))
        } catch (e: Enrollment.Refused) {
            file.delete()
            throw e
        } ?: run {
            file.delete()
            throw Enrollment.Refused(Enrollment.Problem.NOT_OUR_BOX)
        }
        val wifi = box.net.awaitWifi(WIFI_MS) ?: throw Enrollment.Refused(Enrollment.Problem.UNREACHABLE)
        try {
            // A watch added again: its old pairing is the box's to remove, and no use here once this
            // code is spent, so it goes before the new key is made rather than lingering beside it.
            box.pairing.forget()
            val key = DeviceKey.createUnlockedOnly()
            val client = BoxClient { url -> BoxClient.connect(url, wifi::openConnection) }
            val (paired, cert) = BoxClient.pair(client, qr, key, Build.MODEL, box.ownerCa)
            box.pairing.save(paired, cert, key, Handover.homeHost(qr), qr.away)
            file.delete()
            return paired.words
        } catch (e: Enrollment.Refused) {
            // One that never reached the box can be tried again; any other answer spent the code.
            if (e.problem != Enrollment.Problem.UNREACHABLE) file.delete()
            throw e
        } catch (e: Exception) {
            // Whether or not the box spent the code, it is not to be tried again from here.
            file.delete()
            throw e
        } finally {
            box.net.release()
        }
    }
}
