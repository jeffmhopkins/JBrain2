package com.jbrain.app.health

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.TotalCaloriesBurnedRecord
import androidx.health.connect.client.request.AggregateGroupByPeriodRequest
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import com.jbrain.app.Trail
import java.time.LocalDate
import java.time.Period
import java.time.ZoneId
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking

/** [HealthBridge.Source] on the phone's own Health Connect. Read only, and only total calories
 * burned: the one permission the manifest names. Called on the bridge's worker thread, so its
 * suspending calls are waited on there. */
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

    override fun granted() = runBlocking { client.permissionController.getGrantedPermissions() }.containsAll(PERMISSIONS)

    override fun request(): Boolean {
        val answer = CompletableFuture<Set<String>>()
        pending = answer
        pendingSince = SystemClock.elapsedRealtime()
        main.post { ask(PERMISSIONS) { answer.complete(it) } }
        val got = runCatching { answer.get(ANSWER_MINUTES, TimeUnit.MINUTES) }.getOrDefault(emptySet())
        if (pending === answer) pending = null
        val granted = got.containsAll(PERMISSIONS) || granted()
        Trail.of(context).note("health.request", "granted" to granted)
        return granted
    }

    override fun daily(from: LocalDate, to: LocalDate): Map<LocalDate, Double> {
        // Local times, so Health Connect cuts the days on the phone's own clock, as the page does.
        val request = AggregateGroupByPeriodRequest(
            metrics = setOf(TotalCaloriesBurnedRecord.ENERGY_TOTAL),
            timeRangeFilter = TimeRangeFilter.between(from.atStartOfDay(), to.plusDays(1).atStartOfDay()),
            timeRangeSlicer = Period.ofDays(1),
        )
        val groups = runBlocking { client.aggregateGroupByPeriod(request) }
        return groups.mapNotNull { group ->
            group.result[TotalCaloriesBurnedRecord.ENERGY_TOTAL]?.let { group.startTime.toLocalDate() to it.inKilocalories }
        }.toMap()
    }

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

    /** Origins that are no watch: this app (it writes nothing, but would not count) and the platform. */
    private val notWorn = setOf(this.context.packageName, "android")

    companion object {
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

        private const val PAGE_SIZE = 1000
        private const val MAX_PAGES = 500
        val PERMISSIONS = setOf(HealthPermission.getReadPermission(TotalCaloriesBurnedRecord::class))
        /** Health Connect's screen is the owner's to answer; a phone left on it stops waiting. */
        private const val ANSWER_MINUTES = 5L
    }
}
