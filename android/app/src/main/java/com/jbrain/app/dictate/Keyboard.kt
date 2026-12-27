package com.jbrain.app.dictate

import java.security.MessageDigest

/** JBrain Keyboard (android/keyboard): HeliBoard built here, signed by the box with this app's own
 * key and handed out by it, with JBrain's voice typing behind its mic key. Pure, for the JVM tests;
 * [KeyboardActivity] and [KeyboardUpdate] do the installs, [SwipeLibrary] hands over the swipe file.
 *
 * The keyboard has no internet permission, so the closed swipe library it loads can't send anything
 * off the phone: this app fetches it, keeps it only if it hashes to the checksum the keyboard's own
 * code expects (`JniUtils.java`), and hands it over on the keyboard's first start. */
object Keyboard {
    const val PACKAGE = "com.jbrain.keyboard"

    const val OFFERED = "/api/owner-devices/app/keyboard"
    const val APK = "/api/owner-devices/app/jbrain-keyboard.apk"

    /** Google's swipe library, as HeliBoard's own docs point to it, for a 64-bit ARM phone (every
     * Pixel, and the only build of the keyboard there is). */
    const val SWIPE_URL = "https://raw.githubusercontent.com/erkserkserks/openboard/master/app/src/main/jniLibs/arm64-v8a/libjni_latinimegoogle.so"
    const val SWIPE_SHA256 = "b1049983e6ac5cfc6d1c66e38959751044fad213dff0637a6cf1d2a2703e754f"

    fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    /** True only for this app's own key, alone: the box signs both, so a keyboard with any other
     * signer is someone else's build. */
    fun sameSigner(theirs: List<ByteArray>, ours: List<ByteArray>): Boolean =
        theirs.size == 1 && ours.size == 1 && theirs[0].contentEquals(ours[0])

    /** What the setup screen knows about the phone, read fresh each time it shows. */
    data class Phone(
        /** The installed keyboard's version code, or null for none. */
        val installed: Long?,
        val genuine: Boolean,
        val keyboardEnabled: Boolean,
        val keyboardDefault: Boolean,
        /** This app holds the checked swipe library, ready for the keyboard to take. */
        val swipe: Boolean,
    )

    // No step for voice typing: the keyboard listens itself and asks for the microphone at its first
    // mic tap, and this app hears for it with no input method of its own turned on (VoiceService).
    // PHONE (hearing on the phone) is a choice, never a step left to do.
    enum class Step { INSTALL, SWIPE, ENABLE, PICK, PHONE }

    /** The steps still to do, in order. */
    fun todo(p: Phone): List<Step> = buildList {
        if (p.installed == null || !p.genuine) add(Step.INSTALL)
        if (!p.swipe) add(Step.SWIPE)
        if (!p.keyboardEnabled) add(Step.ENABLE)
        if (!p.keyboardDefault) add(Step.PICK)
    }

    /** What the offer check tells the box is installed, for the keyboard's row in Ops → Updates:
     * 0 for none of ours, so the box forgets one since removed. */
    fun haveQuery(installed: Long?, genuine: Boolean): String = "?have=${if (installed != null && genuine) installed else 0}"

    /** A box build to put on: none installed, someone else's, or an older one of ours. */
    fun wanted(offeredVersion: Int?, p: Phone): Boolean =
        offeredVersion != null && (p.installed == null || !p.genuine || offeredVersion > p.installed)
}
