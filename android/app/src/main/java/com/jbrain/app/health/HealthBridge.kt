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

/** Health Connect on the app's bridge ([com.jbrain.app.NativeBridge], capability [CAPABILITY]),
 * for the box's Food page (docs/plans/FOOD_TRACKER_PLAN.md F3). The owner's watch fills Health
 * Connect through the Google Health app. The app asks to read every type Health Connect has
 * ([ALL_READS]; the owner, 2026-12-27: so it can be integrated later), but reads back only one,
 * each local day's total calories burned, and only when the page asks; calories alone is enough
 * for that. The page sends what it gets to the box itself, so nothing here talks to the network. */
class HealthBridge(private val source: Source, private val today: () -> LocalDate = LocalDate::now) {
    /** What the phone's Health Connect can do, apart from the bridge's checks. */
    interface Source {
        fun availability(): Availability

        /** The health permissions the owner has granted the app. */
        fun granted(): Set<String>

        /** The read permissions this phone's Health Connect can grant: [ALL_READS] less those whose
         * feature it lacks, so a phone without health records is not forever "partial". */
        fun offered(): Set<String>

        /** Shows Health Connect's own question for [permissions] and waits for the owner's answer. */
        fun request(permissions: Set<String>)

        /** Each local day from [from] to [to] that has a total, in kcal. Health Connect pads a
         * day with its own resting-energy estimate, so a day with no watch on still has one. */
        fun daily(from: LocalDate, to: LocalDate): Map<LocalDate, Double>

        /** The days from [from] to [to] that hold at least one total-calories record an app
         * wrote (the watch's, through Google Health), as opposed to Health Connect's estimate. */
        fun recorded(from: LocalDate, to: LocalDate): Set<LocalDate>
    }

    /** A total-calories record as far as day filtering needs it. */
    data class Start(val origin: String, val at: Instant, val offset: ZoneOffset?)

    /** Reads a phone's Health Connect offers only with a feature of its own, by that feature. */
    enum class Gated(val reads: List<String>) {
        SKIN_TEMPERATURE(listOf("${P}READ_SKIN_TEMPERATURE")),
        PLANNED_EXERCISE(listOf("${P}READ_PLANNED_EXERCISE")),
        MINDFULNESS(listOf("${P}READ_MINDFULNESS")),
        DATA_HISTORY(listOf(HISTORY)),
        HEALTH_RECORDS(
            listOf(
                "ALLERGIES_INTOLERANCES", "CONDITIONS", "LABORATORY_RESULTS", "MEDICATIONS",
                "PERSONAL_DETAILS", "PRACTITIONER_DETAILS", "PREGNANCY", "PROCEDURES", "SOCIAL_HISTORY",
                "VACCINES", "VISITS", "VITAL_SIGNS",
            ).map { "${P}READ_MEDICAL_DATA_$it" },
        ),
    }

    enum class Availability(val wire: String) {
        READY("ready"),
        NOT_INSTALLED("not_installed"),
        UPDATE_REQUIRED("update_required"),
    }

    /** Answers [call] with `{ok: true, …}` or `{ok: false, fix}`. Blocking. */
    fun handle(call: String, args: JSONObject): JSONObject {
        val available = source.availability()
        return when (call) {
            "health.status" -> if (available != Availability.READY) {
                ok().put("available", available.wire).put("granted", false).put("scope", NONE).put("history", false)
            } else {
                scoped(ok().put("available", available.wire))
            }
            "health.request" -> when {
                available != Availability.READY -> failed(available.name)
                else -> {
                    // Asks for the whole set even when calories alone is held: that is what
                    // "Allow more health data" is for. Nothing is asked once all of it is held.
                    val wanted = source.offered() + CALORIES
                    if (!source.granted().containsAll(wanted)) source.request(wanted)
                    scoped(ok())
                }
            }
            "health.daily" -> {
                if (available != Availability.READY) return failed(available.name)
                val (from, to) = range(args) ?: return failed(BAD_RANGE)
                if (CALORIES !in source.granted()) return failed(NOT_GRANTED)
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

    /** `granted`: calories burned, all the Food page needs. `scope`: `all` when every type this phone
     * offers is held too, `partial` when calories is but some others are not, `none` without calories. */
    private fun scoped(o: JSONObject): JSONObject {
        val held = source.granted()
        val calories = CALORIES in held
        val scope = when {
            !calories -> NONE
            held.containsAll(source.offered()) -> ALL
            else -> PARTIAL
        }
        // `history`: Health Connect gives more than its 30 days before the first grant, so the page
        // can read the watch's year once (the backfill).
        return o.put("granted", calories).put("scope", scope).put("history", HISTORY in held)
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
        const val ALL = "all"
        const val PARTIAL = "partial"
        const val NONE = "none"

        private const val P = "android.permission.health."
        const val CALORIES = "${P}READ_TOTAL_CALORIES_BURNED"
        /** Older than the 30 days before the first grant, for when other types are integrated. */
        const val HISTORY = "${P}READ_HEALTH_DATA_HISTORY"

        /** Every read Health Connect (connect-client 1.1.0) has for a record type on every phone it
         * runs on. No write and no background read: the app writes nothing and reads only in front. */
        val CORE_READS = listOf(
            "ACTIVE_CALORIES_BURNED", "BASAL_BODY_TEMPERATURE", "BASAL_METABOLIC_RATE", "BLOOD_GLUCOSE",
            "BLOOD_PRESSURE", "BODY_FAT", "BODY_TEMPERATURE", "BODY_WATER_MASS", "BONE_MASS",
            "CERVICAL_MUCUS", "DISTANCE", "ELEVATION_GAINED", "EXERCISE", "FLOORS_CLIMBED", "HEART_RATE",
            "HEART_RATE_VARIABILITY", "HEIGHT", "HYDRATION", "INTERMENSTRUAL_BLEEDING", "LEAN_BODY_MASS",
            "MENSTRUATION", "NUTRITION", "OVULATION_TEST", "OXYGEN_SATURATION", "POWER", "RESPIRATORY_RATE",
            "RESTING_HEART_RATE", "SEXUAL_ACTIVITY", "SLEEP", "SPEED", "STEPS", "TOTAL_CALORIES_BURNED",
            "VO2_MAX", "WEIGHT", "WHEELCHAIR_PUSHES",
        ).map { "${P}READ_$it" }

        /** Everything the manifest declares and the app may ask for. */
        val ALL_READS: Set<String> = (CORE_READS + Gated.entries.flatMap { it.reads }).toSet()

        /** The local day each app-written record starts on, by its own offset when it has one. */
        fun wornDays(starts: List<Start>, notWorn: Set<String>, zone: ZoneId): Set<LocalDate> =
            starts.filter { it.origin !in notWorn }
                .mapTo(mutableSetOf()) { it.at.atOffset(it.offset ?: zone.rules.getOffset(it.at)).toLocalDate() }
        /** The box keeps at most this many days in one sync, and no more than this per day. */
        const val MAX_DAYS = 400L
        const val MAX_KCAL = 20_000.0
    }
}
