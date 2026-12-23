package com.jbrain.watch

import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.SystemClock
import com.jbrain.boxlink.Lan

/** The watch's networks for a talk. A watch near its phone sends everything over the phone's
 * Bluetooth unless an app asks for Wi-Fi, which is not instant and joins only a saved network
 * (developer.android.com/training/wearables/data/network-access). So a talk asks for Wi-Fi at the
 * tap and keeps asking until it ends, and meanwhile goes by whatever is up. Each line is bound to the
 * network it is meant for, since the watch's default may still be the phone's. [changed] when Wi-Fi
 * comes or goes, for the road to look again. */
class WatchNet(private val system: ConnectivityManager, private val changed: () -> Unit) {
    @Volatile private var wifi: Network? = null
    private var asking: ConnectivityManager.NetworkCallback? = null

    /** When this talk first asked, on the elapsed clock. */
    @Volatile var askedAt = 0L
        private set

    val wifiUp: Boolean get() = wifi != null

    @Synchronized
    fun ask() {
        // A new talk may come while the last one's request is still open: its wait starts now.
        askedAt = SystemClock.elapsedRealtime()
        if (asking != null) return
        val request = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .build()
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                wifi = network
                changed()
            }

            override fun onLost(network: Network) {
                if (wifi == network) {
                    wifi = null
                    changed()
                }
            }
        }
        asking = callback
        system.requestNetwork(request, callback)
    }

    /** The end of a talk: Wi-Fi costs the battery more than Bluetooth, so it is let go at once. */
    @Synchronized
    fun release() {
        asking?.let { runCatching { system.unregisterNetworkCallback(it) } }
        asking = null
        wifi = null
    }

    /** Waits up to [ms] for the Wi-Fi asked for: joining the box works only on home Wi-Fi. */
    fun awaitWifi(ms: Long): Network? {
        ask()
        val deadline = SystemClock.elapsedRealtime() + ms
        while (SystemClock.elapsedRealtime() < deadline) {
            wifi?.let { return it }
            Thread.sleep(200)
        }
        return wifi
    }

    /** The network the box could be on at home: the Wi-Fi, once it is up. Null until then, which
     * sends the road through the tunnel. */
    fun lan(): Lan? = wifi?.let(::over)

    /** The tunnel goes over the Wi-Fi when there is one, and over the phone's Bluetooth otherwise. */
    fun tunnelLan(): Lan = lan() ?: Lan.DEFAULT

    companion object {
        fun over(network: Network) = Lan({ host -> network.getAllByName(host).toList() }, network.socketFactory::createSocket)
    }
}
