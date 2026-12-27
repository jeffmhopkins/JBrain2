package com.jbrain.app.dictate

import com.jbrain.app.notify.BoxSession
import java.io.ByteArrayOutputStream
import java.io.IOException
import org.json.JSONObject

/** The box first, and the phone's own Parakeet ([PhoneEar]) whenever the box can't be reached or
 * can't hear (a 5xx), so dictation goes on without the box. Only once the model is on the phone:
 * without it, the box's trouble is told as before. [fellOver] is called for each phrase heard here
 * instead, with why and the box's own failure, so the keyboard can say its words came from the
 * phone and the trail can say what went wrong.
 *
 * A failed line is still sent to the box again whole first, as [Hearing] always does: a road change
 * mid-phrase is not the box gone. Only that second try failing hands the phrase to the phone.
 *
 * A sign-in the box refused is not fallen over: the box was reached, and hiding that would leave
 * the phone locked out unseen. */
class Spare(
    private val toBox: Hearing.Box,
    private val canHear: () -> Boolean,
    private val hear: (ByteArray) -> String,
    private val fellOver: (why: Why, cause: Throwable?) -> Unit,
    /** The phone couldn't hear a phrase it stood in for (the model won't load, or decode). */
    private val phoneFailed: (Throwable) -> Unit = {},
    /** Called as the box first falters, so the model's load (seconds) overlaps the box's retry. */
    private val warm: () -> Unit = {},
    /** Shared by every listening: one is built per mic tap, and the box being down outlasts it. */
    private val down: Down = Down(),
    private val clock: () -> Long = System::currentTimeMillis,
    /** Live words for a phrase the phone hears while the box is down, or null for none. */
    private val glimpse: (() -> Glimpse)? = null,
) : Hearing.Box {
    enum class Why { UNREACHABLE, BOX_FAILED }

    /** After the box fails, the next phrases go straight to the phone for a while: each would
     * otherwise wait out its own dial (up to the 25 s read) before falling over. */
    class Down {
        @Volatile internal var until = 0L
        @Volatile internal var why = Why.UNREACHABLE
        @Volatile internal var cause: Throwable? = null
    }

    // Hearing dials and then sends the phrase whole on one thread: a dial that just failed here is
    // not tried again from [whole] if the phone can't hear it either.
    private val dialFailed = ThreadLocal<Boolean>()

    private fun down() = clock() < down.until && canHear()

    override fun open(): Hearing.Line {
        // Left over from a phrase that was dropped before it was sent whole.
        dialFailed.remove()
        if (down()) return glimpse?.let {
            // The model may have been freed since the window opened: loaded now, glimpses can
            // start partway through this phrase rather than waiting for its end.
            warm()
            heardHereLive(it())
        }
            // Thrown, so Hearing hands the whole phrase to [whole] once it is said, which hears it here.
            ?: throw IOException("box down")
        val line = try {
            toBox.open()
        } catch (e: BoxSession.Refused) {
            throw e
        } catch (e: Exception) {
            // A dial that failed would only fail again from [whole], after the same wait.
            if (canHear()) {
                failed(Why.UNREACHABLE, e)
                dialFailed.set(true)
            }
            throw e
        }
        if (!canHear()) return line
        return object : Hearing.Line by line {
            override fun finish(): Pair<Int, String> {
                val answer = try {
                    line.finish()
                } catch (e: Exception) {
                    if (e !is BoxSession.Refused) warm()
                    throw e
                }
                // As an IOException, so Hearing asks the box once more whole before the phone hears.
                if (answer.first >= 500) {
                    warm()
                    throw IOException("box answered ${answer.first}")
                }
                return answer
            }
        }
    }

    /** A phrase said while the box is down, glimpsed as it comes and heard here once it ends,
     * just as [whole] would. A failure there was the phrase's one whole try: it is lost, not
     * tried whole again. */
    private fun heardHereLive(live: Glimpse) = object : Hearing.Line {
        private val pcm = ByteArrayOutputStream()

        override fun write(pcm: ByteArray) {
            this.pcm.write(pcm)
            live.write(pcm)
        }

        override fun finish(): Pair<Int, String> = try {
            live.seal()
            // A lapsed sign-in is told, not resent: Hearing would send it whole, so heard twice.
            whole(pcm.toByteArray()).also { if (it.first == 401) throw Hearing.Lost(Hearing.Trouble.REFUSED) }
        } catch (e: Hearing.Lost) {
            throw e
        } catch (e: BoxSession.Refused) {
            throw Hearing.Lost(Hearing.Trouble.REFUSED)
        } catch (e: Exception) {
            throw Hearing.Lost(Hearing.Trouble.UNREACHABLE)
        } finally {
            live.stop()
        }

        override fun cancel() = live.stop()
    }

    override fun whole(pcm: ByteArray): Pair<Int, String> {
        val justFailed = dialFailed.get() == true
        dialFailed.remove()
        if (down()) {
            val cause = down.cause
            return heardHere(pcm, down.why, cause) { if (justFailed) throw cause ?: IOException("box down") else toBox.whole(pcm) }
        }
        val answer = try {
            toBox.whole(pcm)
        } catch (e: BoxSession.Refused) {
            throw e
        } catch (e: Exception) {
            if (!canHear()) throw e
            failed(Why.UNREACHABLE, e)
            return heardHere(pcm, Why.UNREACHABLE, e) { throw e }
        }
        if (answer.first >= 500 && canHear()) {
            failed(Why.BOX_FAILED, null)
            return heardHere(pcm, Why.BOX_FAILED, null) { answer }
        }
        return answer
    }

    private fun failed(why: Why, cause: Throwable?) {
        down.why = why
        down.cause = cause
        down.until = clock() + DOWN_MS
        warm()
    }

    /** The phone's words, or [otherwise] if the phone can't hear it either: the box (in the skip
     * window, where it was not tried) or the box's own failure (just tried), never the phone again. */
    private fun heardHere(pcm: ByteArray, why: Why, cause: Throwable?, otherwise: () -> Pair<Int, String>): Pair<Int, String> {
        val words = try {
            hear(pcm)
        } catch (e: Throwable) {
            // Throwable: a model that won't load is an Error.
            phoneFailed(e)
            return otherwise()
        }
        // Nothing heard is nothing typed: the strip saying the phone heard it would mislead.
        if (words.isNotBlank()) fellOver(why, cause)
        return 200 to JSONObject().put("text", words).toString()
    }

    companion object {
        /** How long the box is left alone after it fails before the next phrase tries it again. */
        const val DOWN_MS = 60_000L
    }
}
