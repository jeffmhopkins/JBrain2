package com.jbrain.app.notify

import java.util.concurrent.atomic.AtomicInteger

/** Whether the app is on the owner's screen, from its activities' resumes and pauses (App.kt).
 * Owner, 2026-12-23: "If I'm in the app, I don't need these notifications". While it shows, a
 * "jerv answered" note is taken and acked but not shown: the answer is already on screen, or a
 * tap away in the chat list. Everything else still pops up, a reminder and Needs you above all. */
object OnScreen {
    private val resumed = AtomicInteger(0)

    fun resumed() {
        resumed.incrementAndGet()
    }

    fun paused() {
        resumed.updateAndGet { maxOf(0, it - 1) }
    }

    val showing: Boolean get() = resumed.get() > 0

    /** Whether [channel]'s note stays off the screen while the app is [showing]. */
    fun quiet(channel: String, showing: Boolean = this.showing): Boolean = showing && channel == Channels.REPLIES
}
