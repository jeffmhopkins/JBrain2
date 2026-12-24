package com.jbrain.watch

import org.junit.Assert.assertTrue
import org.junit.Test

class JoiningTest {
    @Test
    fun `an unreachable box says which part failed`() {
        assertTrue("didn't come up" in Joining.unreachable(null))
        assertTrue("jbrain.local" in Joining.unreachable(java.net.UnknownHostException("jbrain.local")))
        assertTrue("in time" in Joining.unreachable(java.net.SocketTimeoutException()))
        assertTrue("ConnectException: refused" in Joining.unreachable(java.net.ConnectException("refused")))
    }
}
