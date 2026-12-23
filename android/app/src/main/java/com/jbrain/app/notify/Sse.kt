package com.jbrain.app.notify

import java.io.EOFException
import java.io.IOException
import java.io.InputStream

/** Reads server-sent events off the box's notification stream: an id and the joined data
 * lines per event. Comments (the box's keepalives) only prove the line is alive. */
internal class Sse(private val input: InputStream) {
    data class Event(val id: String?, val data: String)

    /** The next event, or null when the box closed the stream. */
    fun next(): Event? {
        var id: String? = null
        val data = StringBuilder()
        var any = false
        while (true) {
            val line = readLine() ?: return null
            if (line.isEmpty()) {
                if (any) return Event(id, data.toString())
                continue
            }
            if (line.startsWith(":")) continue
            val field = line.substringBefore(':')
            val value = line.substringAfter(':', "").removePrefix(" ")
            when (field) {
                "id" -> id = value
                "data" -> {
                    if (any) data.append('\n')
                    data.append(value)
                    any = true
                    if (data.length > MAX_EVENT) throw IOException("event too large")
                }
            }
        }
    }

    private fun readLine(): String? {
        val bytes = java.io.ByteArrayOutputStream()
        while (true) {
            val b = input.read()
            if (b == -1) {
                if (bytes.size() == 0) return null
                throw EOFException()
            }
            if (b == '\n'.code) return bytes.toString(Charsets.UTF_8.name()).removeSuffix("\r")
            if (bytes.size() >= MAX_EVENT) throw IOException("line too long")
            bytes.write(b)
        }
    }

    private companion object {
        const val MAX_EVENT = 64 * 1024
    }
}
