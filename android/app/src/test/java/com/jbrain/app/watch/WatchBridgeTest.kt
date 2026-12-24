package com.jbrain.app.watch

import com.jbrain.app.watch.AddWatch.Fix
import com.jbrain.app.watch.WatchSteps.Outcome
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WatchBridgeTest {
    private class Fake : WatchSteps {
        var looked = 0
        var wirelessSaw: Pair<WatchLink.Endpoint?, String?>? = null
        var wireless: Outcome<String?> = Outcome.Ok(null)
        var pair: Outcome<String> = Outcome.Ok("192.168.1.20")
        var pairSaw: Pair<String, WatchLink.Endpoint?>? = null
        var connectSaw: Pair<WatchLink.Endpoint?, String?>? = null
        var at: WatchLink.Endpoint? = WatchLink.Endpoint("192.168.1.20", 40000)
        var installAdding: Boolean? = null
        var install: Outcome<Boolean> = Outcome.Ok(true)
        var handedOver: String? = null
        var handOver: Outcome<Unit> = Outcome.Ok(Unit)

        override fun look() {
            looked++
        }
        override fun stop() = Unit
        override fun hasLocalNetwork() = true
        override fun wireless(typed: WatchLink.Endpoint?, pinned: String?): Outcome<String?> {
            wirelessSaw = typed to pinned
            return wireless
        }
        override fun connect(typed: WatchLink.Endpoint?, pinned: String?): WatchLink.Endpoint? {
            connectSaw = typed to pinned
            return at
        }
        override fun notFound(typed: WatchLink.Endpoint?, pinned: String?) = if (pinned == null && typed == null) Fix.NOT_PAIRED else Fix.WATCH_NOT_FOUND
        override fun pair(code: String, typed: WatchLink.Endpoint?): Outcome<String> {
            pairSaw = code to typed
            return pair
        }
        override fun install(at: WatchLink.Endpoint, adding: Boolean, progress: WatchSteps.Progress): Outcome<Boolean> {
            installAdding = adding
            progress.at(false, 25)
            progress.at(true, 60)
            return install
        }
        override fun handOver(at: WatchLink.Endpoint, qr: String): Outcome<Unit> {
            handedOver = qr
            return handOver
        }
    }

    private class Kept(override var host: String? = null) : WatchBridge.Pins

    private val fake = Fake()
    private val pins = Kept()
    private val bridge = WatchBridge(fake, pins)

    private fun call(name: String, args: JSONObject = JSONObject(), heard: MutableList<JSONObject> = mutableListOf()) =
        bridge.handle(name, args) { heard += it }

    @Test
    fun `finding the pinned watch still knowing this phone skips pairing`() {
        pins.host = "192.168.1.20"
        fake.wireless = Outcome.Ok("192.168.1.20")
        val answer = call("watch.find")
        assertTrue(answer.getBoolean("ok"))
        assertTrue(answer.getBoolean("paired"))
        assertEquals(1, fake.looked)
    }

    @Test
    fun `a device that answers but was never paired is not taken for the watch`() {
        fake.wireless = Outcome.Ok("192.168.1.66")
        assertFalse(call("watch.find", JSONObject().put("address", "192.168.1.66:5555")).getBoolean("paired"))
        assertNull(pins.host)
        pins.host = "192.168.1.20"
        assertFalse(call("watch.find", JSONObject().put("address", "192.168.1.66:5555")).getBoolean("paired"))
        assertEquals("192.168.1.20", pins.host)
    }

    @Test
    fun `a typed address reaches only the pinned watch`() {
        pins.host = "192.168.1.20"
        call("watch.handOver", JSONObject().put("qr", "jbrain:code").put("address", "192.168.1.66:5555"))
        assertEquals(null to "192.168.1.20", fake.connectSaw)
        call("watch.install", JSONObject().put("address", "192.168.1.20:5555"))
        assertEquals(WatchLink.Endpoint("192.168.1.20", 5555) to "192.168.1.20", fake.connectSaw)
        fake.at = null
        assertEquals("WATCH_NOT_FOUND", call("watch.reach").getString("fix"))
    }

    @Test
    fun `finding asks only the pinned watch, or the address typed`() {
        pins.host = "192.168.1.30"
        call("watch.find", JSONObject().put("address", "192.168.1.40:5555"))
        assertEquals(WatchLink.Endpoint("192.168.1.40", 5555) to "192.168.1.30", fake.wirelessSaw)
        call("watch.find", JSONObject().put("address", "not an address"))
        assertEquals(null to "192.168.1.30", fake.wirelessSaw)
    }

    @Test
    fun `a watch to be paired leaves the pin as it was`() {
        pins.host = "192.168.1.30"
        val answer = call("watch.find")
        assertFalse(answer.getBoolean("paired"))
        assertEquals("192.168.1.30", pins.host)
    }

    @Test
    fun `a failed step names its fix`() {
        fake.wireless = Outcome.Failed(Fix.NOT_ON_WIFI)
        val answer = call("watch.find")
        assertFalse(answer.getBoolean("ok"))
        assertEquals("NOT_ON_WIFI", answer.getString("fix"))
    }

    @Test
    fun `pairing pins the host it proved`() {
        val answer = call("watch.pair", JSONObject().put("code", "123456").put("pairing", "192.168.1.20:41000"))
        assertTrue(answer.getBoolean("ok"))
        assertEquals("123456" to WatchLink.Endpoint("192.168.1.20", 41000), fake.pairSaw)
        assertEquals("192.168.1.20", pins.host)
    }

    @Test
    fun `a failed pairing keeps the old pin`() {
        pins.host = "192.168.1.30"
        fake.pair = Outcome.Failed(Fix.PAIR_FAILED)
        assertEquals("PAIR_FAILED", call("watch.pair", JSONObject().put("code", "123456")).getString("fix"))
        assertEquals("192.168.1.30", pins.host)
    }

    @Test
    fun `install reports its way along and whether the watch updates itself`() {
        pins.host = "192.168.1.20"
        val heard = mutableListOf<JSONObject>()
        val answer = call("watch.install", JSONObject().put("adding", false), heard)
        assertTrue(answer.getBoolean("selfUpdate"))
        assertEquals(false, fake.installAdding)
        assertEquals(listOf(false to 25, true to 60), heard.map { it.getBoolean("putting") to it.getInt("percent") })
        assertEquals(null to "192.168.1.20", fake.connectSaw)
    }

    @Test
    fun `install with nowhere to connect says why`() {
        fake.at = null
        assertEquals("NOT_PAIRED", call("watch.install").getString("fix"))
        assertNull(fake.installAdding)
    }

    @Test
    fun `an install the watch refused carries its words`() {
        fake.install = Outcome.Failed(Fix.INSTALL_FAILED, "INSTALL_FAILED_INSUFFICIENT_STORAGE")
        val answer = call("watch.install")
        assertEquals("INSTALL_FAILED", answer.getString("fix"))
        assertEquals("INSTALL_FAILED_INSUFFICIENT_STORAGE", answer.getString("detail"))
        assertEquals(true, fake.installAdding)
    }

    @Test
    fun `hands over only a code of the box's size`() {
        assertEquals("NO_CODE", call("watch.handOver").getString("fix"))
        assertEquals("NO_CODE", call("watch.handOver", JSONObject().put("qr", "x".repeat(8 * 1024 + 1))).getString("fix"))
        assertNull(fake.handedOver)
        assertTrue(call("watch.handOver", JSONObject().put("qr", "jbrain:code")).getBoolean("ok"))
        assertEquals("jbrain:code", fake.handedOver)
    }

    @Test
    fun `a call it does not have is answered, not dropped`() {
        val answer = call("watch.shell", JSONObject().put("command", "rm -rf /"))
        assertFalse(answer.getBoolean("ok"))
        assertEquals(WatchBridge.UNKNOWN, answer.getString("fix"))
    }
}
