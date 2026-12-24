package com.jbrain.watch

/** Who has the mic in a talk: the owner's speech as it is heard, and the one turn that muted the mic
 * from the end of that speech until jerv's answer is over. Each thing said starts its own turn at
 * once (the line is dialed while the owner is still speaking), so a cough the endpointer then drops
 * leaves a turn still winding down while the real question starts; only the turn that muted the mic
 * may unmute it, or that late turn would reset the ear mid-question and strand the question's turn.
 * Pure, so JVM-unit-tested; every call is under one lock, as the mic thread and the turns race. */
class Ear(private val utterance: () -> Utterance = ::Utterance) {
    private var heard: Utterance? = null
    private var mutedBy: Utterance? = null
    private var fresh = false
    private var closed = false

    /** The mic is jerv's for now: what it hears is not the owner. */
    val muted: Boolean
        @Synchronized get() = mutedBy != null

    /** The utterance whose turn holds the mic now, if any: a tap on its reply cuts that turn alone. */
    @Synchronized
    fun muting(): Utterance? = mutedBy

    /** The owner is speaking now: an utterance begun and not yet ended. */
    val hearing: Boolean
        @Synchronized get() = heard != null

    /** Once, after the muting turn is over: the endpointer starts again from nothing, since the tail
     * of jerv's own voice is not the owner starting again. Speech half-held then is dropped with it. */
    @Synchronized
    fun takeFresh(): Boolean {
        if (!fresh) return false
        fresh = false
        dropHeard()
        return true
    }

    /** Speech began: a new utterance, for a new turn. One still open is dropped, so no turn waits on it. */
    @Synchronized
    fun began(held: List<ShortArray>): Utterance {
        dropHeard()
        return utterance().also { u ->
            held.forEach(u::add)
            if (closed) u.drop() else heard = u
        }
    }

    /** The owner went on after the pause that ended what he said, before jerv answered: the mic is
     * his again and a new utterance begins with all he had said, for a turn that asks the whole of
     * it. The turn it replaces is returned for the talk to cut; null when no turn holds the mic. */
    @Synchronized
    fun more(held: List<ShortArray>): Pair<Utterance, Utterance>? {
        val was = mutedBy ?: return null
        if (closed) return null
        dropHeard()
        val next = utterance()
        was.carryInto(next)
        // After the copy: a turn still dialing for the first part must not send it.
        was.drop()
        held.forEach(next::add)
        mutedBy = null
        heard = next
        return was to next
    }

    /** How much of what is being said has been heard, in frames. */
    val heardFrames: Int
        @Synchronized get() = heard?.size ?: 0

    @Synchronized
    fun speech(frame: ShortArray) {
        heard?.add(frame)
    }

    /** The speech ended. True when the mic is now muted for its turn; false for a [short] one (dropped)
     * or one whose turn is over already, which has nothing to wait for. */
    @Synchronized
    fun ended(short: Boolean): Boolean {
        val said = heard ?: return false
        heard = null
        if (short || said.isDropped) {
            said.drop()
            return false
        }
        mutedBy = said
        said.finish()
        return true
    }

    /** A turn is over. True when it was the one that muted the mic, so the talk listens again. */
    @Synchronized
    fun turnOver(said: Utterance): Boolean {
        said.drop()
        if (heard === said) heard = null
        if (mutedBy !== said) return false
        mutedBy = null
        fresh = true
        return true
    }

    /** The talk is over: no turn is left waiting on speech that will never come. */
    @Synchronized
    fun close() {
        closed = true
        dropHeard()
        mutedBy?.drop()
    }

    private fun dropHeard() {
        heard?.drop()
        heard = null
    }
}
