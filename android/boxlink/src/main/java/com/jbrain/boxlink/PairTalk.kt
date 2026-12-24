package com.jbrain.boxlink

/** What the phone and watch apps say to each other to pair the watch with no walk (owner,
 * 2026-12-24: "auto pairing and joining"). It goes over the watch's Bluetooth link to the phone, the
 * Wear Data Layer, which carries a message only between this same app on both ends, signed by the
 * same key: so only this app on a watch connected to the owner's phone can ask, and only the
 * owner's phone app can answer. The code still checks against the owner CA, and the phone lets the
 * watch in only when the box's words for the new key are the watch's own. Pure, so JVM-unit-tested. */
object PairTalk {
    /** Watch to phone: this watch has no pairing. */
    const val ASK = "/jbrain/pair/ask"

    /** Phone to watch: a pairing code and the box's home address ([code]). */
    const val CODE = "/jbrain/pair/code"

    /** Watch to phone: joined, and the six words of its new key. */
    const val JOINED = "/jbrain/pair/joined"

    /** Phone to watch: the box has let it in. */
    const val DONE = "/jbrain/pair/done"

    /** Phone to watch: why it could not, in a sentence for the screen. */
    const val CANT = "/jbrain/pair/cant"

    /** Phone to watch, a data item holding the phone's build ([version]): one newer than the watch's
     * has it ask the box for its own now rather than at its next daily look. A data item, so a watch
     * away when it changed gets it on coming back (under the pair prefix the watch's listener takes). */
    const val UPDATE = "/jbrain/pair/update"

    fun version(code: Int): ByteArray = code.toString().toByteArray()

    fun readVersion(data: ByteArray?): Int? = data?.takeIf { it.size <= 12 }?.decodeToString()?.toIntOrNull()?.takeIf { it > 0 }

    /** A QR is a few hundred bytes; anything much larger is not one. */
    private const val MAX = 8 * 1024

    /** The address on the first line (empty when the phone has none), the code after it. */
    fun code(qr: String, address: String?): ByteArray = ((address ?: "") + "\n" + qr).toByteArray()

    fun readCode(data: ByteArray): Pair<String, String?>? {
        if (data.size > MAX) return null
        val text = data.decodeToString()
        val cut = text.indexOf('\n').takeIf { it >= 0 } ?: return null
        val qr = text.substring(cut + 1).takeIf { it.isNotBlank() } ?: return null
        return qr to text.substring(0, cut).takeIf { it.isNotBlank() }
    }

    fun words(words: List<String>): ByteArray = words.joinToString(" ").toByteArray()

    fun readWords(data: ByteArray): List<String>? =
        data.takeIf { it.size <= 256 }?.decodeToString()?.split(' ')?.filter { it.isNotBlank() }?.takeIf { it.size == 6 }

    fun reason(data: ByteArray): String = data.decodeToString().take(200)
}
