package com.jbrain.app

import android.Manifest
import android.annotation.SuppressLint
import android.app.PendingIntent
import android.bluetooth.BluetoothManager
import android.bluetooth.le.BluetoothLeScanner
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.LocationManager
import android.os.ParcelUuid
import androidx.core.content.edit
import org.json.JSONObject
import java.io.File

/** The phone listening for Tiles while the location tracker runs (TILE_TRACKERS_PLAN.md T3).
 * The scan is the system's, filtered in the radio to Tile's service data and delivered by
 * PendingIntent, so Android wakes the app only when a Tile is heard and the app needs no
 * process of its own to keep listening. It follows the tracker: on while the owner's switch
 * is on, off with it. */
object TileScan {
    private const val REQUEST = 0x7e1e

    fun permitted(context: Context): Boolean =
        context.checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) == PackageManager.PERMISSION_GRANTED

    private const val PREFS = "tile_scan"
    private const val WANTED = "wanted"

    /** The owner's own switch (Device settings → Tiles). On by default, so a phone that was
     * given leave before the switch existed keeps listening. */
    fun wanted(context: Context): Boolean =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(WANTED, true)

    fun want(context: Context, on: Boolean) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit { putBoolean(WANTED, on) }
    }

    fun bluetoothOn(context: Context): Boolean =
        context.getSystemService(BluetoothManager::class.java)?.adapter?.isEnabled == true

    /** What Device settings shows: `on` is the owner's switch with leave given; `why` is what
     * stops an on switch hearing, or the missing leave behind an off one. */
    fun state(context: Context, now: Long = System.currentTimeMillis()): JSONObject {
        val wanted = wanted(context)
        val permitted = permitted(context)
        val why = when {
            !wanted -> null
            !permitted -> "nearby"
            !LocationService.allowed(context) -> "location"
            !PrefsTrackState(context).sharing.recording(now) -> "sharing"
            !bluetoothOn(context) -> "bluetooth"
            else -> null
        }
        return JSONObject().put("on", wanted && permitted).put("why", why ?: JSONObject.NULL)
    }

    private fun scanner(context: Context): BluetoothLeScanner? =
        context.getSystemService(BluetoothManager::class.java)?.adapter?.takeIf { it.isEnabled }?.bluetoothLeScanner

    private fun intent(context: Context): PendingIntent = PendingIntent.getBroadcast(
        context,
        REQUEST,
        Intent(context, TileScanReceiver::class.java),
        // The system writes the results into it, so it must stay mutable; it names one receiver
        // of this app's alone, so nothing else can take it.
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE,
    )

    /** Whether the scan is now registered: false with Bluetooth off, so the tracker tries again. */
    @SuppressLint("MissingPermission")
    fun start(context: Context): Boolean {
        if (!permitted(context)) return false
        val scanner = scanner(context) ?: return false
        val filter = ScanFilter.Builder()
            .setServiceData(ParcelUuid.fromString(TileHearing.FEED), ByteArray(0), ByteArray(0))
            .build()
        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_POWER)
            .setCallbackType(ScanSettings.CALLBACK_TYPE_ALL_MATCHES)
            .setReportDelay(REPORT_DELAY_MS)
            .build()
        runCatching { scanner.stopScan(intent(context)) }
        return runCatching { scanner.startScan(listOf(filter), settings, intent(context)) == 0 }.getOrDefault(false)
    }

    @SuppressLint("MissingPermission")
    fun stop(context: Context) {
        if (!permitted(context)) return
        val scanner = scanner(context) ?: return
        runCatching { scanner.stopScan(intent(context)) }
    }

    /** Batched in the radio where it can: one wake a minute rather than one an advert. */
    private const val REPORT_DELAY_MS = 60_000L

    internal val throttle = TileThrottle()

    fun queue(context: Context) = TileQueue(File(context.filesDir, TileQueue.NAME))

    /** A pairing ended: nothing heard for that box goes to the next. */
    fun forget(context: Context) {
        stop(context)
        queue(context).clear()
    }
}

class TileScanReceiver : BroadcastReceiver() {
    private companion object {
        const val MAX_BYTES = 32
    }

    @SuppressLint("MissingPermission")
    override fun onReceive(context: Context, intent: Intent) {
        val results = intent.getParcelableArrayListExtra(
            BluetoothLeScanner.EXTRA_LIST_SCAN_RESULT,
            ScanResult::class.java,
        ) ?: return
        // The switch as the tracker last knew it: a pause or an off keeps nothing heard either.
        if (!PrefsTrackState(context).sharing.recording(System.currentTimeMillis())) return
        // A stop that never reached the radio (Bluetooth off at the time) still means off.
        if (!TileScan.wanted(context)) return
        val places = context.getSystemService(LocationManager::class.java)
        // Each on its own: a phone with no fused provider throws, and GPS may still know.
        val fix = runCatching { places.getLastKnownLocation(LocationManager.FUSED_PROVIDER) }.getOrNull()
            ?: runCatching { places.getLastKnownLocation(LocationManager.GPS_PROVIDER) }.getOrNull()
        val uuid = ParcelUuid.fromString(TileHearing.FEED)
        val queue = TileScan.queue(context)
        val bootMs = System.currentTimeMillis() - android.os.SystemClock.elapsedRealtime()
        for (r in results) {
            // A Tile's advert is 10 bytes; anything far longer is not one the box can match.
            val data = r.scanRecord?.getServiceData(uuid)?.takeIf { it.size <= MAX_BYTES } ?: continue
            val serviceData = TileHearing.hex(data)
            val tst = (bootMs + r.timestampNanos / 1_000_000) / 1000
            if (!TileScan.throttle.keep(serviceData, tst)) continue
            queue.add(
                TileHearing(
                    serviceData = serviceData,
                    rssi = r.rssi,
                    tst = tst,
                    lat = fix?.latitude,
                    lon = fix?.longitude,
                    accuracyM = fix?.takeIf { it.hasAccuracy() }?.accuracy?.toDouble(),
                    fixTst = fix?.time?.div(1000),
                ),
            )
        }
    }
}
