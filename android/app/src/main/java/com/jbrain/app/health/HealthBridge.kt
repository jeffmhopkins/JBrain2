package com.jbrain.app.health

import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeParseException
import java.time.temporal.ChronoUnit
import kotlin.math.roundToLong
import org.json.JSONArray
import org.json.JSONObject

/** Calories burned on the app's bridge ([com.jbrain.app.NativeBridge], capability [CAPABILITY]),
 * for the box's Food page (docs/plans/FOOD_TRACKER_PLAN.md F3). The owner's watch fills Health
 * Connect through the Google Health app; this reads one thing back, each local day's total calories
 * burned, and only when the page asks. The page sends what it gets to the box itself, so nothing
 * here talks to the network. */
class HealthBridge(private val source: Source, private val today: () -> LocalDate = LocalDate::now) {
    /** What the phone's Health Connect can do, apart from the bridge's checks. */
    interface Source {
        fun availability(): Availability
        fun granted(): Boolean

        /** Shows Health Connect's own question and waits for the owner's answer. */
        fun request(): Boolean

        /** Each local day from [from] to [to] that has a total, in kcal. Health Connect pads a
         * day with its own resting-energy estimate, so a day with no watch on still has one. */
        fun daily(from: LocalDate, to: LocalDate): Map<LocalDate, Double>

        /** The days from [from] to [to] that hold at least one total-calories record an app
         * wrote (the watch's, through Google Health), as opposed to Health Connect's estimate. */
        fun recorded(from: LocalDate, to: LocalDate): Set<LocalDate>
    }

    /** A total-calories record as far as day filtering needs it. */
    data class Start(val origin: String, val at: Instant, val offset: ZoneOffset?)

    enum class Availability(val wire: String) {
        READY("ready"),
        NOT_INSTALLED("not_installed"),
        UPDATE_REQUIRED("update_required"),
    }

    /** Answers [call] with `{ok: true, …}` or `{ok: false, fix}`. Blocking. */
    fun handle(call: String, args: JSONObject): JSONObject {
        val available = source.availability()
        return when (call) {
            "health.status" -> ok()
                .put("available", available.wire)
                .put("granted", available == Availability.READY && source.granted())
            "health.request" -> when {
                available != Availability.READY -> failed(available.name)
                else -> ok().put("granted", source.granted() || source.request())
            }
            "health.daily" -> {
                if (available != Availability.READY) return failed(available.name)
                val (from, to) = range(args) ?: return failed(BAD_RANGE)
                if (!source.granted()) return failed(NOT_GRANTED)
                val days = JSONArray()
                // A day the watch wrote nothing for is Health Connect's resting estimate alone: shown
                // as "burned", it would read as a day measured. Left out, the page shows no figure.
                // Unverified days are not sent: a sync that can't tell watch from estimate waits.
                val worn = runCatching { source.recorded(from, to) }.getOrElse { return failed(UNVERIFIED) }
                source.daily(from, to).filterKeys { it in worn }.toSortedMap().forEach { (day, kcal) ->
                    // A stray reading outside the range asked for, or a figure no body burns, is
                    // left here rather than handed to a box that would refuse the whole sync.
                    if (day < from || day > to || !kcal.isFinite() || kcal < 0 || kcal > MAX_KCAL) return@forEach
                    days.put(JSONObject().put("date", day.toString()).put("kcal", (kcal * 10).roundToLong() / 10.0))
                }
                ok().put("days", days)
            }
            else -> JSONObject().put("ok", false).put("fix", UNKNOWN)
        }
    }

    /** A span of whole local days no longer than [MAX_DAYS], ending no later than tomorrow (a
     * phone a little ahead of the page's clock is still the same day). */
    internal fun range(args: JSONObject): Pair<LocalDate, LocalDate>? {
        val from = day(args.optString("from")) ?: return null
        val to = day(args.optString("to")) ?: return null
        if (to < from || ChronoUnit.DAYS.between(from, to) >= MAX_DAYS || to > today().plusDays(1)) return null
        return from to to
    }

    private fun day(raw: String) = try {
        LocalDate.parse(raw)
    } catch (_: DateTimeParseException) {
        null
    }

    private fun ok() = JSONObject().put("ok", true)

    private fun failed(fix: String) = JSONObject().put("ok", false).put("fix", fix)

    companion object {
        /** What the page asks `capabilities()` for. */
        const val CAPABILITY = "health.v1"
        val CALLS = setOf("health.status", "health.request", "health.daily")
        const val UNKNOWN = "UNKNOWN_CALL"
        const val BAD_RANGE = "BAD_RANGE"
        const val NOT_GRANTED = "NOT_GRANTED"
        const val UNVERIFIED = "UNVERIFIED"

        /** The local day each app-written record starts on, by its own offset when it has one. */
        fun wornDays(starts: List<Start>, notWorn: Set<String>, zone: ZoneId): Set<LocalDate> =
            starts.filter { it.origin !in notWorn }
                .mapTo(mutableSetOf()) { it.at.atOffset(it.offset ?: zone.rules.getOffset(it.at)).toLocalDate() }
        /** The box keeps at most this many days in one sync, and no more than this per day. */
        const val MAX_DAYS = 400L
        const val MAX_KCAL = 20_000.0
    }
}
