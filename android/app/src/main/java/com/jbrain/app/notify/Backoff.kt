package com.jbrain.app.notify

/** How long to wait before dialing the box again: quick after a dropped line, slower while it
 * stays away (out of the house), slowest when it said no, since asking again won't change that. */
internal class Backoff {
    private var wait = MIN_MS

    fun next(): Long = wait.also { wait = minOf(wait * 2, MAX_MS) }

    fun reset() {
        wait = MIN_MS
    }

    fun refused() {
        wait = maxOf(wait, REFUSED_MS)
    }

    companion object {
        const val MIN_MS = 2_000L
        const val MAX_MS = 5 * 60_000L
        const val REFUSED_MS = 60_000L
    }
}
