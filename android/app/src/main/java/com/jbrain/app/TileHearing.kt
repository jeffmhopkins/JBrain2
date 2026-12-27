package com.jbrain.app

import java.io.File
import org.json.JSONArray
import org.json.JSONObject

/** One Tile advert the phone heard, with where the phone last knew it was. The phone has no
 * keys: it sends every Tile's service data and the box keeps only the owner's own
 * (docs/plans/TILE_TRACKERS_PLAN.md T3). Pure (org.json), so it is JVM-unit-tested. */
data class TileHearing(
    val serviceData: String,
    val rssi: Int?,
    val tst: Long,
    val lat: Double? = null,
    val lon: Double? = null,
    val accuracyM: Double? = null,
    val fixTst: Long? = null,
) {
    fun toJson(): String = JSONObject().apply {
        put("service_data", serviceData)
        put("tst", tst)
        rssi?.let { put("rssi", it) }
        lat?.let { put("lat", it) }
        lon?.let { put("lon", it) }
        accuracyM?.let { put("accuracy_m", it) }
        fixTst?.let { put("fix_tst", it) }
    }.toString()

    companion object {
        /** Tile's 16-bit service UUID; its service data is the advert the box matches. */
        const val FEED = "0000feed-0000-1000-8000-00805f9b34fb"

        fun hex(data: ByteArray): String = data.joinToString("") { "%02x".format(it) }

        fun fromJson(json: String): TileHearing? = try {
            val o = JSONObject(json)
            TileHearing(
                serviceData = o.getString("service_data"),
                rssi = if (o.has("rssi")) o.getInt("rssi") else null,
                tst = o.getLong("tst"),
                lat = if (o.has("lat")) o.getDouble("lat") else null,
                lon = if (o.has("lon")) o.getDouble("lon") else null,
                accuracyM = if (o.has("accuracy_m")) o.getDouble("accuracy_m") else null,
                fixTst = if (o.has("fix_tst")) o.getLong("fix_tst") else null,
            )
        } catch (_: Exception) {
            null
        }

        fun batchJson(batch: List<TileHearing>): String =
            JSONObject().put("heard", JSONArray(batch.map { JSONObject(it.toJson()) })).toString()
    }
}

/** Whether a hearing is worth keeping: Android can report the same advert many times a
 * minute, and the box only needs one a minute per advert to follow a visit. */
class TileThrottle(private val everyS: Long = EVERY_S, private val remember: Int = 64) {
    private val last = LinkedHashMap<String, Long>()

    @Synchronized
    fun keep(serviceData: String, tst: Long): Boolean {
        val before = last[serviceData]
        if (before != null && tst - before < everyS) return false
        last.remove(serviceData)
        last[serviceData] = tst
        while (last.size > remember) last.remove(last.keys.first())
        return true
    }

    companion object {
        const val EVERY_S = 60L
    }
}

/** The hearings waiting for the box, in a file of their own. The scan's receiver adds and the
 * tracker's upload drains, on different threads, so every touch takes the one lock. */
class TileQueue(private val file: File, private val capacity: Int = CAP) {
    private fun read(): MutableList<String> =
        if (file.exists()) file.readLines().filter(String::isNotBlank).toMutableList() else mutableListOf()

    // Beside it then renamed, so a kill mid-write leaves the old queue rather than half of one.
    private fun write(lines: List<String>) {
        val next = File(file.path + ".new")
        next.writeText(if (lines.isEmpty()) "" else lines.joinToString("\n", postfix = "\n"))
        if (!next.renameTo(file)) next.delete()
    }

    fun add(hearing: TileHearing) = synchronized(LOCK) {
        val lines = read()
        lines.add(hearing.toJson())
        write(lines.takeLast(capacity))
    }

    /** The oldest up to [max]; a corrupt line is dropped so it can't wedge the queue. */
    fun peek(max: Int): List<TileHearing> = synchronized(LOCK) {
        val lines = read()
        val good = lines.mapNotNull(TileHearing::fromJson)
        if (good.size != lines.size) write(good.map(TileHearing::toJson))
        good.take(max)
    }

    fun drop(count: Int) = synchronized(LOCK) {
        val lines = read()
        write(lines.drop(count))
    }

    fun size(): Int = synchronized(LOCK) { read().size }

    fun clear() = synchronized(LOCK) { file.delete() }

    companion object {
        const val CAP = 500
        const val NAME = "tiles.ndjson"
        private val LOCK = Any()
    }
}
