package com.jbrain.app.notify

import java.io.EOFException
import java.io.IOException
import java.io.InputStream

/** Just enough HTTP/1.1 for [BoxLink]: a request out, a status and headers back, and the body
 * as the box sent it (chunked for a stream, sized for an answer). Pure, for the JVM tests. */
internal object Http {
    private const val MAX_LINE = 8 * 1024
    private const val MAX_HEADERS = 100

    fun request(method: String, path: String, host: String, headers: Map<String, String>, body: ByteArray?): ByteArray {
        val all = linkedMapOf("Host" to host, "Connection" to "close") + headers +
            (if (body != null) mapOf("Content-Length" to body.size.toString()) else emptyMap())
        require(path.startsWith("/") && path.none { it <= ' ' }) { "bad path" }
        all.forEach { (k, v) -> require(k.none { it < ' ' || it == ':' } && v.none { it < ' ' }) { "bad header" } }
        val head = buildString {
            append("$method $path HTTP/1.1\r\n")
            all.forEach { (k, v) -> append("$k: $v\r\n") }
            append("\r\n")
        }
        return head.toByteArray() + (body ?: ByteArray(0))
    }

    /** The head of a request whose body follows as it is made, in chunks ([chunk], then [LAST]). */
    fun streaming(method: String, path: String, host: String, headers: Map<String, String>): ByteArray =
        request(method, path, host, headers + ("Transfer-Encoding" to "chunked"), null)

    fun chunk(data: ByteArray): ByteArray = "${Integer.toHexString(data.size)}\r\n".toByteArray() + data + CRLF

    /** The empty chunk that ends a streamed body. */
    val LAST = "0\r\n\r\n".toByteArray()
    private val CRLF = "\r\n".toByteArray()

    /** The status and the headers, names lowercased. */
    fun head(input: InputStream): Pair<Int, Map<String, List<String>>> {
        val status = line(input).split(" ").getOrNull(1)?.toIntOrNull() ?: throw IOException("not HTTP")
        val headers = mutableMapOf<String, MutableList<String>>()
        repeat(MAX_HEADERS) {
            val line = line(input)
            if (line.isEmpty()) return status to headers
            val colon = line.indexOf(':')
            if (colon > 0) {
                headers.getOrPut(line.substring(0, colon).trim().lowercase()) { mutableListOf() }
                    .add(line.substring(colon + 1).trim())
            }
        }
        throw IOException("too many headers")
    }

    fun body(input: InputStream, headers: Map<String, List<String>>): InputStream {
        val coding = headers["transfer-encoding"].orEmpty().joinToString(",").lowercase()
        if ("chunked" in coding) return Chunked(input)
        val length = headers["content-length"]?.firstOrNull()?.toLongOrNull() ?: return input
        return Sized(input, length)
    }

    fun line(input: InputStream): String {
        val out = StringBuilder()
        while (true) {
            val b = input.read()
            if (b == -1) throw EOFException()
            if (b == '\n'.code) return out.toString().removeSuffix("\r")
            if (out.length >= MAX_LINE) throw IOException("line too long")
            out.append(b.toChar())
        }
    }

    private class Sized(private val input: InputStream, private var left: Long) : InputStream() {
        override fun read(): Int {
            if (left <= 0) return -1
            return input.read().also { if (it == -1) throw EOFException() else left-- }
        }

        override fun read(b: ByteArray, off: Int, len: Int): Int {
            if (left <= 0) return -1
            val n = input.read(b, off, minOf(len.toLong(), left).toInt())
            if (n == -1) throw EOFException()
            left -= n
            return n
        }
    }

    private class Chunked(private val input: InputStream) : InputStream() {
        private var left = 0L
        private var done = false

        private fun ready(): Boolean {
            if (done) return false
            if (left > 0) return true
            val size = line(input).substringBefore(';').trim().toLongOrNull(16) ?: throw IOException("bad chunk")
            if (size < 0) throw IOException("bad chunk")
            if (size == 0L) {
                done = true
                while (line(input).isNotEmpty()) Unit
                return false
            }
            left = size
            return true
        }

        private fun ended() {
            if (left == 0L && line(input).isNotEmpty()) throw IOException("bad chunk end")
        }

        override fun read(): Int {
            if (!ready()) return -1
            val b = input.read()
            if (b == -1) throw EOFException()
            left--
            ended()
            return b
        }

        override fun read(b: ByteArray, off: Int, len: Int): Int {
            if (len == 0) return 0
            if (!ready()) return -1
            val n = input.read(b, off, minOf(len.toLong(), left).toInt())
            if (n == -1) throw EOFException()
            left -= n
            ended()
            return n
        }
    }
}
