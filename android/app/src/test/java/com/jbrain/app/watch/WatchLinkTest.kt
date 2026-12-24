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
    fun `the commands name only the watch app`() {
        assertEquals("appops set com.jbrain.app REQUEST_INSTALL_PACKAGES allow", WatchLink.GRANT_INSTALL)
        assertEquals("appops get com.jbrain.app REQUEST_INSTALL_PACKAGES", WatchLink.ASK_INSTALL)
        assertEquals("dumpsys package com.jbrain.app", WatchLink.ASK_VERSION)
    }

    @Test
    fun `reads whether the install right took`() {
        assertTrue(WatchLink.granted("REQUEST_INSTALL_PACKAGES: allow\n"))
        assertTrue(WatchLink.granted("  REQUEST_INSTALL_PACKAGES: allow; time=+1s\n"))
        assertFalse(WatchLink.granted("REQUEST_INSTALL_PACKAGES: default\n"))
        assertFalse(WatchLink.granted("Error: Unknown package: com.jbrain.watch"))
        assertFalse(WatchLink.granted(""))
    }

    @Test
    fun `reads the installed version, or none`() {
        assertEquals(1042, WatchLink.version("Packages:\n  Package [com.jbrain.watch]\n    versionCode=1042 minSdk=37 targetSdk=37\n"))
        assertNull(WatchLink.version("Unable to find package: com.jbrain.watch"))
    }

    @Test
    fun `knows a build signed elsewhere`() {
        assertTrue(WatchLink.otherSigner("Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: Package com.jbrain.watch signatures do not match]"))
        assertFalse(WatchLink.otherSigner("Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]"))
        assertFalse(WatchLink.otherSigner(null))
    }

    @Test
    fun `hands the watch its code through its own provider, not the command line`() {
        // HandoverDrop in android/watch answers this authority and takes only the qr path.
        assertEquals("content write --uri content://com.jbrain.watch.handover/qr", WatchLink.HAND_OVER)
        assertEquals("am start -n com.jbrain.app/com.jbrain.watch.MainActivity", WatchLink.OPEN_WATCH_APP)
    }

    @Test
    fun `connects only where the owner typed or the pairing proved the watch is`() {
        val watch = WatchLink.Endpoint("192.168.1.20", 41000)
        val other = WatchLink.Endpoint("192.168.1.66", 5555)
        val found = mapOf(watch.host to watch, other.host to other)
        // Seen on the Wi-Fi is not paired: nothing to dial until one of the two is known.
        assertNull(WatchLink.connectTo(null, null, found))
        assertEquals(watch, WatchLink.connectTo(null, watch.host, found))
        assertNull(WatchLink.connectTo(null, "192.168.1.21", found))
        // The owner's own typing wins over whatever the Wi-Fi says.
        val typed = WatchLink.Endpoint("192.168.1.20", 37155)
        assertEquals(typed, WatchLink.connectTo(typed, watch.host, found))
        assertEquals(typed, WatchLink.connectTo(typed, null, emptyMap()))
    }

    @Test
    fun `wipes only the watch app before a new pairing`() {
        assertEquals("pm clear com.jbrain.app", WatchLink.CLEAR)
        assertEquals("pm uninstall com.jbrain.watch", WatchLink.REMOVE_OLD)
    }

    @Test
    fun `tells a watch from another device by its characteristics`() {
        assertTrue(WatchLink.isWatch("nosdcard,watch\n"))
        assertFalse(WatchLink.isWatch("tablet"))
        assertFalse(WatchLink.isWatch("smartwatchish"))
        assertFalse(WatchLink.isWatch(""))
    }
}
