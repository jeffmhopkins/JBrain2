package com.jbrain.boxlink

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream

/** Just enough HTTP/1.1 for the tracker's few calls to the box: one request a connection, a JSON
 * body, and an answer read whole. The tracker dials the box itself, as the WebView's proxy does, so
 * no stock client fits. Pure, so it is JVM-unit-tested. */
object Http {
    class Answer(val status: Int, val body: String)

    fun request(method: String, host: String, path: String, body: String?): ByteArray {
        val bytes = body?.toByteArray() ?: ByteArray(0)
        val head = buildString {
            append("$method $path HTTP/1.1\r\n")
            append("Host: $host\r\n")
            append("Connection: close\r\n")
            append("Accept: application/json\r\n")
            if (body != null) {
                append("Content-Type: application/json\r\n")
                append("Content-Length: ${bytes.size}\r\n")
            }
            append("\r\n")
        }
        return head.toByteArray() + bytes
    }

    /** The status and body, at most [max] bytes of it; a longer answer is an error, not a cut. */
    fun read(input: InputStream, max: Int): Answer {
        val status = line(input).split(" ").getOrNull(1)?.toIntOrNull() ?: throw IOException("not HTTP")
        var length: Int? = null
        var chunked = false
        while (true) {
            val header = line(input)
            if (header.isEmpty()) break
            val (name, value) = header.split(":", limit = 2).map(String::trim).takeIf { it.size == 2 } ?: continue
            when (name.lowercase()) {
                "content-length" -> length = value.toIntOrNull()?.takeIf { it >= 0 } ?: throw IOException("bad length")
                "transfer-encoding" -> chunked = value.lowercase().contains("chunked")
            }
        }
        val body = when {
            chunked -> chunks(input, max)
            length != null -> if (length > max) throw IOException("too long") else exactly(input, length)
            else -> exactly(input, max + 1, untilEnd = true).also { if (it.size > max) throw IOException("too long") }
        }
        return Answer(status, body.decodeToString())
    }

    private fun chunks(input: InputStream, max: Int): ByteArray {
        val out = ByteArrayOutputStream()
        while (true) {
            val size = line(input).substringBefore(";").trim().takeIf { it.all(Char::isLetterOrDigit) }
                ?.toIntOrNull(16)?.takeIf { it >= 0 } ?: throw IOException("bad chunk")
            if (size == 0) {
                // To the end of the answer, for whoever asks again on the same connection.
                while (line(input).isNotEmpty()) Unit
                break
            }
            if (size > max - out.size()) throw IOException("too long")
            out.write(exactly(input, size))
            line(input)
        }
        return out.toByteArray()
    }

    private fun exactly(input: InputStream, n: Int, untilEnd: Boolean = false): ByteArray {
        val read = input.readNBytes(n)
        if (read.size < n && !untilEnd) throw IOException("cut short")
        return read
    }

    internal fun line(input: InputStream): String {
        val out = ByteArrayOutputStream()
        while (true) {
            val b = input.read()
            if (b == -1) throw IOException("cut short")
            if (b == '\n'.code) break
            if (out.size() >= MAX_LINE) throw IOException("line too long")
            out.write(b)
        }
        return out.toString(Charsets.ISO_8859_1).removeSuffix("\r")
    }

    private const val MAX_LINE = 8 * 1024
}
