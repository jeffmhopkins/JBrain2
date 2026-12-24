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

class HandoverAddressTest {
    @Test
    fun `only a plain IPv4 address is taken from the phone`() {
        assertTrue(Handover.isIpv4("192.168.1.10"))
        listOf("", "192.168.1", "192.168.1.256", "jbrain.local", "::1", "1.2.3.4 ", "1.2.3.4\nevil", "a.b.c.d")
            .forEach { assertTrue(it, !Handover.isIpv4(it)) }
    }

    @Test
    fun `the address is read trimmed and spent with the code`() {
        val dir = kotlin.io.path.createTempDirectory().toFile()
        assertTrue(Handover.address(dir) == null)
        Handover.addressFile(dir).writeText("10.0.0.5\n")
        Handover.file(dir).writeText("{}")
        assertTrue(Handover.address(dir) == "10.0.0.5")
        Handover.spend(dir)
        assertTrue(!Handover.file(dir).exists() && !Handover.addressFile(dir).exists())
    }
}
