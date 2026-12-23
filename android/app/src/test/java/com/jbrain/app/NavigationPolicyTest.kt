package com.jbrain.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class NavigationPolicyTest {
    private val base = "https://dash.example"

    @Test
    fun allowsTheSameOriginIncludingSubpaths() {
        assertTrue(NavigationPolicy.sameOrigin(base, "https://dash.example/dash"))
        assertTrue(NavigationPolicy.sameOrigin(base, "https://dash.example/dash#map"))
        // Default https port is implicit — an explicit :443 is the same origin.
        assertTrue(NavigationPolicy.sameOrigin(base, "https://dash.example:443/x"))
    }

    @Test
    fun blocksADifferentHost() {
        assertFalse(NavigationPolicy.sameOrigin(base, "https://evil.example/dash"))
    }

    @Test
    fun blocksADifferentSchemeOrPort() {
        assertFalse(NavigationPolicy.sameOrigin(base, "http://dash.example/dash")) // scheme
        assertFalse(NavigationPolicy.sameOrigin(base, "https://dash.example:8443/x")) // port
    }

    @Test
    fun blocksOtherSchemesAndMalformedUrls() {
        assertFalse(NavigationPolicy.sameOrigin(base, "javascript:alert(1)"))
        assertFalse(NavigationPolicy.sameOrigin(base, "intent://evil#Intent;end"))
        assertFalse(NavigationPolicy.sameOrigin(base, "not a url"))
    }

    @Test
    fun takesOnlyACreatureLink() {
        val ok = "https://growbot.example.com/open?ticket=t&id=r1"
        assertEquals("https://growbot.example.com", NavigationPolicy.creatureOrigin(ok))
        assertEquals("https://growbot.example.com", NavigationPolicy.creatureOrigin("https://GrowBot.example.com:443/open"))
        listOf(
            "http://growbot.example.com/open",
            "https://growbot.example.com:8444/open",
            "https://jbrain.local:8444/open?ticket=t",
            "https://example.com/open",
            "https://growbot./open",
            "https://growbot.example.com/elsewhere",
            "https://user@growbot.example.com/open",
            "javascript:alert(1)",
            "not a url",
        ).forEach { assertNull(it, NavigationPolicy.creatureOrigin(it)) }
    }
}
