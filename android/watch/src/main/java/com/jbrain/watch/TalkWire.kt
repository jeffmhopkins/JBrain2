package com.jbrain.watch

import com.jbrain.boxlink.OWNER_HOST
import java.io.ByteArrayOutputStream
import java.io.FilterInputStream
import java.io.IOException
import java.io.InputStream

/** The HTTP of one turn (`backend/src/jbrain/api/watch_talk.py`): the speech up as chunked raw PCM,
 * the JT2 answer streamed back. Written by hand because the line is one the watch dialed itself
 * ([com.jbrain.boxlink.BoxPath]), which no stock client takes. Pure, so it is JVM-unit-tested. */
object TalkWire {
    const val PATH = "/api/watch/talk"

    /** What the box's talk ids look like (`secrets.token_urlsafe`); anything else is never sent back. */
    private val TALK_ID = Regex("[A-Za-z0-9_-]{1,64}")

    fun validId(id: String?): String? = id?.takeIf(TALK_ID::matches)

    /** The head of a turn, carrying on the talk [talkId] when there is one; [voice] off asks the box
     * for the words alone. */
    fun head(talkId: String?, voice: Boolean = true): ByteArray {
        val query = (validId(talkId)?.let { "?talk=$it&steps=1" } ?: "?steps=1") + if (voice) "" else "&voice=0"
        return (
            "POST $PATH$query HTTP/1.1\r\n" +
                "Host: $OWNER_HOST\r\n" +
                "Content-Type: audio/L16;rate=16000;channels=1\r\n" +
                "Transfer-Encoding: chunked\r\n" +
                "Accept: application/x-jpanel-turn\r\n" +
                "Connection: close\r\n\r\n"
            ).toByteArray()
    }

    fun endPath(talkId: String): String? = validId(talkId)?.let { "$PATH/$it" }

    /** The talk's report (the box's `REPORT_KEYS`): whole numbers only, so nothing heard rides it,
     * and [why] kept to letters as the box keeps it. */
    fun reportPath(why: String, numbers: Map<String, Long>): String =
        "$PATH/report?why=" + why.filter(Char::isLetter).take(16) +
            numbers.entries.joinToString("") { (k, v) -> "&$k=${v.coerceAtLeast(0)}" }

    fun chunk(data: ByteArray): ByteArray =
        "${Integer.toHexString(data.size)}\r\n".toByteArray() + data + CRLF

    /** The empty chunk that ends the speech. */
    val LAST = "0\r\n\r\n".toByteArray()
    private val CRLF = "\r\n".toByteArray()

    class Head(val status: Int, private val headers: Map<String, String>) {
        fun header(name: String): String? = headers[name.lowercase()]
    }

    fun readHead(input: InputStream): Head {
        val status = line(input).split(" ").getOrNull(1)?.toIntOrNull() ?: throw IOException("not HTTP")
        val headers = mutableMapOf<String, String>()
        while (true) {
            val header = line(input)
            if (header.isEmpty()) break
            val at = header.indexOf(':').takeIf { it > 0 } ?: continue
            if (headers.size < MAX_HEADERS) headers[header.substring(0, at).trim().lowercase()] = header.substring(at + 1).trim()
        }
        return Head(status, headers)
    }

    /** The box's answer to a turn, after [send] has put the speech up. The box answers 403 or 410
     * before it reads speech it will not take, and closes; the upload then fails on the next write,
     * but its answer is there to read, and a refused watch must hear it as refused, not as a road
     * that failed. Null when [send] ended early without sending all of it (the speech was dropped). */
    fun answer(input: InputStream, send: () -> Boolean): Head? {
        val sent = try {
            send()
        } catch (e: IOException) {
            return runCatching { readHead(input) }.getOrNull() ?: throw e
        }
        return if (sent) readHead(input) else null
    }

    /** The body after [head], unwrapped from its chunks when it came in them. */
    fun body(input: InputStream, head: Head): InputStream = when {
        head.header("transfer-encoding")?.lowercase()?.contains("chunked") == true -> Chunked(input)
        else -> head.header("content-length")?.toLongOrNull()?.let { Bounded(input, it) } ?: input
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

    /** A chunked body as one stream, read only as fast as the caller reads. */
    private class Chunked(input: InputStream) : FilterInputStream(input) {
        private var left = 0L
        private var done = false

        override fun read(): Int {
            val one = ByteArray(1)
            return if (read(one, 0, 1) < 0) -1 else one[0].toInt() and 0xff
        }

        override fun read(b: ByteArray, off: Int, len: Int): Int {
            if (len == 0) return 0
            if (left == 0L && !next()) return -1
            val n = `in`.read(b, off, minOf(len.toLong(), left).toInt())
            if (n < 0) throw IOException("cut off inside a chunk")
            left -= n
            if (left == 0L) line(`in`)
            return n
        }

        private fun next(): Boolean {
            if (done) return false
            val size = line(`in`).substringBefore(";").trim().toLongOrNull(16)?.takeIf { it >= 0 }
                ?: throw IOException("bad chunk")
            if (size == 0L) {
                done = true
                return false
            }
            left = size
            return true
        }

        override fun available() = minOf(left, `in`.available().toLong()).toInt()
    }

    private class Bounded(input: InputStream, private var left: Long) : FilterInputStream(input) {
        override fun read(): Int = if (left <= 0) -1 else super.read().also { if (it >= 0) left-- }

        override fun read(b: ByteArray, off: Int, len: Int): Int {
            if (left <= 0) return -1
            val n = super.read(b, off, minOf(len.toLong(), left).toInt())
            if (n > 0) left -= n
            return n
        }
    }

    private const val MAX_LINE = 8 * 1024
    private const val MAX_HEADERS = 64
}
