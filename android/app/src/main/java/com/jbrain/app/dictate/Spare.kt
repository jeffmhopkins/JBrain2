package com.jbrain.app.dictate

import com.jbrain.app.notify.BoxSession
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
    /** Called as the box goes down, so the model's load (seconds) overlaps the rest of the speech. */
    private val warm: () -> Unit = {},
    private val clock: () -> Long = System::currentTimeMillis,
) : Hearing.Box {
    enum class Why { UNREACHABLE, BOX_FAILED }

    // After the box fails, the next phrases go straight to the phone for a while: each would
    // otherwise wait out its own dial (up to the 25 s read) before falling over.
    @Volatile private var downUntil = 0L
    @Volatile private var downWhy = Why.UNREACHABLE
    @Volatile private var downCause: Throwable? = null

    private fun down() = clock() < downUntil && canHear()

    override fun open(): Hearing.Line {
        // Thrown, so Hearing hands the whole phrase to [whole] once it is said, which hears it here.
        if (down()) throw IOException("box down")
        val line = try {
            toBox.open()
        } catch (e: BoxSession.Refused) {
            throw e
        } catch (e: Exception) {
            // A dial that failed would only fail again from [whole], after the same wait.
            if (canHear()) failed(Why.UNREACHABLE, e)
            throw e
        }
        if (!canHear()) return line
        return object : Hearing.Line by line {
            override fun finish(): Pair<Int, String> {
                val answer = line.finish()
                // As an IOException, so Hearing asks the box once more whole before the phone hears.
                if (answer.first >= 500) throw IOException("box answered ${answer.first}")
                return answer
            }
        }
    }

    override fun whole(pcm: ByteArray): Pair<Int, String> {
        if (down()) return heardHere(pcm, downWhy, downCause) { toBox.whole(pcm) }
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
        val wasDown = clock() < downUntil
        downWhy = why
        downCause = cause
        downUntil = clock() + DOWN_MS
        if (!wasDown) warm()
    }

    /** The phone's words, or [otherwise] if the phone can't hear it either: the box (in the skip
     * window, where it was not tried) or the box's own failure (just tried), never the phone again. */
    private fun heardHere(pcm: ByteArray, why: Why, cause: Throwable?, otherwise: () -> Pair<Int, String>): Pair<Int, String> {
        val words = try {
            hear(pcm)
        } catch (_: Throwable) {
            // Throwable: a model that won't load is an Error.
            return otherwise()
        }
        fellOver(why, cause)
        return 200 to JSONObject().put("text", words).toString()
    }

    companion object {
        /** How long the box is left alone after it fails before the next phrase tries it again. */
        const val DOWN_MS = 60_000L
    }
}
