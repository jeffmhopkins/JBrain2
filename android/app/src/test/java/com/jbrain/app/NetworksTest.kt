package com.jbrain.app

import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowNetwork
import org.robolectric.shadows.ShadowNetworkCapabilities

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class NetworksTest {
    private val system = RuntimeEnvironment.getApplication().getSystemService(ConnectivityManager::class.java)
    private var changes = 0

    @Test
    fun `mobile data alone leads nowhere near the box, and one of two home networks is enough`() {
        shadowOf(system).clearAllNetworks()
        shadowOf(system).setDefaultNetworkActive(false)
        shadowOf(system).setNetworkCapabilities(
            system.activeNetwork,
            ShadowNetworkCapabilities.newInstance().also { shadowOf(it).addTransportType(NetworkCapabilities.TRANSPORT_CELLULAR) },
        )
        val networks = Networks(system) { changes += 1 }
        assertNull(networks.lan())
        val nearby = networks.nearby
        val (wifi, dock) = ShadowNetwork.newInstance(7) to ShadowNetwork.newInstance(8)
        nearby.onAvailable(wifi)
        nearby.onAvailable(wifi)
        nearby.onAvailable(dock)
        assertEquals(2, changes)
        nearby.onLost(dock)
        assertNotNull(networks.lan())
        nearby.onLost(wifi)
        assertNull(networks.lan())
        assertEquals(4, changes)
    }
}
