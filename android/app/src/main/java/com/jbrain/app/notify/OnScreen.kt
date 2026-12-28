package com.jbrain.app.notify

import java.util.concurrent.atomic.AtomicInteger

/** Whether the app is on the owner's screen, from its activities' resumes and pauses (App.kt),
 * and which chat its page has open. Owner, 2026-12-23: "If I'm in the app, I don't need these
 * notifications". While it shows, a "jerv answered" note is taken and acked but not shown: the
 * answer is already on screen, or a tap away in the chat list. A question or an approval (Needs
 * you) is kept quiet only in the chat it belongs to (owner, 2026-12-28: "they should show if I'm
 * not in that session, but if I'm open in that session, it shouldn't"): there the card is already
 * up. Everything else still pops up, a reminder above all. */
object OnScreen {
    private val resumed = AtomicInteger(0)
    // The app proper alone, not the power button's sheet: a sheet over another app shows no chat
    // of the app's, whatever the app's page was left on.
    private val app = AtomicInteger(0)

    fun resumed(sheet: Boolean = false) {
        resumed.incrementAndGet()
        if (!sheet) app.incrementAndGet()
    }

    fun paused(sheet: Boolean = false) {
        resumed.updateAndGet { maxOf(0, it - 1) }
        if (!sheet) app.updateAndGet { maxOf(0, it - 1) }
    }

    val showing: Boolean get() = resumed.get() > 0

    /** The tap target (`chat:<id>`) of the chat the app's page has open, null when none. It stays
     * set while the app is away, so it counts only while the app proper is resumed ([onChat]). */
    @Volatile var viewing: String? = null

    /** The chat on screen right now, if any. */
    val onChat: String? get() = viewing.takeIf { app.get() > 0 }

    /** Whether [note] stays off the screen while the app is [showing] [viewing] a chat. */
    fun quiet(note: Note, showing: Boolean = this.showing, viewing: String? = onChat): Boolean = when {
        !showing -> false
        note.channel == Channels.REPLIES -> true
        note.channel == Channels.NEEDS_YOU -> viewing != null && note.open == viewing
        else -> false
    }
}
