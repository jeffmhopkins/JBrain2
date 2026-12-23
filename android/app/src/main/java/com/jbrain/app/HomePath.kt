package com.jbrain.app

import java.io.IOException
import java.net.Inet6Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket

/** Finds the box on the home network: over IPv4 first, by its name or at the [address] it gave,
 * then over IPv6, then at the address that last worked. IPv4 because the box's container network
 * relays IPv6 and so hides which phone is calling, and the box then refuses what it allows only
 * from home. Another machine at one of these addresses fails the WebView's handshake, since only
 * the box holds a certificate from the owner CA. */
class HomePath(
    private val name: () -> String?,
    private val port: Int = PORT,
    private val address: () -> String? = { null },
    private val last: () -> String? = { null },
    private val remember: (String) -> Unit = {},
) {
    /** Where to try, in order. Names resolve here, on the proxy's own thread. */
    internal fun candidates(): List<InetAddress> {
        fun find(host: String?): List<InetAddress> = try {
            host?.let { InetAddress.getAllByName(it).toList() }.orEmpty()
        } catch (_: IOException) {
            emptyList()
        }
        val (over6, over4) = find(name()).partition { it is Inet6Address }
        return (over4 + find(address()) + over6 + find(last())).distinct()
    }

    fun dial(): Socket {
        var failure: IOException? = null
        for (found in candidates()) {
            // A new socket each time: one that failed to connect cannot try again.
            val socket = Socket()
            try {
                socket.connect(InetSocketAddress(found, port), CONNECT_MS)
                socket.tcpNoDelay = true
                found.hostAddress?.takeIf { it != last() }?.let(remember)
                return socket
            } catch (e: IOException) {
                socket.close()
                failure = e
            }
        }
        throw failure ?: IOException("no box to dial")
    }

    companion object {
        const val PORT = 8443
        private const val CONNECT_MS = 3_000
        private val IPV4 = Regex("""\d{1,3}(\.\d{1,3}){3}""")

        /** An IPv4 address of a home network, spelled out: never a name to look up. */
        fun isHomeAddress(text: String): Boolean =
            IPV4.matches(text) && runCatching { InetAddress.getByName(text).isSiteLocalAddress }.getOrDefault(false)
    }
}
