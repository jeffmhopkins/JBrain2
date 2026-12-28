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
        // The next fix re-anchors where the phone now is, and the drive leaves it: from then on a
        // stop needs the full settle time, measured from where it stopped.
        assertEquals(p.movingParams, p.onFix(base.first, base.second, atMs = 305_000))
        val (lat, lon) = north(200.0)
        p.onFix(lat, lon, atMs = 320_000)
        p.onFix(lat, lon, atMs = 615_000)
        assertEquals(Motion.MOVING, p.motion)
        p.onFix(lat, lon, atMs = 620_000)
        assertEquals(Motion.STATIONARY, p.motion)
    }

    @Test
    fun aWakeThatGoesNowhereSettlesWithinAMinute() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0)
        p.onFix(base.first, base.second, atMs = 300_000) // -> STATIONARY
        p.onMotion() // picked up off the table
        val (lat, lon) = north(5.0)
        for (t in 305_000L until 365_000L step 5_000L) p.onFix(lat, lon, atMs = t)
        assertEquals(Motion.MOVING, p.motion)
        p.onFix(lat, lon, atMs = 365_000)
        assertEquals(Motion.STATIONARY, p.motion)
        p.onFix(lat, lon, atMs = 1_265_000) // the next heartbeat
        assertEquals(Motion.STATIONARY, p.motion)
    }

    @Test
    fun aDriveStartedSlowlyIsNotTakenForAFalseWake() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0)
        p.onFix(base.first, base.second, atMs = 300_000) // -> STATIONARY
        p.onMotion()
        // Backing out and creeping across a lot at 1 m/s, then waiting at the exit.
        for (t in 0L..50_000L step 5_000L) {
            val (lat, lon) = north(t / 1000.0)
            p.onFix(lat, lon, atMs = 305_000 + t)
        }
        val (lat, lon) = north(50.0)
        for (t in 360_000L..600_000L step 5_000L) p.onFix(lat, lon, atMs = t)
        // Once it has left the spot it woke at, a wait is a stop like any other: five minutes.
        assertEquals(Motion.MOVING, p.motion)
    }

    @Test
    fun theWakeSettleTimeIsTunable() {
        val p = SamplingPolicy(wakeSettleMs = 30_000L)
        p.onFix(base.first, base.second, atMs = 0)
        p.onFix(base.first, base.second, atMs = 300_000)
        p.onMotion()
        p.onFix(base.first, base.second, atMs = 305_000)
        p.onFix(base.first, base.second, atMs = 335_000)
        assertEquals(Motion.STATIONARY, p.motion)
    }

    @Test
    fun indoorScatterStillSettles() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0, accuracyM = 40.0)
        // Fixes hopping 25-45 m about the spot, each ~40-60 m uncertain: within their own error,
        // so five minutes of them settle it, and the same scatter doesn't wake it again.
        val hops = listOf(25.0, -35.0, 45.0, -30.0)
        for ((i, t) in (5_000L..305_000L step 5_000L).withIndex()) {
            val (lat, lon) = north(hops[i % hops.size])
            p.onFix(lat, lon, atMs = t, accuracyM = 40.0 + 20.0 * (i % 2))
        }
        assertEquals(Motion.STATIONARY, p.motion)
        val (lat, lon) = north(-35.0)
        p.onFix(lat, lon, atMs = 1_205_000, accuracyM = 45.0)
        assertEquals(Motion.STATIONARY, p.motion)
    }

    @Test
    fun aPreciseFixFarOffStillWakesIt() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0, accuracyM = 10.0)
        p.onFix(base.first, base.second, atMs = 300_000, accuracyM = 10.0) // -> STATIONARY
        val (lat, lon) = north(60.0)
        p.onFix(lat, lon, atMs = 310_000, accuracyM = 10.0)
        assertEquals(Motion.MOVING, p.motion)
    }

    @Test
    fun aCoarseFirstFixDoesNotMakeAWalkLookStill() {
        val p = SamplingPolicy()
        p.onMotion()
        p.onFix(base.first, base.second, atMs = 0, accuracyM = 800.0) // a network fix
        // Walking north at 1.4 m/s with good GPS: never still, however coarse the first anchor.
        for (t in 5_000L..600_000L step 5_000L) {
            val (lat, lon) = north(1.4 * t / 1000.0)
            p.onFix(lat, lon, atMs = t, accuracyM = 5.0)
            assertEquals(Motion.MOVING, p.motion)
        }
    }

    @Test
    fun aSharperFixMovesTheAnchorWithoutRestartingTheClock() {
        val p = SamplingPolicy()
        p.onFix(base.first, base.second, atMs = 0, accuracyM = 50.0) // 45 m off the true spot
        val (lat, lon) = north(45.0) // the true spot, sharp
        for (t in 5_000L..300_000L step 5_000L) p.onFix(lat, lon, atMs = t, accuracyM = 5.0)
        assertEquals(Motion.STATIONARY, p.motion)
    }
}
