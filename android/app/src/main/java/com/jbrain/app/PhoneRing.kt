package com.jbrain.app

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothStatusCodes
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.os.Build
import android.os.ParcelUuid
import com.jbrain.boxlink.Http
import org.json.JSONArray
import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.Semaphore
import java.util.concurrent.TimeUnit
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** Rings one of the owner's Tiles from the phone, for a Tile too far from the box
 * (TILE_TRACKERS_PLAN.md T4). The same TOA/MEP handshake as the box's own ringer
 * (supervisor/ble_ring.py), over Android's GATT; the phone holds no Tile key. It sends what it
 * hears to the box, which names the Tile's current address (`/tiles/find`), and the box keys
 * the one channel the phone opens (`/tiles/channel-key`), a key worthless once the link closes.
 * After tile-ble-ha's TileRinger (MIT, github.com/jose1711/tile-ble-ha).
 *
 * Blocking: run it off the main thread. [step] hears short progress lines. */
class PhoneRing(
    private val context: Context,
    private val tileId: String,
    private val call: (String, String, String?) -> Http.Answer,
    private val step: (String) -> Unit,
) {
    class RingError(message: String) : Exception(message)

    private class Frame(val prefix: Int, val data: ByteArray)

    private var gatt: BluetoothGatt? = null
    private var command: BluetoothGattCharacteristic? = null
    private val linked = Semaphore(0)
    private val done = Semaphore(0)
    private val mtu = Semaphore(0)
    @Volatile private var gone = false
    private val frames = LinkedBlockingQueue<Frame>()

    // The box's own randA and token for this ring, from /tiles/find (backend phone_ring.py):
    // were they the phone's, the key route could be steered to sign anything.
    private var randA = ByteArray(0)
    private var token = ByteArray(0)
    @Volatile private var channel: Int? = null
    private var key = ByteArray(0)
    private var nonce = 0L
    private var features = ByteArray(0)
    @Volatile private var diagnosticsDone = false

    /** The Tile's name, once rung. */
    fun ring(): String {
        val (device, name) = find()
        try {
            connect(device)
            authenticate()
            val payload = VOLUME_HIGH + if (supported("TSD")) byteArrayOf(RING_SECONDS.toByte()) else ByteArray(0)
            cid(CMD_SONG, byteArrayOf(2) + payload, wait = RSP_SONG)
            step("ringing")
            // Held while it plays: some Tiles stop when the phone goes.
            settle(RING_SECONDS * 1000L + 1000)
            return name
        } finally {
            close()
        }
    }

    // ---- Finding it ---------------------------------------------------------------------

    @SuppressLint("MissingPermission")
    private fun find(): Pair<BluetoothDevice, String> {
        val scanner = context.getSystemService(BluetoothManager::class.java)?.adapter
            ?.takeIf { it.isEnabled }?.bluetoothLeScanner ?: throw RingError("Bluetooth is off")
        val heard = LinkedHashMap<String, ScanResult>()
        val failed = java.util.concurrent.atomic.AtomicInteger(0)
        val feed = ParcelUuid.fromString(TileHearing.FEED)
        val callback = object : ScanCallback() {
            override fun onScanResult(type: Int, result: ScanResult) {
                val data = result.scanRecord?.getServiceData(feed) ?: return
                if (data.size > MAX_SERVICE_DATA) return
                synchronized(heard) { heard[result.device.address] = result }
            }

            override fun onScanFailed(errorCode: Int) {
                failed.set(errorCode)
            }
        }
        val filter = ScanFilter.Builder().setServiceData(feed, ByteArray(0), ByteArray(0)).build()
        val settings = ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build()
        step("looking for it")
        scanner.startScan(listOf(filter), settings, callback)
        try {
            val end = System.currentTimeMillis() + FIND_MS
            var asked = 0
            while (System.currentTimeMillis() < end) {
                Thread.sleep(FIND_ASK_MS)
                failed.get().takeIf { it != 0 }?.let { throw RingError("Android wouldn't start a Bluetooth scan (error $it)") }
                val seen = synchronized(heard) { heard.values.toList() }
                // Only what's new since the box last said no is worth another round trip.
                if (seen.size == asked) continue
                asked = seen.size
                val batch = JSONArray()
                seen.sortedByDescending { it.rssi }.take(MAX_FIND).forEach {
                    batch.put(
                        JSONObject()
                            .put("address", it.device.address)
                            .put("service_data", hex(it.scanRecord?.getServiceData(feed) ?: ByteArray(0)))
                            .put("rssi", it.rssi),
                    )
                }
                val answer = call("POST", FIND, JSONObject().put("tile_id", tileId).put("heard", batch).toString())
                when (answer.status) {
                    200 -> {
                        val o = JSONObject(answer.body)
                        randA = unhex(o.getString("rand_a"))
                        token = unhex(o.getString("local_token"))
                        if (randA.size != 14 || token.size != 4) throw RingError("the box sent a bad challenge")
                        val address = o.getString("address")
                        // The scan's own device keeps the Tile's random address type.
                        val device = seen.firstOrNull { it.device.address.equals(address, ignoreCase = true) }?.device
                            ?: throw RingError("the box named a Tile this phone didn't hear")
                        return device to o.optString("name")
                    }
                    404 -> Unit
                    429 -> throw RingError("the box says too many rings; try again later")
                    else -> throw RingError("the box answered ${answer.status}")
                }
            }
        } finally {
            runCatching { scanner.stopScan(callback) }
        }
        // Android drops scan results without location leave and with location off.
        throw RingError("this phone can't hear it (is location on?)")
    }

    // ---- GATT ---------------------------------------------------------------------------

    private val gattCallback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                linked.release()
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                gone = true
                linked.release()
                done.release()
                frames.offer(Frame(-1, ByteArray(0)))
            }
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) = finished(status)
        override fun onDescriptorWrite(g: BluetoothGatt, d: BluetoothGattDescriptor, status: Int) = finished(status)
        override fun onCharacteristicWrite(g: BluetoothGatt, c: BluetoothGattCharacteristic, status: Int) = finished(status)
        override fun onMtuChanged(g: BluetoothGatt, mtu: Int, status: Int) = this@PhoneRing.mtu.release()

        @Deprecated("Before API 33")
        @Suppress("DEPRECATION")
        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic) =
            onNote(c.value ?: ByteArray(0))

        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic, value: ByteArray) =
            onNote(value)
    }

    @Volatile private var status = BluetoothGatt.GATT_SUCCESS

    private fun finished(s: Int) {
        status = s
        done.release()
    }

    private fun onNote(raw: ByteArray) {
        parse(raw, token, channel)?.let { (prefix, data) -> frames.offer(Frame(prefix, data)) }
    }

    private fun await(sem: Semaphore, ms: Long, what: String) {
        if (!sem.tryAcquire(ms, TimeUnit.MILLISECONDS)) throw RingError("no answer while $what")
        if (gone) throw RingError("the Tile hung up while $what")
        if (sem === done && status != BluetoothGatt.GATT_SUCCESS) throw RingError("the Tile refused $what (GATT $status)")
    }

    @SuppressLint("MissingPermission")
    private fun connect(device: BluetoothDevice) {
        step("connecting")
        gatt = device.connectGatt(context, false, gattCallback, BluetoothDevice.TRANSPORT_LE)
        // A Tile at rest is connectable only now and then (the box's own lesson, 2026-12-28).
        await(linked, CONNECT_MS, "connecting")
        val g = gatt ?: throw RingError("no link")
        if (g.requestMtu(64)) mtu.tryAcquire(3, TimeUnit.SECONDS)
        if (!g.discoverServices()) throw RingError("couldn't list the Tile's services")
        await(done, 15_000, "listing its services")
        val service = g.getService(FEED) ?: throw RingError("not a Tile service")
        command = service.getCharacteristic(MEP_COMMAND) ?: throw RingError("no Tile command")
        val response = service.getCharacteristic(MEP_RESPONSE) ?: throw RingError("no Tile response")
        g.setCharacteristicNotification(response, true)
        val cccd = response.getDescriptor(CCCD) ?: throw RingError("no Tile notifications")
        // As the box does: indications when the Tile offers only those.
        val notify = response.properties and BluetoothGattCharacteristic.PROPERTY_NOTIFY != 0
        val enable = if (notify) {
            BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
        } else {
            BluetoothGattDescriptor.ENABLE_INDICATION_VALUE
        }
        val asked = if (Build.VERSION.SDK_INT >= 33) {
            g.writeDescriptor(cccd, enable) == BluetoothStatusCodes.SUCCESS
        } else {
            @Suppress("DEPRECATION")
            cccd.value = enable
            @Suppress("DEPRECATION")
            g.writeDescriptor(cccd)
        }
        if (!asked) throw RingError("couldn't turn on the Tile's notifications")
        await(done, 5_000, "turning on notifications")
    }

    @SuppressLint("MissingPermission")
    private fun write(frame: ByteArray) {
        val g = gatt ?: throw RingError("no link")
        val c = command ?: throw RingError("no link")
        val type = BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
        val ok = if (Build.VERSION.SDK_INT >= 33) {
            g.writeCharacteristic(c, frame, type) == BluetoothStatusCodes.SUCCESS
        } else {
            @Suppress("DEPRECATION")
            c.writeType = type
            @Suppress("DEPRECATION")
            c.value = frame
            @Suppress("DEPRECATION")
            g.writeCharacteristic(c)
        }
        if (!ok) throw RingError("a write to the Tile failed")
        await(done, 5_000, "writing")
    }

    @SuppressLint("MissingPermission")
    private fun close() {
        runCatching { gatt?.disconnect() }
        runCatching { gatt?.close() }
        gatt = null
    }

    // ---- TOA ----------------------------------------------------------------------------

    private fun wait(prefix: Int, ms: Long = 10_000): ByteArray {
        val end = System.currentTimeMillis() + ms
        while (true) {
            val left = end - System.currentTimeMillis()
            if (left <= 0) throw RingError("the Tile didn't answer (TOA $prefix)")
            val f = frames.poll(left, TimeUnit.MILLISECONDS) ?: continue
            if (f.prefix == -1) throw RingError("the Tile hung up")
            if (f.prefix == prefix) return f.data
            unsolicited(f)
        }
    }

    /** Answers the Tile's own messages for [ms], or until [until] holds. */
    private fun settle(ms: Long, until: () -> Boolean = { false }) {
        val end = System.currentTimeMillis() + ms
        while (!until()) {
            val left = end - System.currentTimeMillis()
            if (left <= 0) return
            val f = frames.poll(left, TimeUnit.MILLISECONDS) ?: continue
            if (f.prefix == -1) return
            unsolicited(f)
        }
    }

    private fun unsolicited(f: Frame) {
        val first = f.data.firstOrNull()?.toInt()
        if (f.prefix == RSP_TDG && first == 1) {
            diagnosticsDone = true
        } else if (f.prefix == RSP_TKA && first == 3) {
            cid(CMD_TKA, byteArrayOf(3)) // the Tile's keep-alive check
        }
    }

    private fun preAuth(prefix: Int, data: ByteArray, wait: Int): ByteArray {
        write(byteArrayOf(0) + token + byteArrayOf(prefix.toByte()) + data)
        return wait(wait)
    }

    private fun cid(prefix: Int, data: ByteArray, wait: Int? = null, ms: Long = 10_000): ByteArray {
        val ch = channel ?: throw RingError("no channel open")
        nonce += 1
        write(cidFrame(prefix, data, ch, nonce, key))
        return if (wait != null) wait(wait, ms) else ByteArray(0)
    }

    private fun tolerant(prefix: Int, data: ByteArray, wait: Int, ms: Long) {
        // Asked by the Tile app on the way in, but only the ring's own answer matters here.
        try {
            cid(prefix, data, wait, ms)
        } catch (_: RingError) {
            if (gone) throw RingError("the Tile hung up")
        }
    }

    private fun authenticate() {
        step("signing in to it")
        val avail = preAuth(CMD_TDI, byteArrayOf(1), RSP_TDI).firstOrNull()?.toInt() ?: 0
        for ((bit, req) in TDI_FIELDS) if (avail and (1 shl bit) != 0) preAuth(CMD_TDI, byteArrayOf(req.toByte()), RSP_TDI)
        preAuth(CMD_AUTH, randA, RSP_AUTH)
        val opened = preAuth(CMD_OPEN_CHANNEL, randA, RSP_OPEN_CHANNEL)
        if (opened.isEmpty()) throw RingError("the Tile opened no channel")
        val prefix = opened[0].toInt() and 0xFF
        val data = opened.copyOfRange(1, opened.size)
        key = channelKey(prefix, data)
        channel = prefix
        val ready = cid(CMD_READY_ACK, byteArrayOf(19), wait = RSP_READY)
        features = readyFeatures(ready)
        when {
            supported("TFC") -> cid(CMD_TFC, byteArrayOf(1))
            supported("TDG") -> cid(CMD_TDG, byteArrayOf(1))
            else -> throw RingError("the Tile offers no handshake this app knows")
        }
        // The Tile sends its diagnostics in chunks; the last one ends the handshake.
        settle(10_000) { diagnosticsDone }
        if (supported("PPM")) cid(CMD_PPM, ByteArray(0))
        if (supported("ADV_INT")) tolerant(CMD_ADV_INT, byteArrayOf(2), RSP_ADV_INT, 10_000)
        if (supported("TCU")) tolerant(CMD_TCU, byteArrayOf(3) + TCU_LOW_DUTY, RSP_TCU, 15_000)
        if (supported("TIME")) cid(CMD_TIME, byteArrayOf(3) + longLe(System.currentTimeMillis() / 1000 - TILE_EPOCH))
        if (supported("TPFS")) tolerant(CMD_SONG, byteArrayOf(6), RSP_SONG, 5_000)
    }

    private fun channelKey(prefix: Int, data: ByteArray): ByteArray {
        val body = JSONObject()
            .put("tile_id", tileId)
            .put("channel_prefix", prefix)
            .put("channel_data", hex(data))
        val answer = call("POST", CHANNEL_KEY, body.toString())
        if (answer.status != 200) throw RingError("the box gave no key (${answer.status})")
        val k = unhex(JSONObject(answer.body).getString("session_key"))
        if (k.size != 16) throw RingError("the box gave a bad key")
        return k
    }

    private fun supported(name: String) = feature(features, name)

    companion object {
        const val FIND = "/api/locations/app/tiles/find"
        const val CHANNEL_KEY = "/api/locations/app/tiles/channel-key"
        private const val FIND_MS = 15_000L
        private const val FIND_ASK_MS = 2_500L
        // tile-ble-ha and the box both wait this long for a Tile that rarely advertises.
        private const val CONNECT_MS = 35_000L
        private const val MAX_SERVICE_DATA = 32
        // The box takes this many a call (location_app.py MAX_FIND).
        private const val MAX_FIND = 50
        // The box rings for the same time (tile_trackers/ring.py RING_SECONDS).
        const val RING_SECONDS = 8

        val FEED: UUID = UUID.fromString("0000feed-0000-1000-8000-00805f9b34fb")
        val MEP_COMMAND: UUID = UUID.fromString("9d410018-35d6-f4dd-ba60-e7bd8dc491c0")
        val MEP_RESPONSE: UUID = UUID.fromString("9d410019-35d6-f4dd-ba60-e7bd8dc491c0")
        val CCCD: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

        private const val CMD_SONG = 5
        private const val CMD_PPM = 6
        private const val CMD_ADV_INT = 7
        private const val CMD_TKA = 8
        private const val CMD_TDG = 10
        private const val CMD_TCU = 12
        private const val CMD_TIME = 13
        private const val CMD_TFC = 15
        private const val CMD_OPEN_CHANNEL = 16
        private const val CMD_READY_ACK = 18
        private const val CMD_TDI = 19
        private const val CMD_AUTH = 20
        private const val RSP_READY = 1
        private const val RSP_SONG = 7
        private const val RSP_ADV_INT = 9
        private const val RSP_TKA = 10
        private const val RSP_TDG = 12
        private const val RSP_TCU = 14
        private const val RSP_OPEN_CHANNEL = 18
        private const val RSP_TDI = 20
        private const val RSP_AUTH = 21
        private val TDI_FIELDS = listOf(0 to 2, 1 to 3, 2 to 4, 3 to 5)
        private val VOLUME_HIGH = byteArrayOf(1, 3)
        private val TCU_LOW_DUTY: ByteArray = ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN)
            .putShort(288).putShort(304).putShort(4).putShort(600).array()
        private const val TILE_EPOCH = 1451606400L // 2016-01-01, the Tile clock's zero

        // (byte, bit) in the READY reply's feature map; a byte past 2 skips one, as the app does.
        private val FEATURES = mapOf(
            "PPM" to (0 to 4), "ADV_INT" to (0 to 5), "TDG" to (1 to 2), "TCU" to (1 to 4),
            "TIME" to (1 to 5), "TFC" to (2 to 0), "TPFS" to (2 to 1), "TSD" to (3 to 1),
        )

        internal fun feature(features: ByteArray, name: String): Boolean {
            val (at, bit) = FEATURES[name] ?: return false
            val byte = if (at > 2) at + 1 else at
            return byte < features.size && (features[byte].toInt() and (1 shl bit)) != 0
        }

        /** READY is [max payload, info(3), nonce B(4), features…]: the map skips the nonce. */
        internal fun readyFeatures(ready: ByteArray): ByteArray {
            val rest = if (ready.isNotEmpty()) ready.copyOfRange(1, ready.size) else ByteArray(0)
            return if (rest.size >= 7) rest.copyOf(3) + rest.copyOfRange(7, rest.size) else rest
        }

        /** HMAC-SHA256 over [msg] zero-padded to 32 bytes, as the Tile app does. */
        internal fun hmac(key: ByteArray, msg: ByteArray): ByteArray {
            if (msg.size > 32) throw RingError("HMAC input longer than 32 bytes")
            val mac = Mac.getInstance("HmacSHA256")
            mac.init(SecretKeySpec(key, "HmacSHA256"))
            return mac.doFinal(msg.copyOf(32))
        }

        internal fun cidFrame(prefix: Int, data: ByteArray, channel: Int, nonce: Long, key: ByteArray): ByteArray {
            val payload = byteArrayOf(prefix.toByte()) + data
            val mic = hmac(key, longLe(nonce) + byteArrayOf(1, payload.size.toByte()) + payload).copyOf(4)
            return byteArrayOf(channel.toByte()) + payload + mic
        }

        /** (TOA prefix, payload) of a note from the Tile, its MIC stripped; null if not ours. */
        internal fun parse(raw: ByteArray, token: ByteArray, channel: Int?): Pair<Int, ByteArray>? {
            if (raw.isEmpty()) return null
            val first = raw[0].toInt() and 0xFF
            if (first == 0) {
                if (raw.size < 6) return null
                val to = raw.copyOfRange(1, 5)
                if (!(to.all { it == 0xFF.toByte() } || to.contentEquals(token))) return null
                return (raw[5].toInt() and 0xFF) to raw.copyOfRange(6, raw.size)
            }
            if (channel != null && first == channel && raw.size >= 2) {
                val body = raw.copyOfRange(2, raw.size)
                return (raw[1].toInt() and 0xFF) to (if (body.size >= 4) body.copyOf(body.size - 4) else body)
            }
            return null
        }

        internal fun longLe(n: Long): ByteArray = ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN).putLong(n).array()

        internal fun hex(b: ByteArray): String = b.joinToString("") { String.format(java.util.Locale.ROOT, "%02x", it.toInt() and 0xFF) }

        internal fun unhex(s: String): ByteArray = ByteArray(s.length / 2) { s.substring(it * 2, it * 2 + 2).toInt(16).toByte() }
    }
}
