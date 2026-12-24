package com.jbrain.watch

/** How the owner has the watch listening: the saved [setting], and whether auto listen is held off
 * from the talk screen for now ([paused], which the setting does not record). Every change to either
 * goes through here, so the screen, the open talk and the next talk cannot come to disagree. Pure, so
 * JVM-unit-tested. */
data class ListenChoice(val setting: WatchSettings.Mode, val paused: Boolean = false) {
    /** What a talk is to be right now. */
    val now: WatchSettings.Mode
        get() = if (paused) WatchSettings.Mode.TAP else setting

    val auto: Boolean get() = now == WatchSettings.Mode.LISTEN

    /** The Settings switch: a choice made there is the whole of it, and ends any pause. */
    fun set(mode: WatchSettings.Mode) = ListenChoice(mode)

    /** The talk screen's one button ([Face.modeButton]): auto listen on, held off, or taken up again. */
    fun button(): ListenChoice = when {
        setting == WatchSettings.Mode.TAP -> ListenChoice(WatchSettings.Mode.LISTEN)
        paused -> copy(paused = false)
        else -> copy(paused = true)
    }

    /** A tile button names the talk it opens. "Auto listen" is the setting turned on, as the same
     * words on the talk screen are; "Tap to talk" with auto listen on is a pause, so the screen says
     * one question and offers auto listen back. No mode (the complication, a tap) changes nothing. */
    fun opened(by: WatchSettings.Mode?): ListenChoice = when (by) {
        WatchSettings.Mode.LISTEN -> ListenChoice(WatchSettings.Mode.LISTEN)
        WatchSettings.Mode.TAP -> if (setting == WatchSettings.Mode.LISTEN) copy(paused = true) else this
        null -> this
    }
}
