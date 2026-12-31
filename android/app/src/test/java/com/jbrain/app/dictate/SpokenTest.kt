package com.jbrain.app.dictate

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The cases live in `spoken_cases.tsv`, which the Omnibox's port (frontend `spoken.test.ts`) reads
 * too: a rule changed here and not there fails one of the two suites. */
class SpokenTest {
    private fun cases(): List<Pair<String, String>> {
        val file = javaClass.getResourceAsStream("/spoken_cases.tsv") ?: error("spoken_cases.tsv missing")
        return file.bufferedReader().readLines()
            .filter { it.isNotEmpty() && !it.startsWith("#") }
            .map { line ->
                val (engine, typed) = line.split('\t', limit = 2)
                engine.replace("\\n", "\n") to typed.replace("\\n", "\n")
            }
    }

    @Test fun every_shared_case() {
        val cases = cases()
        assertTrue(cases.size > 20)
        for ((engine, typed) in cases) assertEquals("for \"$engine\"", typed, Spoken.apply(engine))
    }
}
