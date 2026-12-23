package com.jbrain.app

import java.net.URI

/** Decides which URLs the authenticated dashboard WebView may navigate to. Only
 * the dashboard's own origin is allowed; an off-origin link (an injected anchor, a
 * redirect, a tapped external URL) must never drive the member's signed-in WebView
 * somewhere else, where its session cookie could be misused. Pure (java.net only),
 * so it is unit-tested on the JVM. */
object NavigationPolicy {
    /** True iff [target] shares the dashboard base's origin (scheme + host + port). */
    fun sameOrigin(base: String, target: String): Boolean {
        val b = origin(base) ?: return false
        val t = origin(target) ?: return false
        return b == t
    }

    /** The origin of GrowBot's creature for a link the box page asked the app to open, or null.
     * Only the creature's away name (`growbot.<base>`, a public certificate) and only its one-time
     * `/open` link: the page asks, but the app holds to what a creature link looks like, since
     * this is the one stranger it will let take the page's place. */
    fun creatureOrigin(url: String): String? {
        val u = try {
            URI(url)
        } catch (e: Exception) {
            return null
        }
        val host = u.host?.lowercase() ?: return null
        val fine = u.scheme == "https" && u.rawUserInfo == null && u.port in setOf(-1, 443) &&
            host.startsWith("growbot.") && host.length > "growbot.".length && u.path == "/open"
        return if (fine) "https://$host" else null
    }

    private fun origin(url: String): String? {
        return try {
            val u = URI(url)
            val scheme = u.scheme?.lowercase() ?: return null
            val host = u.host?.lowercase() ?: return null
            val port = if (u.port == -1) defaultPort(scheme) else u.port
            "$scheme://$host:$port"
        } catch (e: Exception) {
            null
        }
    }

    private fun defaultPort(scheme: String): Int = if (scheme == "http") 80 else 443
}
