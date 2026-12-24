package com.jbrain.watch

/** The small rules of a talk, kept out of the service so they are JVM-unit-tested. */
object Talking {
    /** About 20 s of quiet after jerv stops ends a talk (the owner's choice in the plan). */
    const val QUIET_MS = 20_000L

    /** Wi-Fi this long in coming means it is not coming: the watch's Add network screen is offered. */
    const val WIFI_WAIT_MS = 15_000L

    /** What becomes of a talk when its screen is no longer showing. */
    enum class Leave { NOTHING, STOP, AFTER_ANSWER }

    /** The mic is only ever open while the talk's screen is up (the owner, 2026-12-24: it went on
     * listening and answering from the watch face). Left by hand (the crown, a swipe, another app:
     * the [screenOn] stays on) the talk stops at once, voice and all. A wrist dropped turns the
     * screen off: an open mic closes, but an answer on its way is heard out first, since a wrist
     * drops as naturally as it rises and the answer is what was asked for. */
    fun leave(phase: TalkUi.Phase, screenOn: Boolean): Leave = when {
        phase == TalkUi.Phase.IDLE -> Leave.NOTHING
        screenOn -> Leave.STOP
        phase == TalkUi.Phase.THINKING || phase == TalkUi.Phase.SPEAKING -> Leave.AFTER_ANSWER
        else -> Leave.STOP
    }

    fun quietTooLong(lastHeardMs: Long, nowMs: Long, quietMs: Long = QUIET_MS) = nowMs - lastHeardMs >= quietMs

    fun offerAddNetwork(askedMs: Long, nowMs: Long, wifiUp: Boolean) = !wifiUp && nowMs - askedMs >= WIFI_WAIT_MS

    /** "Thanks" ends the talk once jerv has answered it. Only a thanks on its own: "thanks, and what
     * about tomorrow?" is a question. */
    fun isThanks(heard: String, thanks: Set<String> = THANKS): Boolean = plain(heard) in thanks

    /** What is heard, as [THANKS] is written: lower case, no marks, no filler words. */
    fun plain(heard: String): String {
        val words = heard.lowercase().replace(Regex("[^a-z' ]"), " ").replace("'", "").split(" ").filter(String::isNotBlank)
        return words.filterNot { it in FILLER }.joinToString(" ")
    }

    private val FILLER = setOf("ok", "okay", "great", "jerv", "very", "much", "so", "a", "lot", "for", "now")
    val THANKS = setOf(
        "thanks", "thank you", "cheers", "bye", "goodbye", "thats all", "thats it",
        "thanks thats all", "thank you thats all", "thats all thanks", "thats all thank you",
    )

    /** Auto listen opens the mic again after a talk that ran out on quiet, while the screen is open,
     * so the owner can just speak. A talk that heard nothing still counts against [RELISTENS_IDLE]:
     * past that many in a row it rests, and the screen's own timeout can turn it off. */
    const val RELISTENS_IDLE = 3

    fun listenAgain(why: String, heardAny: Boolean, idleInARow: Int, onScreen: Boolean): Boolean =
        onScreen && why == "quiet" && (heardAny || idleInARow < RELISTENS_IDLE)

    /** Off the wrist ends a talk only once the watch was seen worn in it: the sensor's first word on
     * a watch held in the hand is "off", and that stopped every talk 35 ms in. */
    fun offWristEnds(seenWorn: Boolean) = seenWorn

    /** The voice is played at media volume; at zero a reply plays to the end and is never heard. A
     * talk with spoken replies on lifts zero to half way, and leaves any level the owner chose. */
    fun audibleVolume(volume: Int, max: Int): Int? = if (volume == 0 && max > 0) (max + 1) / 2 else null

    /** Which road a turn took, as the screen names it. */
    enum class Road(val label: String) {
        HOME("Home Wi-Fi"),
        TUNNEL("Tunnel"),
        PHONE("Via phone"),
        ;

        companion object {
            /** [dialed] is BoxPath's word for the line, [overWifi] whether the watch's own Wi-Fi carried
             * it: the tunnel over anything else is the phone's Bluetooth. */
            fun of(dialed: String, overWifi: Boolean): Road = when {
                dialed == "home" -> HOME
                overWifi -> TUNNEL
                else -> PHONE
            }
        }
    }

    /** The step that is jerv light handing the ask to full jerv (`agent/agents.py` HANDOFF_TOOL). */
    fun isHandOff(stepLabel: String) = stepLabel.substringBefore(" ·").trim() == "pass_to_jerv"
}
