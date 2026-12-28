package com.jbrain.app

import com.jbrain.boxlink.Tuning

/** The location service's numbers, as the box tunes them (backend `device_tuning.PHONE`), each
 * kept within bounds that leave the phone working: never sampling faster than every second, never
 * silent for more than hours. Unknown or out of bounds, the value built in here is used. */
class LocationTuning(t: Tuning) {
    // The service tells moving from still only by these two differing, so moving stays the faster.
    private val moving = t.long("location.moving_interval_ms", OWN_MOVING_MS, 1_000, 10 * MINUTE)
    private val still = t.long("location.still_interval_ms", OWN_STILL_MS, MINUTE, 60 * MINUTE)
    val movingIntervalMs = if (moving < still) moving else OWN_MOVING_MS
    val stillIntervalMs = if (moving < still) still else OWN_STILL_MS
    val enterMovingM = t.double("location.enter_moving_m", 30.0, 5.0, 1_000.0)
    val stillRadiusM = t.double("location.still_radius_m", 20.0, 5.0, 500.0)
    val stillAfterMs = t.long("location.still_after_ms", 5 * MINUTE, 30_000, 60 * MINUTE)
    // A wake that went nowhere settles no later than a real stop would.
    val wakeSettleMs = t.long("location.wake_settle_ms", MINUTE, 15_000, 60 * MINUTE).coerceAtMost(stillAfterMs)
    val maxAccuracyM = t.int("location.max_accuracy_m", FixGate.MAX_ACCURACY_M, 10, 500)
    val flushMs = t.long("location.flush_ms", MINUTE, 10_000, 60 * MINUTE)
    val retryMs = t.long("location.retry_ms", 2 * MINUTE, 10_000, 60 * MINUTE)
    val drainMs = t.long("location.drain_ms", 100_000, 10_000, 60 * MINUTE)
    val heartbeatMs = t.long("location.heartbeat_ms", 15 * MINUTE, MINUTE, 6 * 60 * MINUTE)

    fun policy() = SamplingPolicy(
        movingParams = RequestParams(movingIntervalMs, 0f),
        stationaryParams = RequestParams(stillIntervalMs, 0f),
        enterMovingM = enterMovingM,
        stillRadiusM = stillRadiusM,
        stillAfterMs = stillAfterMs,
        wakeSettleMs = wakeSettleMs,
        maxAccuracyM = maxAccuracyM.toDouble(),
    )

    private companion object {
        const val MINUTE = 60_000L
        const val OWN_MOVING_MS = 5_000L
        const val OWN_STILL_MS = 15 * MINUTE
    }
}
