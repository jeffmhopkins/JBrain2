package com.jbrain.watch

import com.jbrain.boxlink.Enrollment
import java.io.File

/** The pairing code, handed over by the phone app. The watch has no camera, so the phone passes what
 * the box's QR holds (`qr_text` from `/api/owner-devices/enroll/show`) over wireless debugging, into a
 * file only this app can read ([HandoverDrop]); then the watch enrolls exactly as a phone that scanned
 * it would. The file is checked as a scanned code is: by the owner CA this build carries. */
object Handover {
    const val FILE = "handover.json"

    /** A QR is a few hundred bytes; a file much larger is not one. */
    const val MAX_BYTES = 8 * 1024

    /** The box's enrollment window (`owner_tunnel/enrollment.py` WINDOW): a code older is spent. */
    const val LIFETIME_MS = 5 * 60_000L

    fun file(filesDir: File) = File(filesDir, FILE)

    /** The box's IPv4 address at home, handed over beside the code by the phone, which has it. */
    fun addressFile(filesDir: File) = File(filesDir, "handover-address")

    /** That address, if it is one: a dotted IPv4 literal and nothing else, so it can never make the
     * watch look a name up or dial anything but one host. */
    fun address(filesDir: File): String? = addressFile(filesDir).takeIf { it.exists() }
        ?.let { runCatching { it.readText().trim() }.getOrNull() }
        ?.takeIf { isIpv4(it) && com.jbrain.boxlink.HomePath.isHomeAddress(it) }

    fun isIpv4(text: String): Boolean {
        val parts = text.split('.')
        return parts.size == 4 && parts.all { p -> p.length in 1..3 && p.all(Char::isDigit) && p.toInt() <= 255 }
    }

    /** The code and its address, together. */
    fun spend(filesDir: File) {
        file(filesDir).delete()
        addressFile(filesDir).delete()
    }

    /** The code handed over, unless it has outlived the box's window, when it is deleted: a pairing
     * code is no thing to keep lying about once it can do nothing. */
    fun live(filesDir: File, nowMs: Long = System.currentTimeMillis()): File? {
        val file = file(filesDir)
        if (!file.exists()) return null
        if (stale(file.lastModified(), nowMs)) {
            spend(filesDir)
            return null
        }
        return file
    }

    /** A clock set back makes a fresh file look as if from the future, which is no better. */
    fun stale(modifiedMs: Long, nowMs: Long) = nowMs - modifiedMs !in 0..LIFETIME_MS

    /** The code in [text], if it is this box's; null for anything that is no pairing code at all.
     * Throws [Enrollment.Refused] for another box's. */
    fun read(text: String, ownerCaPin: String): Enrollment.Qr? {
        if (text.length > MAX_BYTES) return null
        return Enrollment.read(text.trim(), ownerCaPin)
    }

    /** The box's name on the home network, from the code its CA signs. */
    fun homeHost(qr: Enrollment.Qr): String = java.net.URI(qr.lan).host
}
