package com.jbrain.app

import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest

/** Which network the box could be on. Wi-Fi or a cable, even one Android has turned away from
 * because its internet is down: the box is still there. [changed] when the phone moves. */
class Networks(private val system: ConnectivityManager, private val changed: () -> Unit) {
    // Read once here, so that the callbacks' first round, which repeats it, is no change.
    @Suppress("DEPRECATION")
    @Volatile private var near: Network? = system.allNetworks.firstOrNull(::isNear)
    @Volatile private var active: Network? = system.activeNetwork

    private val nearby = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            if (network == near) return
            near = network
            changed()
        }

        override fun onLost(network: Network) {
            if (network != near) return
            near = null
            changed()
        }
    }

    private val default = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            if (network == active) return
            active = network
            changed()
        }
    }

    init {
        val request = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .addTransportType(NetworkCapabilities.TRANSPORT_ETHERNET)
            .build()
        system.registerNetworkCallback(request, nearby)
        system.registerDefaultNetworkCallback(default)
    }

    private fun isNear(network: Network): Boolean = system.getNetworkCapabilities(network)?.run {
        !hasTransport(NetworkCapabilities.TRANSPORT_VPN) &&
            (hasTransport(NetworkCapabilities.TRANSPORT_WIFI) || hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET))
    } == true

    /** Null on mobile data alone, which never leads to the box's home address. */
    fun lan(): Lan? {
        near?.let { return Lan({ host -> it.getAllByName(host).toList() }, it.socketFactory::createSocket) }
        val now = system.getNetworkCapabilities(system.activeNetwork)
        // A VPN may lead home.
        return Lan.DEFAULT.takeIf { now?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true }
    }
}
