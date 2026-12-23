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

    fun file(filesDir: File) = File(filesDir, FILE)

    /** The code in [text], if it is this box's; null for anything that is no pairing code at all.
     * Throws [Enrollment.Refused] for another box's. */
    fun read(text: String, ownerCaPin: String): Enrollment.Qr? {
        if (text.length > MAX_BYTES) return null
        return Enrollment.read(text.trim(), ownerCaPin)
    }

    /** The box's name on the home network, from the code its CA signs. */
    fun homeHost(qr: Enrollment.Qr): String = java.net.URI(qr.lan).host
}
