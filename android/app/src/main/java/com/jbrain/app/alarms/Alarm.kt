package com.jbrain.app.alarms

import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import org.json.JSONException
import org.json.JSONObject

/** One alarm or timer as the box syncs it (backend api/alarms.py `AlarmOut`). The phone
 * rings it by its own clock, so the box going quiet never silences a morning. */
data class Alarm(
    val id: String,
    val kind: String,
    val label: String,
    /** Minutes after local midnight in [zone]; alarms only. */
    val minute: Int,
    /** Bit 0 Monday … bit 6 Sunday; 0 rings once. */
    val days: Int,
    val zone: String,
    val durationS: Int,
    val fireAt: Instant?,
    val sound: String,
    val snoozeMin: Int,
    val enabled: Boolean,
    val sessionId: String?,
    val version: Long,
    val deleted: Boolean,
    /** A one-off's one moment, fixed by the box when it was set: a phone that was off past it
     * knows it was missed rather than ringing the same time tomorrow. */
    val ringAt: Instant? = null,
) {
    val timer: Boolean get() = kind == TIMER

    /** A timer ends in a notification pop-up; only an alarm rings until it is stopped (owner,
     * 2026-12-23: "timers and reminders should basically just be notification pop ups"). */
    val rings: Boolean get() = !timer

    /** When it next rings strictly after [after], by its own rule; null when it won't. */
    fun nextRing(after: Instant): Instant? {
        if (!enabled || deleted) return null
        if (timer) return fireAt?.takeIf { it > after }
        if (days == 0 && ringAt != null) return ringAt.takeIf { it > after }
        val zone = zoneId()
        val start = after.atZone(zone).toLocalDate()
        for (ahead in 0L..7L) {
            val day = start.plusDays(ahead)
            if (days != 0 && days and (1 shl (day.dayOfWeek.value - 1)) == 0) continue
            // A time a spring-forward skips rings at the shifted instant, as the box's does.
            val at = day.atTime(minute / 60, minute % 60).atZone(zone).toInstant()
            if (at > after) return at
        }
        return null
    }

    /** When it was last due at or before [now], by its own rule; null when it never was. */
    fun lastDue(now: Instant): Instant? {
        if (!enabled || deleted) return null
        if (timer) return fireAt?.takeIf { it <= now }
        // A one-off from a box too old to send its moment has no past to miss.
        if (days == 0) return ringAt?.takeIf { it <= now }
        val zone = zoneId()
        val start = now.atZone(zone).toLocalDate()
        for (back in 0L..7L) {
            val day = start.minusDays(back)
            if (days != 0 && days and (1 shl (day.dayOfWeek.value - 1)) == 0) continue
            val at = day.atTime(minute / 60, minute % 60).atZone(zone).toInstant()
            if (at <= now) return at
        }
        return null
    }

    private fun zoneId(): ZoneId = runCatching { ZoneId.of(zone) }.getOrElse { ZoneId.systemDefault() }

    fun toJson(): JSONObject = JSONObject()
        .put("id", id).put("kind", kind).put("label", label).put("minute", minute).put("days", days)
        .put("zone", zone).put("duration_s", durationS).put("fire_at", fireAt?.toString() ?: JSONObject.NULL)
        .put("sound", sound).put("snooze_min", snoozeMin).put("enabled", enabled)
        .put("session_id", sessionId ?: JSONObject.NULL).put("version", version).put("deleted", deleted)
        .put("ring_at", ringAt?.toString() ?: JSONObject.NULL)

    companion object {
        const val TIMER = "timer"

        fun parse(o: JSONObject): Alarm? = try {
            val id = o.getString("id")
            Alarm(
                id = id,
                kind = o.text("kind").ifEmpty { "alarm" },
                label = o.text("label").take(80),
                minute = o.optInt("minute", 0).coerceIn(0, 1439),
                days = o.optInt("days", 0) and 0x7f,
                zone = o.text("zone"),
                durationS = o.optInt("duration_s", 0),
                fireAt = o.text("fire_at").takeIf { it.isNotEmpty() }?.let(::instant),
                sound = o.text("sound").ifEmpty { "beacon" },
                snoozeMin = o.optInt("snooze_min", 10).coerceIn(1, 30),
                enabled = o.optBoolean("enabled", true),
                sessionId = o.text("session_id").ifEmpty { null },
                version = o.optLong("version", 0),
                deleted = o.optBoolean("deleted", false),
                ringAt = o.text("ring_at").takeIf { it.isNotEmpty() }?.let(::instant),
            ).takeIf { id.isNotEmpty() }
        } catch (_: JSONException) {
            null
        } catch (_: RuntimeException) {
            null
        }

        // The box writes Python's isoformat (an offset); this phone writes Instant's (a Z).
        private fun instant(text: String): Instant = OffsetDateTime.parse(text).toInstant()

        // Android reads a JSON null as the word "null".
        private fun JSONObject.text(key: String) = if (isNull(key)) "" else optString(key)
    }
}
