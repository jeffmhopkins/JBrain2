package com.jbrain.app.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WatchLinkTest {
    @Test
    fun `reads the address the watch prints, IPv4 or IPv6`() {
        assertEquals(WatchLink.Endpoint("192.168.1.20", 37155), WatchLink.parse(" 192.168.1.20:37155 "))
        assertEquals(WatchLink.Endpoint("fe80::1", 5555), WatchLink.parse("[fe80::1]:5555"))
        assertEquals("[fe80::1]:5555", WatchLink.Endpoint("fe80::1", 5555).toString())
    }

    @Test
    fun `refuses what is not an address`() {
        listOf("", "192.168.1.20", "192.168.1.20:", ":5555", "host:0", "host:70000", "fe80::1:5555", "a b:1", "a/b:1")
            .forEach { assertNull(it, WatchLink.parse(it)) }
    }

    @Test
    fun `the pairing code is six digits`() {
        assertTrue(WatchLink.validCode("123456"))
        assertTrue(WatchLink.validCode(" 012345 "))
        assertFalse(WatchLink.validCode("12345"))
        assertFalse(WatchLink.validCode("12345a"))
    }

    @Test
    fun `the commands name only the watch test build`() {
        assertEquals("appops set com.jbrain.watchspike REQUEST_INSTALL_PACKAGES allow", WatchLink.GRANT_INSTALL)
        assertEquals("run-as com.jbrain.watchspike cat files/results.txt", WatchLink.READ_RESULTS)
    }

    @Test
    fun `results keep plain keys and drop the rest`() {
        val text = "build=2\nself_update=ok\nwifi_ms=1840\nrun-as: package not debuggable\nBAD KEY=x\n"
        assertEquals(mapOf("build" to "2", "self_update" to "ok", "wifi_ms" to "1840"), WatchLink.results(text))
    }

    @Test
    fun `hands the watch its code through its own provider, not the command line`() {
        // HandoverDrop in android/watch answers this authority and takes only the qr path.
        assertEquals("content write --uri content://com.jbrain.watch.handover/qr", WatchLink.HAND_OVER)
        assertEquals("am start -n com.jbrain.watch/.MainActivity", WatchLink.OPEN_WATCH_APP)
    }
}
