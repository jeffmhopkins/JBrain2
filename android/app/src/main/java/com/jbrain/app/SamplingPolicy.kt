package com.jbrain.app

import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/** The location-update cadence asked of the provider: report at most every
 * [intervalMs] and only after [displacementM] of travel. */
data class RequestParams(val intervalMs: Long, val displacementM: Float)

enum class Motion { MOVING, STATIONARY }

/**
 * Decides the sampling cadence from the phone's recent movement so a moving device
 * gets a dense trail (a fix every 5 s) while a parked one relaxes to the heartbeat: a fix every
 * 15 minutes, with no distance floor, so the box keeps hearing where a still phone is. A
 * floor there meant a phone on a desk sent nothing for hours and the box drew "no signal"
 * (owner, 2026-12-23: a reminder's answer was an hour old). The
 * framework displacement filter alone can't tell GPS jitter / slow drift from real
 * motion, so this adds hysteresis around a "still anchor": it takes [enterMovingM] of
 * travel to wake to MOVING, and [stillAfterMs] held within [stillRadiusM] to settle
 * back to STATIONARY — so a parked phone's jitter never flaps the state.
 *
 * A still phone hears from the provider only once a heartbeat, so a fix can't be what
 * wakes it: a stop at a light that settled it would hide the next leg of the drive for a
 * whole heartbeat (owner, 2026-12-24: three 7-minute straight lines on one trip, each
 * after a two-minute stop). The caller watches the motion sensor while still and calls
 * [onMotion]. [stillAfterMs] is longer than a red light, so a stop seldom settles at all.
 * The sensor wakes it within seconds of any movement, the phone picked up from a table too, so
 * a wake that hasn't left the spot settles again after only [wakeSettleMs]: a minute of GPS for
 * a phone that went nowhere, against the five a real stop waits.
 * Moving has no distance floor: a floor holds back every fix from a phone that stopped, and
 * a phone that sends nothing can never be seen to settle, so a false wake would keep the
 * GPS on for good.
 *
 * Pure and framework-agnostic (no Android types), so it is JVM-unit-tested. Feed it
 * each ACCURACY-FILTERED fix; the returned params change only on a state transition,
 * which is the caller's cue to re-request location updates.
 */
class SamplingPolicy(
    val movingParams: RequestParams = RequestParams(5_000L, 0f),
    val stationaryParams: RequestParams = RequestParams(15 * 60 * 1000L, 0f),
    private val enterMovingM: Double = 30.0,
    private val stillRadiusM: Double = 20.0,
    private val stillAfterMs: Long = 5 * 60_000L,
    private val wakeSettleMs: Long = 60_000L,
    private val maxAccuracyM: Double = FixGate.MAX_ACCURACY_M.toDouble(),
) {
    var motion: Motion = Motion.MOVING
        private set

    // The point we measure stillness against, and when we began holding near it.
    private var anchorLat = 0.0
    private var anchorLon = 0.0
    private var anchorAccM = 0.0
    private var anchorSinceMs = 0L
    private var hasAnchor = false
    // Woken by the motion sensor and not yet seen to leave the spot it woke at.
    private var probing = false

    /** Feed every fix (epoch ms), the ones too poor to keep as well, with its accuracy radius;
     * returns the desired request params for the resulting motion state. It starts MOVING so
     * the initial trail is dense. Both radii grow to the error of the anchor and the fix
     * together: indoors a still phone's fixes scatter 20-50 m, or come too poor to keep, and
     * measured against the bare radii it would never be seen to settle and the GPS would stay
     * on. Waking stays precise where the fixes are; the motion sensor covers the rest. */
    fun onFix(lat: Double, lon: Double, atMs: Long, accuracyM: Double = 0.0): RequestParams {
        if (!hasAnchor) {
            resetAnchor(lat, lon, atMs, accuracyM)
            return params()
        }
        val dist = haversineM(anchorLat, anchorLon, lat, lon)
        // A coarse network fix (hundreds of meters) must not make a slow walk look still: each
        // side counts for at most the gate's radius, and the anchor sharpens as better fixes come.
        val fixAccM = accuracyM.coerceAtMost(maxAccuracyM)
        val error = anchorAccM + fixAccM
        when {
            // Clearly left the anchor area — moving; re-anchor here.
            dist > maxOf(enterMovingM, error) -> {
                motion = Motion.MOVING
                probing = false
                resetAnchor(lat, lon, atMs, accuracyM)
            }
            // Drifting inside the dead-band: while moving, push the anchor forward so
            // the still-timer only accrues once genuinely settled. While stationary,
            // hold (hysteresis) — only enterMovingM wakes it.
            dist > maxOf(stillRadiusM, error) -> {
                if (motion == Motion.MOVING) {
                    // Past the still radius is a move, if a slow one: a car creeping out of a lot.
                    probing = false
                    resetAnchor(lat, lon, atMs, accuracyM)
                }
            }
            // Held within the still radius: once long enough, settle to stationary.
            else -> {
                // A sharper fix inside the anchor's own error becomes the anchor, keeping the
                // still-timer: a coarse anchor marked precise would read the true spot as moved
                // away. Each step is inside a shrinking error, so a walk can't creep it far.
                if (fixAccM < anchorAccM && dist <= anchorAccM) {
                    anchorLat = lat
                    anchorLon = lon
                    anchorAccM = fixAccM
                }
                val settleMs = if (probing) wakeSettleMs else stillAfterMs
                if (motion == Motion.MOVING && atMs - anchorSinceMs >= settleMs) {
                    motion = Motion.STATIONARY
                    probing = false
                }
            }
        }
        return params()
    }

    /** The motion sensor saw the phone start to move: dense again at once, re-anchored at the
     * next fix, since the still anchor is where it no longer is. Until a fix leaves that spot it
     * settles after [wakeSettleMs], since it may only have been picked up. */
    fun onMotion(): RequestParams {
        motion = Motion.MOVING
        probing = true
        hasAnchor = false
        return params()
    }

    fun params(): RequestParams = if (motion == Motion.MOVING) movingParams else stationaryParams

    private fun resetAnchor(lat: Double, lon: Double, atMs: Long, accuracyM: Double) {
        anchorAccM = accuracyM.coerceAtMost(maxAccuracyM)
        anchorLat = lat
        anchorLon = lon
        anchorSinceMs = atMs
        hasAnchor = true
    }

    private fun haversineM(lat1: Double, lon1: Double, lat2: Double, lon2: Double): Double {
        val r = 6_371_000.0 // mean Earth radius, meters
        val dLat = Math.toRadians(lat2 - lat1)
        val dLon = Math.toRadians(lon2 - lon1)
        val a = sin(dLat / 2) * sin(dLat / 2) +
            cos(Math.toRadians(lat1)) * cos(Math.toRadians(lat2)) * sin(dLon / 2) * sin(dLon / 2)
        return 2 * r * atan2(sqrt(a), sqrt(1 - a))
    }
}
