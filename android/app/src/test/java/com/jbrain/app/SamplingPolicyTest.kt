package com.jbrain.app

import org.junit.Assert.assertEquals
import org.junit.Test

class SamplingPolicyTest {
    private val base = 40.0 to -74.0

    /** A point [metresNorth] north of base. Uses the nominal ~111,320 m/deg; the
     * policy's haversine yields ~111,195 m/deg, so true distances run ~0.1% under
     * the labels — every threshold below is chosen with margin, never on the edge. */
    private fun north(metresNorth: Double): Pair<Double, Double> =
        (base.first + metresNorth / 111_320.0) to base.second

    @Test
    fun startsMovingWithDenseParams() {
        val p = SamplingPolicy()
        val params = p.onFix(base.first, base.second, atMs = 0)
        assertEquals(Motion.MOVING, p.motion)
        assertEquals(p.movingParams, params)
        assertEquals(5_000L, params.intervalMs)
        // No floor: a stopped phone keeps reporting, which is how it is seen to settle.
        assertEquals(0f, params.displacementM)
    }

    @Test
    fun settlesToStationaryAfterHoldingStill() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0)
        // Same spot five minutes later -> stationary, with the relaxed params.
        val params = p.onFix(base.first, base.second, atMs = 300_000)
        assertEquals(Motion.STATIONARY, p.motion)
        assertEquals(p.stationaryParams, params)
        // Still a fix each heartbeat, however still: a distance floor would send none at all.
        assertEquals(15 * 60 * 1000L, params.intervalMs)
        assertEquals(0f, params.displacementM)
    }

    @Test
    fun parkedJitterDoesNotFlapBackToMoving() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0)
        p.onFix(base.first, base.second, atMs = 300_000) // -> STATIONARY
        // A 10 m jitter (inside the 20 m still radius) keeps it stationary.
        val (jLat, jLon) = north(10.0)
        p.onFix(jLat, jLon, atMs = 310_000)
        assertEquals(Motion.STATIONARY, p.motion)
    }

    @Test
    fun realMovementWakesItBackToMoving() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0)
        p.onFix(base.first, base.second, atMs = 300_000) // -> STATIONARY
        // A 50 m jump exceeds the 30 m enter-moving threshold.
        val (mLat, mLon) = north(50.0)
        val params = p.onFix(mLat, mLon, atMs = 310_000)
        assertEquals(Motion.MOVING, p.motion)
        assertEquals(p.movingParams, params)
    }

    @Test
    fun staysMovingWhileTravelling() {
        val p = SamplingPolicy()
        var t = 0L
        // Each step is 50 m further north, 5 s apart — never settles.
        for (m in 0..200 step 50) {
            val (lat, lon) = north(m.toDouble())
            p.onFix(lat, lon, atMs = t)
            t += 5_000
        }
        assertEquals(Motion.MOVING, p.motion)
    }

    @Test
    fun slowDriftBeyondTheStillRadiusKeepsItMoving() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0)
        // Creep 25 m (past the 20 m still radius, under the 30 m wake) every 90 s:
        // the still-timer keeps resetting, so it never settles to stationary.
        var t = 0L
        for (step in 1..4) {
            t += 90_000
            val (lat, lon) = north(25.0 * step)
            p.onFix(lat, lon, atMs = t)
        }
        assertEquals(Motion.MOVING, p.motion)
    }

    @Test
    fun aStopAtALightDoesNotSettle() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0)
        // Three minutes held still, longer than most lights: still dense.
        for (t in 5_000L..180_000L step 5_000L) p.onFix(base.first, base.second, atMs = t)
        assertEquals(Motion.MOVING, p.motion)
    }

    @Test
    fun theMotionSensorWakesAStillPhoneAtOnce() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0)
        p.onFix(base.first, base.second, atMs = 300_000) // -> STATIONARY
        assertEquals(p.movingParams, p.onMotion())
        assertEquals(Motion.MOVING, p.motion)
        // The next fix re-anchors where the phone now is: it stays moving until it has held
        // still there for the full settle time, measured from that fix, not the old anchor.
        val (lat, lon) = north(5.0)
        assertEquals(p.movingParams, p.onFix(lat, lon, atMs = 305_000))
        p.onFix(lat, lon, atMs = 600_000)
        assertEquals(Motion.MOVING, p.motion)
        p.onFix(lat, lon, atMs = 605_000)
        assertEquals(Motion.STATIONARY, p.motion)
    }

    @Test
    fun aFalseWakeSettlesAfterOneSettleTime() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0)
        p.onFix(base.first, base.second, atMs = 300_000) // -> STATIONARY
        p.onMotion() // walked across the room
        // Fixes keep coming at the same spot; five minutes of them settle it again, for good.
        for (t in 305_000L..605_000L step 5_000L) p.onFix(base.first, base.second, atMs = t)
        assertEquals(Motion.STATIONARY, p.motion)
        p.onFix(base.first, base.second, atMs = 1_505_000) // the next heartbeat
        assertEquals(Motion.STATIONARY, p.motion)
    }
}
