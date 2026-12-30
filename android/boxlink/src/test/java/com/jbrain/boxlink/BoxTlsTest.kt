package com.jbrain.boxlink

import javax.net.ssl.SSLSocket
import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Test

class BoxTlsTest {
    @Test
    fun `the hello offers the post-quantum exchange the owner site requires, and nothing else`() {
        // deploy/proxy-owner-conf.sh: `curves x25519mlkem768` and nothing else, so no fallback.
        assertEquals(listOf("X25519MLKEM768"), BoxTls.GROUPS.toList())
    }

    @Test
    fun `off a phone it is the platform's TLS, and a socket passes through untouched`() {
        val context = BoxTls.context()
        context.init(null, null, null)
        val socket = context.socketFactory.createSocket() as SSLSocket
        socket.use { assertSame(it, BoxTls.offer(it)) }
    }
}
