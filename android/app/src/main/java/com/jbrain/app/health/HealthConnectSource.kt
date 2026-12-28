package com.jbrain.app.health

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.HealthConnectFeatures
import androidx.health.connect.client.feature.ExperimentalMindfulnessSessionApi
import androidx.health.connect.client.feature.ExperimentalPersonalHealthRecordApi
import androidx.health.connect.client.aggregate.AggregateMetric
import androidx.health.connect.client.records.ActiveCaloriesBurnedRecord
import androidx.health.connect.client.records.BasalMetabolicRateRecord
import androidx.health.connect.client.records.BodyFatRecord
import androidx.health.connect.client.records.DistanceRecord
import androidx.health.connect.client.records.ElevationGainedRecord
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.FloorsClimbedRecord
import androidx.health.connect.client.records.HeartRateRecord
import androidx.health.connect.client.records.HeartRateVariabilityRmssdRecord
import androidx.health.connect.client.records.OxygenSaturationRecord
import androidx.health.connect.client.records.PowerRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.RespiratoryRateRecord
import androidx.health.connect.client.records.RestingHeartRateRecord
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.SpeedRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.records.TotalCaloriesBurnedRecord
import androidx.health.connect.client.records.Vo2MaxRecord
import androidx.health.connect.client.records.WeightRecord
import androidx.health.connect.client.request.AggregateGroupByDurationRequest
import androidx.health.connect.client.request.AggregateGroupByPeriodRequest
import androidx.health.connect.client.request.AggregateRequest
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import com.jbrain.app.Trail
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.Period
import java.time.ZoneId
import java.util.concurrent.CompletableFuture
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlin.math.roundToLong
import kotlin.reflect.KClass
import kotlinx.coroutines.runBlocking

/** [HealthBridge.Source] on the phone's own Health Connect. Read only: it may ask for every type
 * ([HealthBridge.ALL_READS]), but reads only total calories burned, sleep and heart rate. Called on
 * the bridge's health thread, so its suspending calls are waited on there. */
