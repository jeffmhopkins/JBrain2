package com.jbrain.boxlink

import java.security.Provider
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket
import org.conscrypt.Conscrypt

/** The TLS the apps' own connections to the box speak: the phone's notification stream and
 * location tracker, the watch's talk, and the search for the box at home. The owner site takes only the hybrid
 * post-quantum key exchange (deploy/proxy-owner-conf.sh), which the WebView offers and the
 * platform's TLS may not, and then Caddy refuses the hello with a single alert. So this is
 * Conscrypt, bundled, offering X25519MLKEM768 first. Off a device (the JVM tests, where its native
 * library won't load) it is the platform's, as before. */
object BoxTls {
    /** Post-quantum only: the owner site refuses anything else, so a fallback could never
     * connect and would only be a downgrade waiting for a box that offered it. */
    val GROUPS = arrayOf("X25519MLKEM768")

    /** Why the bundled TLS didn't load, for the trail: on a phone that means the box refuses
     * every one of these connections again. */
    @Volatile var missing: String? = null
        private set

    private val provider: Provider? by lazy {
        runCatching { if (Conscrypt.isAvailable()) Conscrypt.newProvider() else null }
            .onFailure { missing = it.javaClass.simpleName + ": " + it.message }
            .getOrNull()
            .also { if (it == null && missing == null) missing = "unavailable" }
    }

    /** Whether the app's own connections speak the bundled TLS. */
    val bundled: Boolean get() = provider != null

    fun context(): SSLContext = provider?.let { SSLContext.getInstance("TLS", it) } ?: SSLContext.getInstance("TLS")

    /** Before the handshake: which groups the hello offers. */
    fun offer(socket: SSLSocket): SSLSocket {
        if (provider != null && Conscrypt.isConscrypt(socket)) Conscrypt.setNamedGroups(socket, GROUPS)
        return socket
    }
}
