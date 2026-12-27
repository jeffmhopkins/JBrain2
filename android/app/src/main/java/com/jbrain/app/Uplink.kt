package com.jbrain.app

import com.jbrain.boxlink.Http
import java.time.OffsetDateTime
import org.json.JSONArray
import org.json.JSONObject

/** The owner's location switch, as the box last said it (or as this phone just set it). */
data class Sharing(val state: String, val untilMs: Long? = null) {
    /** A pause that has run out is over, whether or not the box has said so yet. */
    fun recording(nowMs: Long): Boolean = state == ON || (state == PAUSED && untilMs != null && nowMs >= untilMs)

    companion object {
        const val ON = "on"
        const val PAUSED = "paused"
        const val OFF = "off"
        // Before the box first answers. A fix recorded then still meets the box's own check, which
        // drops what was captured while the switch was not on.
        val DEFAULT = Sharing(ON)
    }
}

/** What the phone tells the box about its own tracking, shown on the location screen. */
data class Status(
    val tracking: String,
    val backgroundOk: Boolean,
    val preciseOk: Boolean,
    val batterySaver: Boolean,
    val queued: Int,
    val appVersion: Long,
) {
    fun toJson(): JSONObject = JSONObject()
        .put("tracking", tracking)
        .put("background_ok", backgroundOk)
        .put("precise_ok", preciseOk)
        .put("battery_saver", batterySaver)
        .put("queued", queued)
        .put("app_version", appVersion)
}

/** What the tracker keeps between runs: the switch, and a change to it the box hasn't heard yet. */
interface TrackState {
    var sharing: Sharing
    var pending: Sharing?
}

/** The phone's side of `/api/locations/app`. Pure, so it is JVM-unit-tested. */
object Uplink {
    const val FIXES = "/api/locations/app/fixes"
    const val SHARING = "/api/locations/app/sharing"
    const val TILES = "/api/locations/app/tiles"
    const val TILE_BATCH = 100

    // The box spends one of its per-phone tokens a fix, so a backlog drains a couple of
    // batches at a time instead of tripping its rate limit.
    const val BATCH = 50
    const val BATCHES_A_FLUSH = 2

    fun fixes(batch: List<LocationReport>, status: Status): String = JSONObject()
        .put("fixes", JSONArray(batch.map { JSONObject(it.toJson()) }))
        .put("report", status.toJson())
        .toString()

    fun change(to: Sharing): String = JSONObject()
        .put("state", to.state)
        .put("until", to.untilMs?.let { java.time.Instant.ofEpochMilli(it).toString() } ?: JSONObject.NULL)
        .toString()

    /** The switch from an answer: the fixes route wraps it, the sharing route is it. */
    fun sharing(reply: String): Sharing? = try {
        val o = JSONObject(reply).let { it.optJSONObject("sharing") ?: it }
        val state = o.getString("state").takeIf { it in setOf(Sharing.ON, Sharing.PAUSED, Sharing.OFF) }
        val until = o.optString("until").takeIf { o.has("until") && !o.isNull("until") && it.isNotEmpty() }
            ?.let { OffsetDateTime.parse(it).toInstant().toEpochMilli() }
        state?.let { Sharing(it, until) }
    } catch (_: Exception) {
        null
    }

    /** SENT: nothing waits. MORE: the box took everything, and a backlog is left for the next round.
     * LATER: the box can't be reached or won't take it now. */
    enum class Outcome { SENT, MORE, LATER }

    /** Sends a waiting switch change, then up to a couple of batches of fixes (or none, which still
     * reports the phone's status and brings back the switch). A batch leaves the queue only once
     * the box has it; the box stores each fix once, so a resend after a lost answer is harmless. */
    fun flush(
        queue: FixQueue,
        state: TrackState,
        status: () -> Status,
        tiles: TileQueue? = null,
        call: (method: String, path: String, body: String?) -> Http.Answer,
    ): Outcome = try {
        send(queue, state, status, call).also {
            // The fixes went: a box that drops the Tiles' call is no reason to back off from them.
            if (it != Outcome.LATER && tiles != null) runCatching { sendTiles(tiles, call) }
        }
    } catch (_: Exception) {
        // A bad answer, a Keystore that won't sign, a box that drops the line: all a reason to wait.
        Outcome.LATER
    }

    /** The Tiles the phone heard, after the fixes: a batch leaves only once the box has it. Their
     * failure leaves the fixes' outcome alone; the next round tries again. */
    fun sendTiles(tiles: TileQueue, call: (String, String, String?) -> Http.Answer) {
        val batch = tiles.peek(TILE_BATCH)
        if (batch.isEmpty()) return
        when (call("POST", TILES, TileHearing.batchJson(batch)).status) {
            // A box from before Tiles answers 404: what it can never take mustn't pile up.
            200, 404, 413, 422 -> tiles.drop(batch.size)
        }
    }

    private fun send(
        queue: FixQueue,
        state: TrackState,
        status: () -> Status,
        call: (String, String, String?) -> Http.Answer,
    ): Outcome {
        state.pending?.let { change ->
            val answer = call("PUT", SHARING, change(change))
            when {
                answer.status == 200 -> {
                    state.pending = null
                    sharing(answer.body)?.let { state.sharing = it }
                }
                // Refused for good (a pause that has run out, say): the box's word stands.
                answer.status in 400..499 && answer.status != 429 -> state.pending = null
                else -> return Outcome.LATER
            }
        }
        repeat(BATCHES_A_FLUSH) { round ->
            val batch = queue.peekBatch(BATCH)
            if (batch.isEmpty() && round > 0) return Outcome.SENT
            val answer = call("POST", FIXES, fixes(batch, status()))
            when (answer.status) {
                200 -> {
                    queue.removeFirst(batch.size)
                    if (state.pending == null) sharing(answer.body)?.let { state.sharing = it }
                }
                // A batch the box will never take would wedge the queue behind it.
                413, 422 -> queue.removeFirst(batch.size)
                else -> return Outcome.LATER
            }
            if (batch.size < BATCH) return Outcome.SENT
        }
        return if (queue.size() > 0) Outcome.MORE else Outcome.SENT
    }
}
