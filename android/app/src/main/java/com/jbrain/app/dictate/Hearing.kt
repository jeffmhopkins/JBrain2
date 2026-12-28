package com.jbrain.app.dictate

import com.jbrain.app.notify.BoxSession
import java.io.IOException
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import org.json.JSONObject

/** One listening's phrases to the box, each sent while it is still being said (the watch's way),
 * so a pause leaves only the box's hearing to wait for, not a new line and an upload. The words
 * come back in the order they were said, whichever answer comes first. A line that fails mid-way
 * (a road change, a lapsed session) is not the end of the phrase: it is sent again whole.
 *
 * [Ear.Cutter]'s [Ear.Live] calls come on one thread; the lines run on their own. */
class Hearing(
    private val box: Box,
    private val heard: (String) -> Unit,
    private val trouble: (Trouble) -> Unit,
    /** The phrases said and still waiting for their words, each time that count changes: the
     * keyboard's mic shows the box is still hearing through a pause. */
    private val waiting: (Int) -> Unit = {},
    /** Each kept phrase once answered: its number in the listening, how long its words took after
     * it ended, whether its line failed and it went again whole, and the trouble if it was lost. */
    private val answered: (n: Int, tookMs: Long, again: Boolean, lost: Trouble?) -> Unit = { _, _, _, _ -> },
    private val clock: () -> Long = System::currentTimeMillis,
) : Ear.Live {
    /** The box's `POST /api/dictate`, both ways. */
    interface Box {
        fun open(): Line

        /** The whole phrase in one request: status and body. */
        fun whole(pcm: ByteArray): Pair<Int, String>
    }

    interface Line {
        fun write(pcm: ByteArray)
        fun finish(): Pair<Int, String>
        fun cancel()
    }

    enum class Trouble { UNREACHABLE, NO_STT, REFUSED, FAILED }

    /** A failure the phrase can't get past; the words are lost, said again they go. A [Line]
     * throws it from [Line.finish] when the phrase was already sent whole and failed there, so it
     * isn't sent whole again. */
    internal class Lost(val why: Trouble) : Exception()

    private class Phrase {
        val audio = LinkedBlockingQueue<ByteArray>()
        val all = java.io.ByteArrayOutputStream()
        val words = CompletableFuture<String?>()
        @Volatile var kept: Boolean? = null
        @Volatile var again = false
    }

    private val lines: ExecutorService = Executors.newCachedThreadPool { Thread(it, "hearing-line").apply { isDaemon = true } }
    private val order: ExecutorService = Executors.newSingleThreadExecutor { Thread(it, "hearing-order").apply { isDaemon = true } }
    private var now: Phrase? = null
    private var pending = 0
    private var kept = 0
    private val counting = Any()

    override fun began() {
        val phrase = Phrase()
        now = phrase
        lines.execute { send(phrase) }
    }

    override fun audio(pcm: ByteArray) {
        val phrase = now ?: return
        phrase.all.write(pcm)
        phrase.audio.add(pcm)
    }

    override fun ended(kept: Boolean) {
        val phrase = now ?: return
        now = null
        phrase.kept = kept
        phrase.audio.add(END)
        if (!kept) return
        val n = this.kept++
        val ended = clock()
        count(+1)
        order.execute {
            var lost: Trouble? = null
            val words = runCatching { phrase.words.get(ANSWER_S, TimeUnit.SECONDS) }.getOrElse { e ->
                lost = (e.cause as? Lost)?.why ?: Trouble.UNREACHABLE
                trouble(lost!!)
                null
            }
            if (!words.isNullOrBlank()) heard(words)
            // After the words, so the note's disk write doesn't hold them up.
            runCatching { answered(n, clock() - ended, phrase.again, lost) }
            count(-1)
        }
    }

    // Counted and told as one step: told apart, a phrase ending as another is answered could be
    // told 1 then 0 while one still waits.
    private fun count(by: Int) = synchronized(counting) {
        pending += by
        waiting(pending)
    }

    /** Every phrase answered (or given up on); then nothing more is heard. */
    fun close() {
        order.shutdown()
        // Each phrase's wait is bounded already, so this ends once the last is answered.
        order.awaitTermination(Long.MAX_VALUE, TimeUnit.SECONDS)
        // A dropped phrase's line is still being let go; past a moment, it is cut.
        lines.shutdown()
        if (!lines.awaitTermination(LET_GO_S, TimeUnit.SECONDS)) lines.shutdownNow()
    }

    private fun send(phrase: Phrase) {
        var line: Line? = null
        try {
            line = box.open()
            while (true) {
                val next = phrase.audio.take()
                if (next === END) break
                line.write(next)
            }
            if (phrase.kept != true) {
                line.cancel()
                phrase.words.complete(null)
                return
            }
            val (status, body) = line.finish()
            // Lapsed or cut short: the whole phrase again, which signs in afresh.
            if (status == 401) throw IOException("lapsed")
            phrase.words.complete(words(status, body))
        } catch (e: Lost) {
            phrase.words.completeExceptionally(e)
        } catch (e: Exception) {
            phrase.again = true
            line?.cancel()
            // The rest of what was said still comes, so the whole is there to send.
            while (phrase.kept == null) {
                val next = phrase.audio.poll(ANSWER_S, TimeUnit.SECONDS) ?: break
                if (next === END) break
            }
            if (phrase.kept != true) {
                phrase.words.complete(null)
                return
            }
            try {
                val (status, body) = box.whole(phrase.all.toByteArray())
                phrase.words.complete(words(status, body))
            } catch (lost: Lost) {
                phrase.words.completeExceptionally(lost)
            } catch (_: BoxSession.Refused) {
                phrase.words.completeExceptionally(Lost(Trouble.REFUSED))
            } catch (_: Exception) {
                phrase.words.completeExceptionally(Lost(Trouble.UNREACHABLE))
            }
        }
    }

    private fun words(status: Int, body: String): String? = when (status) {
        200 -> runCatching { JSONObject(body).getString("text") }.getOrNull()
        // That one clip was refused (empty, too long): dropped, so it can't hold up the rest.
        in 400..499 -> if (status == 401 || status == 403) throw Lost(Trouble.REFUSED) else null
        503 -> throw Lost(Trouble.NO_STT)
        else -> throw Lost(Trouble.FAILED)
    }

    private companion object {
        val END = ByteArray(0)

        /** A line that dies at the end waits out its read (25 s), then the whole phrase goes again on
         * a new one (a dial, a sign-in, another read): long enough for both. */
        const val ANSWER_S = 75L
        const val LET_GO_S = 5L
    }
}
