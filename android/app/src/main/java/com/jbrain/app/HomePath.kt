package com.jbrain.app

import java.io.IOException
import java.net.Inet6Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.CompletableFuture
import java.util.concurrent.Executor

/** A network to look for the box on: how names resolve there, and a socket that goes out over it. */
class Lan(val resolve: (String) -> List<InetAddress>, val socket: () -> Socket) {
    companion object {
        /** Whatever network Android would use by itself. */
        val DEFAULT = Lan({ InetAddress.getAllByName(it).toList() }, ::Socket)
    }
}

/** What a machine at one of the box's addresses showed of itself. */
enum class Proof { BOX, MAYBE, STRANGER }

/** Finds the box on the home network: over IPv4 first, by its name or at the [address] it gave,
 * then over IPv6, then at the address that last worked. IPv4 because the box's container network
 * relays IPv6 and so hides which phone is calling, and the box then refuses what it allows only
 * from home. */
class HomePath(
    private val name: () -> String?,
    private val port: Int = PORT,
    private val address: () -> String? = { null },
    private val last: () -> String? = { null },
    private val remember: (String) -> Unit = {},
) {
    private fun find(lan: Lan, host: String?): List<InetAddress> = try {
        host?.let(lan.resolve).orEmpty()
    } catch (_: Exception) {
        emptyList()
    }

    /** Where to try, in order. Names resolve here, on the caller's own thread. */
    internal fun candidates(lan: Lan = Lan.DEFAULT): List<InetAddress> {
        val (over6, over4) = find(lan, name()).partition { it is Inet6Address }
        return (over4 + find(lan, address()) + over6 + find(lan, last())).distinct()
    }

    class Found(val at: InetAddress, val sure: Boolean)

    /** Where the box gives [proof] of itself, or null. On someone else's network these addresses may
     * be another machine's. The one the box gave is tried beside its name, which can take seconds to
     * look up where nothing answers to it. */
    fun search(lan: Lan, on: Executor, proof: (Socket) -> Proof): Found? {
        fun prove(at: InetAddress): Found? =
            try {
                when (dial(lan, at).use(proof)) {
                    Proof.BOX -> Found(at, sure = true)
                    Proof.MAYBE -> Found(at, sure = false)
                    Proof.STRANGER -> null
                }
            } catch (_: Exception) {
                null
            }

        // Past one that only might be the box, to where the box itself may be.
        fun first(where: () -> List<InetAddress>): Found? {
            var maybe: Found? = null
            for (at in where()) {
                val found = prove(at) ?: continue
                if (found.sure) return found
                maybe = maybe ?: found
            }
            return maybe
        }
        val known = CompletableFuture.supplyAsync({ first { find(lan, address()) } }, on)
        val named = CompletableFuture.supplyAsync({ first { candidates(lan) } }, on)
        val best = CompletableFuture<Found?>()
        for (one in listOf(known, named)) one.whenComplete { found, _ -> if (found?.sure == true) best.complete(found) }
        CompletableFuture.allOf(known, named).whenComplete { _, _ ->
            best.complete(listOfNotNull(known.getNow(null), named.getNow(null)).maxByOrNull(Found::sure))
        }
        return best.join()?.also { if (it.sure) note(it.at) }
    }

    fun dial(lan: Lan, at: InetAddress): Socket {
        val socket = lan.socket()
        try {
            socket.connect(InetSocketAddress(at, port), CONNECT_MS)
            socket.tcpNoDelay = true
            return socket
        } catch (e: IOException) {
            socket.close()
            throw e
        }
    }

    /** The first address that answers at all. Another machine there fails the caller's handshake,
     * since only the box holds a certificate from the owner CA. */
    fun dial(lan: Lan = Lan.DEFAULT): Socket {
        var failure: IOException? = null
        for (at in candidates(lan)) {
            try {
                return dial(lan, at).also { note(at) }
            } catch (e: IOException) {
                failure = e
            }
        }
        throw failure ?: IOException("no box to dial")
    }

    private fun note(at: InetAddress) {
        at.hostAddress?.takeIf { it != last() }?.let(remember)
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
