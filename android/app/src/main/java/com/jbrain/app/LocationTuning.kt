package com.jbrain.app

import com.jbrain.boxlink.Tuning

/** The location service's numbers, as the box tunes them (backend `device_tuning.PHONE`), each
 * kept within bounds that leave the phone working: never sampling faster than every second, never
 * silent for more than hours. Unknown or out of bounds, the value built in here is used. */
class LocationTuning(t: Tuning) {
    val movingIntervalMs = t.long("location.moving_interval_ms", 5_000, 1_000, 10 * MINUTE)
    val stillIntervalMs = t.long("location.still_interval_ms", 15 * MINUTE, MINUTE, 60 * MINUTE)
    val enterMovingM = t.double("location.enter_moving_m", 30.0, 5.0, 1_000.0)
    val stillRadiusM = t.double("location.still_radius_m", 20.0, 5.0, 500.0)
    val stillAfterMs = t.long("location.still_after_ms", 5 * MINUTE, 30_000, 60 * MINUTE)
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
        maxAccuracyM = maxAccuracyM.toDouble(),
    )

    private companion object {
        const val MINUTE = 60_000L
    }
}
