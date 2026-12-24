package com.jbrain.watch

import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64

/** Whether an open of [MainActivity] starts talking at once. The activity is the launcher's, so it is
 * exported, and any app on the watch could open it: a talk that started on every open would be the
 * mic for whoever asked. So only the app's own tile and complication start one, by a marker that only
 * this app knows (a random token made once, kept in its private files) and that rides in their
 * immutable launches, which no other app can read or alter. Any other open shows the screen and waits
 * for the owner's tap. Pure, so JVM-unit-tested. */
object Launch {
    const val EXTRA = "com.jbrain.watch.TALK_NOW"

    /** The complication's own action: without it, its PendingIntent would match the notification's
     * (extras are not part of a PendingIntent's identity), and tapping that would start a talk. */
    const val ACTION = "com.jbrain.watch.TALK"

    /** Which of the tile's buttons opened it: tap to talk, or keep listening. */
    const val MODE = "com.jbrain.watch.MODE"

    fun mode(name: String?): WatchSettings.Mode? = WatchSettings.Mode.entries.firstOrNull { it.name == name }

    fun talkNow(marker: String?, token: String): Boolean =
        marker != null && token.isNotEmpty() && MessageDigest.isEqual(marker.toByteArray(), token.toByteArray())

    fun newToken(random: SecureRandom = SecureRandom()): String =
        Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(32).also(random::nextBytes))
}
