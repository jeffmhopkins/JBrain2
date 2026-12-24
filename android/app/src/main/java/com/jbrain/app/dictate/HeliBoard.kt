package com.jbrain.app.dictate

import java.security.MessageDigest
import org.json.JSONObject

/** HeliBoard, the typing keyboard JBrain's voice typing sits behind: where its builds come from and
 * how the app knows one is the real thing. Pure, for the JVM tests; [KeyboardActivity] does the
 * downloads and the installs.
 *
 * Both files come from where HeliBoard itself points, and neither is trusted for where it came from:
 * the app is installed only if Android reports it signed by HeliBoard's own key (the one F-Droid pins
 * for it, `AllowedAPKSigningKeys` in fdroiddata's `helium314.keyboard.yml`), and the swipe library
 * is kept only if it hashes to the checksum HeliBoard's own code expects for it (`JniUtils.java`).
 * HeliBoard has no internet permission, so the closed library it loads can't send anything off the
 * phone. */
object HeliBoard {
    const val PACKAGE = "helium314.keyboard"

    /** SHA-256 of HeliBoard's signing certificate. */
    const val SIGNER_SHA256 = "5ec0a5313aa43558ee75b20b58ccd8194cdbf066df94a43ba288d933d60b86ce"

    const val RELEASES = "https://api.github.com/repos/HeliBorg/HeliBoard/releases/latest"

    /** Google's swipe library, as HeliBoard's own docs point to it, for a 64-bit ARM phone (every Pixel). */
    const val SWIPE_URL = "https://raw.githubusercontent.com/erkserkserks/openboard/master/app/src/main/jniLibs/arm64-v8a/libjni_latinimegoogle.so"
    const val SWIPE_SHA256 = "b1049983e6ac5cfc6d1c66e38959751044fad213dff0637a6cf1d2a2703e754f"
    const val SWIPE_NAME = "libjni_latinimegoogle.so"

    // The build that can load a swipe library; the "nouserlib" one can't.
    private val APK = Regex("""^HeliBoard_[0-9][0-9.]*-release\.apk$""")

    class Release(val version: String, val apkUrl: String)

    /** The newest release's version and its loadable build, from GitHub's answer; null if it has none. */
    fun release(json: String): Release? {
        val o = JSONObject(json)
        val version = o.optString("tag_name").removePrefix("v").takeIf { it.isNotEmpty() } ?: return null
        val assets = o.optJSONArray("assets") ?: return null
        for (i in 0 until assets.length()) {
            val a = assets.getJSONObject(i)
            val url = a.optString("browser_download_url")
            if (APK.matches(a.optString("name")) && url.startsWith("https://github.com/")) return Release(version, url)
        }
        return null
    }

    fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    /** True only for HeliBoard's own key, alone: a build with any other signer is refused. */
    fun signedByHeliBoard(signers: List<ByteArray>): Boolean =
        signers.size == 1 && sha256(signers[0]) == SIGNER_SHA256

    /** What the setup screen knows about the phone, read fresh each time it shows. */
    data class Phone(
        val installed: String?,
        val genuine: Boolean,
        val heliEnabled: Boolean,
        val voiceEnabled: Boolean,
        val heliDefault: Boolean,
        /** Other enabled input methods offering voice typing (Google's), which the mic key may open instead. */
        val otherVoice: List<String>,
        val mic: Boolean,
    )

    enum class Step { INSTALL, ENABLE, PICK, MIC_KEY, MICROPHONE, SWIPE }

    /** The steps still to do, in order. Swipe is never known to be done: HeliBoard doesn't say. */
    fun todo(p: Phone): List<Step> = buildList {
        if (p.installed == null || !p.genuine) add(Step.INSTALL)
        if (!p.heliEnabled || !p.voiceEnabled) add(Step.ENABLE)
        if (!p.heliDefault) add(Step.PICK)
        if (p.otherVoice.isNotEmpty()) add(Step.MIC_KEY)
        if (!p.mic) add(Step.MICROPHONE)
    }
}
