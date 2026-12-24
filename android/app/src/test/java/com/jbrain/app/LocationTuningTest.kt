package com.jbrain.app

import com.jbrain.boxlink.Tuning
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LocationTuningTest {
    private fun tuned(values: String) = LocationTuning(Tuning.parse(200, "{\"values\":$values}")!!)

    @Test
    fun `with nothing from the box the service is as built`() {
        val t = LocationTuning(Tuning())
        val policy = t.policy()
        assertEquals(SamplingPolicy().movingParams, policy.movingParams)
        assertEquals(SamplingPolicy().stationaryParams, policy.stationaryParams)
        assertEquals(FixGate.MAX_ACCURACY_M, t.maxAccuracyM)
        assertEquals(60_000L, t.flushMs)
        assertEquals(15 * 60_000L, t.heartbeatMs)
    }

    @Test
    fun `the box tunes the cadence and the gate, within bounds`() {
        val t = tuned("{\"location.moving_interval_ms\":10000,\"location.max_accuracy_m\":80,\"location.flush_ms\":5}")
        assertEquals(10_000L, t.policy().movingParams.intervalMs)
        assertEquals(80, t.maxAccuracyM)
        assertTrue(FixGate.accept(70, t.maxAccuracyM))
        assertFalse(FixGate.accept(70))
        // Five milliseconds would flood the box: not taken.
        assertEquals(60_000L, t.flushMs)
    }

    @Test
    fun `moving that is no faster than still is not taken`() {
        val t = tuned("{\"location.moving_interval_ms\":120000,\"location.still_interval_ms\":60000}")
        assertEquals(5_000L, t.movingIntervalMs)
        assertEquals(15 * 60_000L, t.stillIntervalMs)
    }
}
