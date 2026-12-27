package com.jbrain.app.dictate

import com.jbrain.app.notify.BoxSession
import java.io.ByteArrayOutputStream
import java.io.IOException
import org.json.JSONObject

/** The box first, and the phone's own Parakeet ([PhoneEar]) whenever the box can't be reached or
 * can't hear (no answer, or a 5xx), so dictation goes on without the box. Only once the model is on
 * the phone: without it, the box's trouble is told as before. [fellOver] is called for each phrase
 * heard here instead, so the keyboard can say its words came from the phone.
 *
 * A sign-in the box refused is not fallen over: the box was reached, and hiding that would leave
 * the phone locked out unseen. */
class Spare(
    private val toBox: Hearing.Box,
    private val canHear: () -> Boolean,
    private val hear: (ByteArray) -> String,
    private val fellOver: (why: String) -> Unit,
    private val clock: () -> Long = System::currentTimeMillis,
) : Hearing.Box {
    // After the box fails, the next phrases go straight to the phone for a while: each would
    // otherwise wait out its own dial (up to the 25 s read) before falling over.
    @Volatile private var downUntil = 0L

    private fun down() = clock() < downUntil && canHear()

    override fun open(): Hearing.Line {
        if (down()) return here("box_down")
        val line = try {
            toBox.open()
        } catch (e: BoxSession.Refused) {
            throw e
        } catch (e: Exception) {
            // Hearing sends the whole phrase on to [whole] once it is said, which hears it here.
            failed()
            throw e
        }
        return object : Hearing.Line {
            private val all = ByteArrayOutputStream()

            override fun write(pcm: ByteArray) {
                all.write(pcm)
                line.write(pcm)
            }

            override fun finish(): Pair<Int, String> {
                val answer = try {
                    line.finish()
                } catch (e: BoxSession.Refused) {
                    throw e
                } catch (e: Exception) {
                    if (!canHear()) throw e
                    failed()
                    return heardHere(all.toByteArray(), "unreachable")
                }
                if (answer.first >= 500 && canHear()) {
                    failed()
                    return heardHere(all.toByteArray(), "box_${answer.first}")
                }
                return answer
            }

            override fun cancel() = line.cancel()
        }
    }

    override fun whole(pcm: ByteArray): Pair<Int, String> {
        if (down()) return heardHere(pcm, "box_down")
        val answer = try {
            toBox.whole(pcm)
        } catch (e: BoxSession.Refused) {
            throw e
        } catch (e: Exception) {
            if (!canHear()) throw e
            failed()
            return heardHere(pcm, "unreachable")
        }
        if (answer.first >= 500 && canHear()) {
            failed()
            return heardHere(pcm, "box_${answer.first}")
        }
        return answer
    }

    private fun failed() {
        downUntil = clock() + DOWN_MS
    }

    private fun here(why: String) = object : Hearing.Line {
        private val all = ByteArrayOutputStream()
        override fun write(pcm: ByteArray) = all.write(pcm)
        override fun finish() = heardHere(all.toByteArray(), why)
        override fun cancel() = Unit
    }

    private fun heardHere(pcm: ByteArray, why: String): Pair<Int, String> {
        val words = try {
            hear(pcm)
        } catch (e: Throwable) {
            // Throwable: a model that won't load is an Error. Told as the box's trouble it was.
            throw IOException("the phone couldn't hear it either", e)
        }
        fellOver(why)
        return 200 to JSONObject().put("text", words).toString()
    }

    companion object {
        /** How long the box is left alone after it fails before the next phrase tries it again. */
        const val DOWN_MS = 60_000L
    }
}
