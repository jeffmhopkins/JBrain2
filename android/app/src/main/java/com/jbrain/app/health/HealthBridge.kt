package com.jbrain.app.health

import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeParseException
import java.time.temporal.ChronoUnit
import kotlin.math.roundToLong
import org.json.JSONArray
import org.json.JSONObject

/** Health Connect on the app's bridge ([com.jbrain.app.NativeBridge], capability [CAPABILITY]),
 * for the box's Food page (docs/plans/FOOD_TRACKER_PLAN.md F3, F5). The owner's watch fills Health
 * Connect through the Google Health app. The app asks to read every type Health Connect has
 * ([ALL_READS]; the owner, 2026-12-27: so it can be integrated later), but reads back only what a
 * feature uses ("Only as features use it"): each local day's total calories burned, the sleep
 * sessions, and each day's heart rate, and only when the page asks. Calories alone is enough to
 * count as granted. The page sends what it gets to the box itself, so nothing here talks to the
 * network. */
class HealthBridge(
    private val source: Source,
    private val today: () -> LocalDate = LocalDate::now,
    private val zone: () -> ZoneId = ZoneId::systemDefault,
) {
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

        /** Each local day from [from] to [to] that has a total, in kcal, by Health Connect's
         * aggregate: today only up to now ([spans]), since the aggregate fills every stretch no
         * record covers with its own resting estimate, and a day with no watch on still has one. */
        fun daily(from: LocalDate, to: LocalDate): Map<LocalDate, Double>

        /** The days from [from] to [to] that hold at least one total-calories record an app
         * wrote (the watch's, through Google Health), as opposed to Health Connect's estimate. */
        fun recorded(from: LocalDate, to: LocalDate): Set<LocalDate>

        /** Every sleep session that ends from the start of [from] to the end of [to], local time,
         * read whole (paged). One that started the evening before [from] is included. */
        fun sleep(from: LocalDate, to: LocalDate): List<Sleep>

        /** Each local day from [from] to [to] with heart-rate figures, by whichever of resting and
         * all-day heart rate the owner has granted; a day with no reading is absent. With all-day
         * heart rate held, each from [slicesFrom] on also carries its [SAMPLE_MINUTES]-minute
         * averages, which draw the night sheet's and the day's heart lines. */
        fun heart(from: LocalDate, to: LocalDate, slicesFrom: LocalDate): Map<LocalDate, Heart>
    }

    /** A sleep session, with Health Connect's own stage codes ([STAGES]). */
    data class Sleep(
        val id: String,
        val start: Instant,
        val end: Instant,
        val endOffset: ZoneOffset?,
        val stages: List<Stage>,
        val origin: String,
    )

    data class Stage(val start: Instant, val end: Instant, val type: Int)

    /** The two requests a daily read makes ([spans]): whole past local days, and today so far. */
    data class Spans(val days: Pair<LocalDate, LocalDate>?, val today: Pair<LocalDateTime, LocalDateTime>?)

    /** A day's beats per minute: the resting average and the all-day low, average and high. `samples`
     * is null when the day's slices were not read, so the box keeps the ones it has (a backfill
     * chunk reads none), and empty when they were read and the watch had none. */
    data class Heart(
        val resting: Double?,
        val min: Double?,
        val avg: Double?,
        val max: Double?,
        val samples: List<Sample>? = null,
    )

    /** The average of one slice of the day, stamped with the slice's start. */
    data class Sample(val at: Instant, val bpm: Double)

    /** A total-calories record, for the Trail's per-origin figures. */
    data class Burn(val origin: String, val start: Instant, val end: Instant, val kcal: Double)

    /** A record of any type as the resolution probe needs it: who wrote it, its span (an instant
     * record's start and end are its time), and the time of each sample a series record holds. */
    data class Probed(val origin: String, val start: Instant, val end: Instant, val points: List<Instant> = emptyList())

    /** How finely one record type arrives ([resolution]): `points` is the samples of series records,
     * else the records; the gaps, in whole seconds, are between consecutive points by time, of the
     * origin with the most records alone, since a second app writing the same type would interleave
     * its own and read as finer than either. */
    data class Resolution(
        val records: Int,
        val points: Int,
        val gapMin: Long?,
        val gapMedian: Long?,
        val gapP90: Long?,
        val spanMedian: Long?,
        val origins: Map<String, Int>,
    )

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
                    .put("types", types(emptySet()))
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
                val totals = runCatching { source.daily(from, to) }.getOrElse { return failed(UNREADABLE) }
                totals.filterKeys { it in worn }.toSortedMap().forEach { (day, kcal) ->
                    // A stray reading outside the range asked for, or a figure no body burns, is
                    // left here rather than handed to a box that would refuse the whole sync.
                    if (day < from || day > to || !kcal.isFinite() || kcal < 0 || kcal > MAX_KCAL) return@forEach
                    days.put(JSONObject().put("date", day.toString()).put("kcal", (kcal * 10).roundToLong() / 10.0))
                }
                ok().put("days", days)
            }
            "health.sleep" -> {
                if (available != Availability.READY) return failed(available.name)
                val (from, to) = range(args) ?: return failed(BAD_RANGE)
                if (SLEEP !in source.granted()) return failed(NOT_GRANTED)
                val read = runCatching { source.sleep(from, to) }.getOrElse { return failed(UNREADABLE) }
                ok().put("sessions", sessions(read, from, to))
            }
            "health.heart" -> {
                if (available != Availability.READY) return failed(available.name)
                val (from, to) = range(args) ?: return failed(BAD_RANGE)
                if (HEART_READS.none { it in source.granted() }) return failed(NOT_GRANTED)
                // A day of minutes is 1,440 slices, so a routine sync carries only the days a late
                // watch sync can still change; the page asks for `all` once, a week at a time.
                val slicesFrom = if (args.optString("minutes") == MINUTES_ALL) {
                    from
                } else {
                    maxOf(from, today().minusDays(RECENT_SLICE_DAYS - 1))
                }
                val read = runCatching { source.heart(from, to, slicesFrom) }.getOrElse { return failed(UNREADABLE) }
                val days = JSONArray()
                read.toSortedMap().forEach { (day, heart) ->
                    if (day < from || day > to) return@forEach
                    val figures = listOf("resting" to heart.resting, "min" to heart.min, "avg" to heart.avg, "max" to heart.max)
                        .mapNotNull { (k, v) -> bpm(v)?.let { k to it } }
                    val samples = heart.samples?.let(::samples)
                    // A day with nothing a body could beat at is left out, never sent as a padded day.
                    if (figures.isEmpty() && (samples == null || samples.length() == 0)) return@forEach
                    val o = JSONObject().put("date", day.toString())
                    figures.forEach { (k, v) -> o.put(k, v) }
                    if (samples != null) o.put("samples", samples)
                    days.put(o)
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
        // `minutes`: this app reads heart rate by the minute and takes `minutes: all`, so the page
        // fills the stored days' lines once; an older app's would only be its 5-minute ones again.
        return o.put("granted", calories).put("scope", scope).put("history", HISTORY in held).put("types", types(held))
            .put("minutes", true)
    }

    /** The sessions whose night (the local day each ended on, by its own offset when it has one)
     * lies in the window, in the box's shape. One the box would refuse, and so refuse the whole
     * sync for, is left here instead: no length, over a day, or an id or origin past its bound. */
    private fun sessions(read: List<Sleep>, from: LocalDate, to: LocalDate): JSONArray {
        val out = JSONArray()
        read.sortedBy { it.end }.forEach { s ->
            val night = s.end.atOffset(s.endOffset ?: zone().rules.getOffset(s.end)).toLocalDate()
            if (night < from || night > to) return@forEach
            if (!s.end.isAfter(s.start) || s.end.isAfter(s.start.plus(MAX_SESSION))) return@forEach
            if (s.id.isBlank() || s.id.length > MAX_TEXT) return@forEach
            val stages = JSONArray()
            s.stages.filter { it.end.isAfter(it.start) }.sortedBy { it.start }.take(MAX_STAGES).forEach {
                stages.put(
                    JSONObject().put("start", it.start.toString()).put("end", it.end.toString())
                        .put("stage", STAGES[it.type] ?: UNKNOWN_STAGE),
                )
            }
            val session = JSONObject().put("id", s.id).put("night", night.toString())
                .put("start", s.start.toString()).put("end", s.end.toString()).put("stages", stages)
            if (s.origin.isNotBlank() && s.origin.length <= MAX_TEXT) session.put("source", s.origin)
            out.put(session)
        }
        return out
    }

    /** A day's slices as `[epoch second, bpm]` pairs, in time order, each slice once: a slice no
     * heart beats at is dropped, and past the box's [MAX_SAMPLES] the rest are. */
    private fun samples(read: List<Sample>): JSONArray {
        val out = JSONArray()
        read.distinctBy { it.at }.sortedBy { it.at }.forEach { s ->
            val v = bpm(s.bpm) ?: return@forEach
            if (out.length() < MAX_SAMPLES) out.put(JSONArray().put(s.at.epochSecond).put(v.roundToLong()))
        }
        return out
    }

    /** A figure the box keeps, to a tenth, or null for one no heart beats at. */
    private fun bpm(v: Double?): Double? =
        v?.takeIf { it.isFinite() && it in MIN_BPM..MAX_BPM }?.let { (it * 10).roundToLong() / 10.0 }

    /** Which of the reads the page syncs are held, so a type turned off is skipped, not synced empty. */
    private fun types(held: Set<String>) = JSONObject()
        .put("burned", CALORIES in held)
        .put("sleep", SLEEP in held)
        .put("heart", HEART_READS.any { it in held })

    private fun ok() = JSONObject().put("ok", true)

    private fun failed(fix: String) = JSONObject().put("ok", false).put("fix", fix)

    companion object {
        /** What the page asks `capabilities()` for. */
        const val CAPABILITY = "health.v1"
        val CALLS = setOf("health.status", "health.request", "health.daily", "health.sleep", "health.heart")
        const val UNKNOWN = "UNKNOWN_CALL"
        const val BAD_RANGE = "BAD_RANGE"
        const val NOT_GRANTED = "NOT_GRANTED"
        const val UNVERIFIED = "UNVERIFIED"
        const val UNREADABLE = "UNREADABLE"
        const val ALL = "all"
        const val PARTIAL = "partial"
        const val NONE = "none"

        private const val P = "android.permission.health."
        const val CALORIES = "${P}READ_TOTAL_CALORIES_BURNED"
        /** Older than the 30 days before the first grant, for when other types are integrated. */
        const val HISTORY = "${P}READ_HEALTH_DATA_HISTORY"
        const val SLEEP = "${P}READ_SLEEP"
        const val HEART_RATE = "${P}READ_HEART_RATE"
        const val RESTING_HEART_RATE = "${P}READ_RESTING_HEART_RATE"
        val HEART_READS = listOf(RESTING_HEART_RATE, HEART_RATE)

        /** Health Connect's `SleepSessionRecord.STAGE_TYPE_*` codes, by the box's names for them. */
        val STAGES = mapOf(
            0 to "unknown", 1 to "awake", 2 to "sleeping", 3 to "out_of_bed",
            4 to "light", 5 to "deep", 6 to "rem", 7 to "awake_in_bed",
        )
        const val UNKNOWN_STAGE = "unknown"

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
        /** What a daily read asks Health Connect, cut at [now] (local): the whole local days from
         * [from] to the day before today (`null` when none), and today from its midnight to [now]
         * (`null` when today is outside the span or the day is not a moment old). Health Connect's
         * aggregate fills every stretch of its range that no record covers with resting energy it
         * derives (AOSP `TotalCaloriesBurnedRecordHelper.deriveAggregate`), so a range ending at
         * midnight counts tonight's burn by afternoon; a past day's fill is a gap the watch missed
         * (charging, off the wrist), which Google Health counts too. A day after today is never
         * asked: it would be padding alone. One [now] cuts both, so a read across midnight agrees. */
        fun spans(from: LocalDate, to: LocalDate, now: LocalDateTime): Spans {
            val today = now.toLocalDate()
            val lastPast = minOf(to, today.minusDays(1))
            val midnight = today.atStartOfDay()
            return Spans(
                days = if (from <= lastPast) from to lastPast else null,
                today = if (today in from..to && now.isAfter(midnight)) midnight to now else null,
            )
        }

        /** Each origin's kcal of [records] inside [start] to [end], a record partly inside counted by
         * its share of time there: what the watch app wrote, beside the aggregate in the Trail. */
        fun originKcal(records: List<Burn>, start: Instant, end: Instant): Map<String, Double> {
            val out = sortedMapOf<String, Double>()
            records.forEach { r ->
                if (!r.kcal.isFinite() || r.kcal < 0) return@forEach
                val share = if (!r.end.isAfter(r.start)) {
                    if (r.start >= start && r.start < end) 1.0 else 0.0
                } else {
                    val inside = Duration.between(maxOf(r.start, start), minOf(r.end, end))
                    if (inside.isNegative) 0.0 else inside.toNanos() / Duration.between(r.start, r.end).toNanos().toDouble()
                }
                if (share > 0) out[r.origin] = (out[r.origin] ?: 0.0) + r.kcal * share
            }
            return out
        }

        /** An origin as a Trail field name the box's scrub keeps: it replaces anything shaped like a
         * host name, which a dotted package is. */
        fun originKey(origin: String) = "o:" + origin.replace('.', ':')

        /** How finely [records] arrive. The question is what the watch app writes to Health Connect,
         * which no documentation answers (2026-12-27: the night line was 5-minute averages and the
         * Google Health app's was finer), so it is measured on the phone and read from the Trail. */
        fun resolution(records: List<Probed>): Resolution {
            val origins = records.groupingBy { it.origin }.eachCount().toSortedMap()
            val top = origins.maxByOrNull { it.value }?.key
            val own = records.filter { it.origin == top }
            val series = own.any { it.points.isNotEmpty() }
            val times = (if (series) own.flatMap { it.points } else own.map { it.start }).sorted()
            val gaps = times.zipWithNext { a, b -> Duration.between(a, b).seconds }.sorted()
            val spans = records.map { Duration.between(it.start, it.end).seconds.coerceAtLeast(0) }.sorted()
            return Resolution(
                records = records.size,
                points = times.size,
                gapMin = gaps.firstOrNull(),
                gapMedian = quantile(gaps, 0.5),
                gapP90 = quantile(gaps, 0.9),
                spanMedian = quantile(spans, 0.5),
                origins = origins,
            )
        }

        private fun quantile(sorted: List<Long>, q: Double): Long? =
            if (sorted.isEmpty()) null else sorted[((sorted.size - 1) * q).roundToLong().toInt()]

        /** A probe reads the last day, at most this often, so a page left open does not fill the
         * Trail with a line per type every sync. */
        val PROBE_WINDOW: Duration = Duration.ofHours(24)
        val PROBE_EVERY: Duration = Duration.ofHours(1)

        /** The box keeps at most this many days in one sync, and no more than this per day. */
        const val MAX_DAYS = 400L
        const val MAX_KCAL = 20_000.0
        /** The box's bounds on a sleep session and a heart-rate figure (`api/food.py`). */
        const val MAX_STAGES = 300
        const val MAX_TEXT = 200
        val MAX_SESSION: Duration = Duration.ofHours(24)
        const val MIN_BPM = 20.0
        const val MAX_BPM = 250.0
        /** The heart lines: slices this long, the Google Health app's own line being finer still
         * (2026-12-28 `health.probe`: a sample every 2 s); on a routine sync the last this many days
         * only, unless the page asks for [MINUTES_ALL]; and no more slices on a day than a day of
         * minutes. */
        const val SAMPLE_MINUTES = 1L
        const val RECENT_SLICE_DAYS = 3L
        const val MINUTES_ALL = "all"
        const val MAX_SAMPLES = 1440
    }
}
