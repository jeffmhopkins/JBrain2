package com.jbrain.watch

/** The small rules of a talk, kept out of the service so they are JVM-unit-tested. */
object Talking {
    /** About 20 s of quiet after jerv stops ends a talk (the owner's choice in the plan). */
    const val QUIET_MS = 20_000L

    /** Wi-Fi this long in coming means it is not coming: the watch's Add network screen is offered. */
    const val WIFI_WAIT_MS = 15_000L

    fun quietTooLong(lastHeardMs: Long, nowMs: Long) = nowMs - lastHeardMs >= QUIET_MS

    fun offerAddNetwork(askedMs: Long, nowMs: Long, wifiUp: Boolean) = !wifiUp && nowMs - askedMs >= WIFI_WAIT_MS

    /** "Thanks" ends the talk once jerv has answered it. Only a thanks on its own: "thanks, and what
     * about tomorrow?" is a question. */
    fun isThanks(heard: String): Boolean {
        val words = heard.lowercase().replace(Regex("[^a-z' ]"), " ").replace("'", "").split(" ").filter(String::isNotBlank)
        val plain = words.filterNot { it in FILLER }.joinToString(" ")
        return plain in THANKS
    }

    private val FILLER = setOf("ok", "okay", "great", "jerv", "very", "much", "so", "a", "lot", "for", "now")
    private val THANKS = setOf(
        "thanks", "thank you", "cheers", "bye", "goodbye", "thats all", "thats it",
        "thanks thats all", "thank you thats all", "thats all thanks", "thats all thank you",
    )

    /** The words of [text] said so far, when [thousandths] of it has been spoken: the captions run
     * with the voice, by the box's own SPOKEN marks rather than a guess at the time. */
    fun shown(text: String, thousandths: Int): String {
        if (thousandths >= 1000) return text
        if (thousandths <= 0) return ""
        val upTo = text.length.toLong() * thousandths / 1000
        val end = text.indexOf(' ', upTo.toInt()).let { if (it < 0) text.length else it }
        return text.substring(0, end)
    }

    /** How far through the answer the voice is, from the SPOKEN mark of the group playing and how
     * much of that group's PCM has played. */
    fun spokenSoFar(from: Int, to: Int, groupBytes: Long, playedBytes: Long): Int {
        if (groupBytes <= 0) return to
        val part = (playedBytes.coerceIn(0, groupBytes) * (to - from) / groupBytes).toInt()
        return from + part
    }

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
