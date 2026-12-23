package com.jbrain.watchspike

import java.io.File

/** What the tests found, one `key=value` a line, in the file the phone app reads back with
 * `run-as` (a debug build allows it). Kept across the update to build 2, which is how build 2 knows
 * it was asked for. */
class Results(private val file: File) {
    @Synchronized
    fun put(key: String, value: String) {
        val all = read() + (key to value.replace('\n', ' ').take(MAX_VALUE))
        file.writeText(all.entries.joinToString("") { "${it.key}=${it.value}\n" })
    }

    @Synchronized
    fun get(key: String): String? = read()[key]

    private fun read(): Map<String, String> =
        if (!file.exists()) emptyMap()
        else file.readLines().mapNotNull { line ->
            line.indexOf('=').takeIf { it > 0 }?.let { line.substring(0, it) to line.substring(it + 1) }
        }.toMap()

    companion object {
        const val FILE = "results.txt"
        private const val MAX_VALUE = 200
    }
}
