package com.jbrain.app

import java.io.IOException
import java.net.Inet6Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket

/** Finds the box on the home network: by its name first, then at the address that last worked,
 * which is what is left when a router drops `.local` lookups. Another machine at that address
 * fails the WebView's handshake, since only the box holds a certificate from the owner CA. */
class HomePath(
    private val name: () -> String?,
    private val port: Int = PORT,
    private val last: () -> String? = { null },
    private val remember: (String) -> Unit = {},
) {
    fun dial(): Socket {
        var failure: IOException? = null
        for (host in listOfNotNull(name(), last()).distinct()) {
            // Resolves here, on the proxy's own thread. IPv4 first: a home network's IPv6 addresses
            // for a name are often ones this phone has no route to.
            val found = try {
                InetAddress.getAllByName(host).sortedBy { it is Inet6Address }
            } catch (e: IOException) {
                failure = e
                continue
            }
            for (address in found) {
                // A new socket each time: one that failed to connect cannot try again.
                val socket = Socket()
                try {
                    socket.connect(InetSocketAddress(address, port), CONNECT_MS)
                    socket.tcpNoDelay = true
                    address.hostAddress?.takeIf { it != last() }?.let(remember)
                    return socket
                } catch (e: IOException) {
                    socket.close()
                    failure = e
                }
            }
        }
        throw failure ?: IOException("no box to dial")
    }

    companion object {
        const val PORT = 8443
        private const val CONNECT_MS = 3_000
    }
}