class HealthConnectSource(
    context: Context,
    /** Shows Health Connect's permission screen from the activity and hands back what it granted. */
    private val ask: (Set<String>, (Set<String>) -> Unit) -> Unit,
) : HealthBridge.Source {
    private val context = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val client by lazy { HealthConnectClient.getOrCreate(this.context) }

    override fun availability() = when (HealthConnectClient.getSdkStatus(context)) {
        HealthConnectClient.SDK_AVAILABLE -> HealthBridge.Availability.READY
        HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED -> HealthBridge.Availability.UPDATE_REQUIRED
        else -> HealthBridge.Availability.NOT_INSTALLED
    }

    override fun granted(): Set<String> = runBlocking { client.permissionController.getGrantedPermissions() }

    @OptIn(ExperimentalMindfulnessSessionApi::class, ExperimentalPersonalHealthRecordApi::class)
    override fun offered(): Set<String> {
        val features = client.features
        fun has(feature: Int) = features.getFeatureStatus(feature) == HealthConnectFeatures.FEATURE_STATUS_AVAILABLE
        val gated = mapOf(
            HealthBridge.Gated.SKIN_TEMPERATURE to HealthConnectFeatures.FEATURE_SKIN_TEMPERATURE,
            HealthBridge.Gated.PLANNED_EXERCISE to HealthConnectFeatures.FEATURE_PLANNED_EXERCISE,
            HealthBridge.Gated.MINDFULNESS to HealthConnectFeatures.FEATURE_MINDFULNESS_SESSION,
            HealthBridge.Gated.DATA_HISTORY to HealthConnectFeatures.FEATURE_READ_HEALTH_DATA_HISTORY,
            HealthBridge.Gated.HEALTH_RECORDS to HealthConnectFeatures.FEATURE_PERSONAL_HEALTH_RECORD,
        )
        return HealthBridge.CORE_READS.toSet() + gated.filterValues(::has).keys.flatMap { it.reads }
    }

    override fun request(permissions: Set<String>) {
        val answer = CompletableFuture<Set<String>>()
        pending = answer
        pendingSince = SystemClock.elapsedRealtime()
        main.post { ask(permissions) { answer.complete(it) } }
        runCatching { answer.get(ANSWER_MINUTES, TimeUnit.MINUTES) }
        if (pending === answer) pending = null
        // What the screen said is read back from Health Connect, which holds the answer either way.
        val held = granted()
        Trail.of(context).note(
            "health.request",
            "calories" to (HealthBridge.CALORIES in held),
            "held" to held.count { it in HealthBridge.ALL_READS },
            "asked" to permissions.size,
        )
    }

    override fun daily(from: LocalDate, to: LocalDate): Map<LocalDate, Double> {
        val zone = ZoneId.systemDefault()
        // Health Connect's aggregate, whose basal fill of a watch's gaps Google Health counts too,
        // but never past now: today's range ending at midnight counted the evening's resting burn
        // by afternoon (2026-12-27, ~460 kcal over the watch). Local times throughout, so Health
        // Connect cuts the days on the phone's own clock, as the page does.
        val spans = HealthBridge.spans(from, to, LocalDateTime.now(zone))
        val out = mutableMapOf<LocalDate, Double>()
        spans.days?.let { (first, last) ->
            val request = AggregateGroupByPeriodRequest(
                metrics = setOf(TotalCaloriesBurnedRecord.ENERGY_TOTAL),
                timeRangeFilter = TimeRangeFilter.between(first.atStartOfDay(), last.plusDays(1).atStartOfDay()),
                timeRangeSlicer = Period.ofDays(1),
            )
            runBlocking { client.aggregateGroupByPeriod(request) }.forEach { group ->
                group.result[TotalCaloriesBurnedRecord.ENERGY_TOTAL]?.let { out[group.startTime.toLocalDate()] = it.inKilocalories }
            }
        }
        spans.today?.let { (midnight, now) ->
            val toNow = total(TimeRangeFilter.between(midnight, now))
            if (toNow != null) out[midnight.toLocalDate()] = toNow
            // Never the reason a sync fails: it only explains the figure.
            runCatching { trace(midnight, now, toNow, zone) }
                .onFailure { Trail.of(context).failed("health.burned", it) }
            probeSoon()
        }
        return out
    }

    /** A `health.probe` line per held type in [probes] at most every [HealthBridge.PROBE_EVERY]:
     * how many records and samples the last [HealthBridge.PROBE_WINDOW] holds and the gaps between
     * them, so how finely the watch app writes each type is read from `GET /api/debug/phone-logs
     * ?event=health.probe` rather than guessed. Never the reason a sync fails. */
    private fun probeSoon() {
        val now = SystemClock.elapsedRealtime()
        val last = lastProbe
        if (last != null && now - last < HealthBridge.PROBE_EVERY.toMillis()) return
        lastProbe = now
        // Its own thread: a day of every type is many reads, and the sync's answer waits on none.
        probing.execute { runCatching { probe() } }
    }

    private fun probe() {
        val held = granted()
        val end = Instant.now()
        val start = end.minus(HealthBridge.PROBE_WINDOW)
        val trail = Trail.of(context)
        probes.filterKeys { "${PERMISSION}$it" in held }.forEach { (name, probed) ->
            runCatching {
                val r = HealthBridge.resolution(probed.read(start, end))
                trail.note(
                    "health.probe",
                    "type" to name,
                    "records" to r.records,
                    "points" to r.points,
                    "gap_min_s" to r.gapMin,
                    "gap_med_s" to r.gapMedian,
                    "gap_p90_s" to r.gapP90,
                    "span_med_s" to r.spanMedian,
                    "origins" to r.origins.size,
                    *r.origins.entries.take(MAX_TRAIL_ORIGINS)
                        .map { (o, n) -> HealthBridge.originKey(o) to n }.toTypedArray(),
                )
            }.onFailure { trail.failed("health.probe", it, "type" to name) }
        }
    }

    private fun <T : Record> readAll(type: KClass<T>, start: Instant, end: Instant): List<T> {
        val out = mutableListOf<T>()
        var token: String? = null
        var pages = 0
        do {
            val request = ReadRecordsRequest(type, TimeRangeFilter.between(start, end), pageSize = PAGE_SIZE, pageToken = token)
            val page = runBlocking { client.readRecords(request) }
            out += page.records
            token = page.pageToken?.takeIf { it.isNotEmpty() }
            check(++pages <= MAX_PROBE_PAGES) { "too many pages of ${type.simpleName}" }
        } while (token != null)
        return out
    }

    /** One type's read for the probe. Health Connect's own interval and instant interfaces are
     * internal to it, so each record class says where its times are. */
    private inner class Probe<T : Record>(
        private val type: KClass<T>,
        private val times: (T) -> Triple<Instant, Instant, List<Instant>>,
    ) {
        fun read(start: Instant, end: Instant): List<HealthBridge.Probed> = readAll(type, start, end).map {
            val (from, to, points) = times(it)
            HealthBridge.Probed(it.metadata.dataOrigin.packageName, from, to, points)
        }
    }

    private fun <T : Record> span(type: KClass<T>, start: (T) -> Instant, end: (T) -> Instant) =
        Probe(type) { Triple(start(it), end(it), emptyList()) }

    private fun <T : Record> at(type: KClass<T>, time: (T) -> Instant) =
        Probe(type) { Triple(time(it), time(it), emptyList()) }

    /** The types a probe measures, by the suffix of their read permission: the watch's and the
     * scale's, which a feature would chart. */
    private val probes: Map<String, Probe<*>> by lazy {
        mapOf(
            "HEART_RATE" to Probe(HeartRateRecord::class) { Triple(it.startTime, it.endTime, it.samples.map { s -> s.time }) },
            "RESTING_HEART_RATE" to at(RestingHeartRateRecord::class) { it.time },
            "HEART_RATE_VARIABILITY" to at(HeartRateVariabilityRmssdRecord::class) { it.time },
            "OXYGEN_SATURATION" to at(OxygenSaturationRecord::class) { it.time },
            "RESPIRATORY_RATE" to at(RespiratoryRateRecord::class) { it.time },
            "STEPS" to span(StepsRecord::class, { it.startTime }, { it.endTime }),
            "DISTANCE" to span(DistanceRecord::class, { it.startTime }, { it.endTime }),
            "FLOORS_CLIMBED" to span(FloorsClimbedRecord::class, { it.startTime }, { it.endTime }),
            "ELEVATION_GAINED" to span(ElevationGainedRecord::class, { it.startTime }, { it.endTime }),
            "ACTIVE_CALORIES_BURNED" to span(ActiveCaloriesBurnedRecord::class, { it.startTime }, { it.endTime }),
            "TOTAL_CALORIES_BURNED" to span(TotalCaloriesBurnedRecord::class, { it.startTime }, { it.endTime }),
            "BASAL_METABOLIC_RATE" to at(BasalMetabolicRateRecord::class) { it.time },
            "SLEEP" to span(SleepSessionRecord::class, { it.startTime }, { it.endTime }),
            "EXERCISE" to span(ExerciseSessionRecord::class, { it.startTime }, { it.endTime }),
            "SPEED" to Probe(SpeedRecord::class) { Triple(it.startTime, it.endTime, it.samples.map { s -> s.time }) },
            "POWER" to Probe(PowerRecord::class) { Triple(it.startTime, it.endTime, it.samples.map { s -> s.time }) },
            "VO2_MAX" to at(Vo2MaxRecord::class) { it.time },
            "WEIGHT" to at(WeightRecord::class) { it.time },
            "BODY_FAT" to at(BodyFatRecord::class) { it.time },
        )
    }

    private fun total(filter: TimeRangeFilter): Double? = runBlocking {
        client.aggregate(AggregateRequest(setOf(TotalCaloriesBurnedRecord.ENERGY_TOTAL), filter))
    }[TotalCaloriesBurnedRecord.ENERGY_TOTAL]?.inKilocalories

    /** A `health.burned` line for today: the figure sent (the aggregate to now), the aggregate to
     * midnight that was sent before, and each app's own records so far, so the fix can be checked
     * against the watch from `GET /api/debug/phone-logs`. */
    private fun trace(midnight: LocalDateTime, now: LocalDateTime, toNow: Double?, zone: ZoneId) {
        val start = midnight.atZone(zone).toInstant()
        val end = now.atZone(zone).toInstant()
        val burns = mutableListOf<HealthBridge.Burn>()
        var token: String? = null
        var pages = 0
        do {
            val request = ReadRecordsRequest(
                TotalCaloriesBurnedRecord::class,
                TimeRangeFilter.between(start, end),
                pageSize = PAGE_SIZE,
                pageToken = token,
            )
            val page = runBlocking { client.readRecords(request) }
            page.records.mapTo(burns) {
                HealthBridge.Burn(it.metadata.dataOrigin.packageName, it.startTime, it.endTime, it.energy.inKilocalories)
            }
            token = page.pageToken?.takeIf { it.isNotEmpty() }
            check(++pages <= MAX_PAGES) { "too many pages of calories records" }
        } while (token != null)
        val toMidnight = total(TimeRangeFilter.between(midnight, midnight.plusDays(1)))
        val origins = HealthBridge.originKcal(burns, start, end)
        Trail.of(context).note(
            "health.burned",
            "day" to midnight.toLocalDate().toString(),
            "aggregate_to_now" to toNow?.let(::tenth),
            "aggregate_to_midnight" to toMidnight?.let(::tenth),
            "origins" to origins.size,
            *origins.entries.take(MAX_TRAIL_ORIGINS)
                .map { (o, kcal) -> HealthBridge.originKey(o) to tenth(kcal) }.toTypedArray(),
        )
    }

    private fun tenth(kcal: Double) = (kcal * 10).roundToLong() / 10.0

    override fun recorded(from: LocalDate, to: LocalDate): Set<LocalDate> {
        val starts = mutableListOf<HealthBridge.Start>()
        var token: String? = null
        var pages = 0
        // One paged read over the whole span: a watch writes many short records a day.
        do {
            val request = ReadRecordsRequest(
                TotalCaloriesBurnedRecord::class,
                TimeRangeFilter.between(from.atStartOfDay(), to.plusDays(1).atStartOfDay()),
                pageSize = PAGE_SIZE,
                pageToken = token,
            )
            val page = runBlocking { client.readRecords(request) }
            page.records.mapTo(starts) { HealthBridge.Start(it.metadata.dataOrigin.packageName, it.startTime, it.startZoneOffset) }
            token = page.pageToken?.takeIf { it.isNotEmpty() }
            // A span this long holds far fewer pages; past it something is wrong, and the days so far
            // would be a partial answer passed off as whole.
            check(++pages <= MAX_PAGES) { "too many pages of calories records" }
        } while (token != null)
        return HealthBridge.wornDays(starts, notWorn, ZoneId.systemDefault())
    }

    override fun sleep(from: LocalDate, to: LocalDate): List<HealthBridge.Sleep> {
        val out = mutableListOf<HealthBridge.Sleep>()
        var token: String? = null
        var pages = 0
        // From the evening before: a night that ends on [from] began the day before it. The bridge
        // keeps only the sessions whose end falls in the window.
        do {
            val request = ReadRecordsRequest(
                SleepSessionRecord::class,
                TimeRangeFilter.between(from.minusDays(1).atStartOfDay(), to.plusDays(1).atStartOfDay()),
                pageSize = PAGE_SIZE,
                pageToken = token,
            )
            val page = runBlocking { client.readRecords(request) }
            page.records.mapTo(out) { r ->
                HealthBridge.Sleep(
                    id = r.metadata.id,
                    start = r.startTime,
                    end = r.endTime,
                    endOffset = r.endZoneOffset,
                    stages = r.stages.map { HealthBridge.Stage(it.startTime, it.endTime, it.stage) },
                    origin = r.metadata.dataOrigin.packageName,
                )
            }
            token = page.pageToken?.takeIf { it.isNotEmpty() }
            check(++pages <= MAX_PAGES) { "too many pages of sleep records" }
        } while (token != null)
        return out
    }

    override fun heart(from: LocalDate, to: LocalDate): Map<LocalDate, HealthBridge.Heart> {
        val held = granted()
        // Only what is held: asking an aggregate for a type not granted fails the whole read.
        val metrics = buildSet<AggregateMetric<Long>> {
            if (HealthBridge.RESTING_HEART_RATE in held) add(RestingHeartRateRecord.BPM_AVG)
            if (HealthBridge.HEART_RATE in held) {
                add(HeartRateRecord.BPM_MIN)
                add(HeartRateRecord.BPM_AVG)
                add(HeartRateRecord.BPM_MAX)
            }
        }
        if (metrics.isEmpty()) return emptyMap()
        val request = AggregateGroupByPeriodRequest(
            metrics = metrics,
            timeRangeFilter = TimeRangeFilter.between(from.atStartOfDay(), to.plusDays(1).atStartOfDay()),
            timeRangeSlicer = Period.ofDays(1),
        )
        val groups = runBlocking { client.aggregateGroupByPeriod(request) }
        val sampled = if (HealthBridge.HEART_RATE in held) slices(from, to) else null
        return groups.associate { group ->
            val r = group.result
            val day = group.startTime.toLocalDate()
            day to HealthBridge.Heart(
                resting = r[RestingHeartRateRecord.BPM_AVG]?.toDouble(),
                min = r[HeartRateRecord.BPM_MIN]?.toDouble(),
                avg = r[HeartRateRecord.BPM_AVG]?.toDouble(),
                max = r[HeartRateRecord.BPM_MAX]?.toDouble(),
                samples = sampled?.takeIf { day in it.first }?.let { it.second[day].orEmpty() },
            )
        }
    }

    /** The [HealthBridge.SAMPLE_MINUTES]-minute averages of each day from [from] to [to] that is
     * among the last [HealthBridge.SAMPLE_DAYS] days ending today, by local day, read a week at a
     * time so no one request asks for thousands of slices. Today, not [to]: a backfill chunk ends
     * a month back and reads none. First: the days read. */
    private fun slices(from: LocalDate, to: LocalDate): Pair<Set<LocalDate>, Map<LocalDate, List<HealthBridge.Sample>>> {
        val zone = ZoneId.systemDefault()
        val first = maxOf(from, LocalDate.now(zone).minusDays(HealthBridge.SAMPLE_DAYS - 1))
        val out = mutableMapOf<LocalDate, MutableList<HealthBridge.Sample>>()
        var start = first
        while (start <= to) {
            val end = minOf(start.plusDays(WEEK), to.plusDays(1))
            val request = AggregateGroupByDurationRequest(
                metrics = setOf(HeartRateRecord.BPM_AVG),
                timeRangeFilter = TimeRangeFilter.between(
                    start.atStartOfDay(zone).toInstant(),
                    end.atStartOfDay(zone).toInstant(),
                ),
                timeRangeSlicer = Duration.ofMinutes(HealthBridge.SAMPLE_MINUTES),
            )
            runBlocking { client.aggregateGroupByDuration(request) }.forEach { group ->
                val bpm = group.result[HeartRateRecord.BPM_AVG] ?: return@forEach
                // The zone the request's day boundaries were drawn in, as the daily figures are.
                val day = group.startTime.atZone(zone).toLocalDate()
                out.getOrPut(day) { mutableListOf() } += HealthBridge.Sample(group.startTime, bpm.toDouble())
            }
            start = end
        }
        return generateSequence(first) { it.plusDays(1) }.takeWhile { it <= to }.toSet() to out
    }

    /** Origins that are no watch: this app (it writes nothing, but would not count) and the platform. */
    private val notWorn = setOf(this.context.packageName, "android")

    companion object {
        private const val WEEK = 7L

        /** The ask Health Connect's screen is answering, should the activity that showed it go. */
        @Volatile private var pending: CompletableFuture<Set<String>>? = null

        /** The app is in front again with no screen of its own in flight: an ask still waiting was
         * answered to an activity that is gone, so it reads the grant itself ([granted]). */
        fun settle() {
            // An ask made this instant has its screen still to come, and is left to it.
            if (SystemClock.elapsedRealtime() - pendingSince < SETTLE_AFTER_MS) return
            pending?.complete(emptySet())
        }

        @Volatile private var pendingSince = 0L
        private const val SETTLE_AFTER_MS = 2_000L

        /** The last probe, by the clock that does not jump; null until this process probes. */
        @Volatile private var lastProbe: Long? = null
        private val probing = Executors.newSingleThreadExecutor()
        private const val MAX_PROBE_PAGES = 50
        private const val PERMISSION = "android.permission.health.READ_"


        private const val PAGE_SIZE = 1000
        /** Origins named in the daily Trail line; the Trail keeps 16 fields a line. */
        private const val MAX_TRAIL_ORIGINS = 8
        private const val MAX_PAGES = 500
        /** Health Connect's screen is the owner's to answer; a phone left on it stops waiting. */
        private const val ANSWER_MINUTES = 5L
    }
}
