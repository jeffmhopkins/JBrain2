package com.jbrain.app

import android.content.Context
import androidx.core.content.edit
import java.security.cert.X509Certificate

/** What this phone keeps of its pairing. None of it is secret: the key is in the Keystore, and the
 * certificate is no use without it. */
class Pairing(context: Context) {
    private val app = context.applicationContext
    private val prefs = context.getSharedPreferences("pairing", Context.MODE_PRIVATE)

    val certificate: X509Certificate? get() = prefs.getString("cert", null)?.let(Enrollment::certificate)
    val keyAlias: String? get() = prefs.getString("key", null)
    val words: List<String> get() = prefs.getString("words", null)?.split(" ").orEmpty()

    /** The box's name on the home network, from the QR its CA signed. */
    val homeHost: String? get() = prefs.getString("home", null)

    /** Whether the owner has let this phone in; until then the words are what to show. */
    var confirmed: Boolean
        get() = prefs.getBoolean("confirmed", false)
        set(value) = prefs.edit { putBoolean("confirmed", value) }

    /** The box lets in no phone that waited longer than this to be confirmed. */
    fun waitedTooLong(now: Long = System.currentTimeMillis()): Boolean =
        now - prefs.getLong("at", 0) > CONFIRM_WITHIN_MS

    /** The box's own IPv4 address at home, as the box last gave it. */
    var homeAddress: String?
        get() = prefs.getString("home4", null)
        set(value) = prefs.edit { putString("home4", value) }

    /** The box's public address, for when the phone is away; null until the box has given one. */
    var awayUrl: String?
        get() = prefs.getString("away", null)
        set(value) = prefs.edit {
            putString("away", value)
            remove("typed")
        }

    /** The public address is the owner's typing and not the box's word, so it may need correcting. */
    val awayTyped: Boolean get() = prefs.getBoolean("typed", false)

    fun typeAway(url: String) = prefs.edit {
        putString("away", url)
        putBoolean("typed", true)
    }

    /** Where the box last answered, for a network whose resolver has lost its name. */
    var lastAddress: String?
        get() = prefs.getString("address", null)
        set(value) = prefs.edit { putString("address", value) }

    fun save(paired: Enrollment.Paired, certPem: String, key: DeviceKey, home: String, away: String?) {
        // The new pairing may be to another box.
        LocationService.forget(app)
        prefs.edit(commit = true) {
            clear()
            putString("cert", certPem)
            putString("key", key.alias)
            putString("words", paired.words.joinToString(" "))
            putString("home", home)
            putString("away", away)
            putLong("at", System.currentTimeMillis())
        }
        DeviceKey.keepOnly(key.alias)
    }

    fun forget() {
        LocationService.forget(app)
        prefs.edit(commit = true) { clear() }
        DeviceKey.keepOnly(null)
    }

    private companion object {
        const val CONFIRM_WITHIN_MS = 15 * 60_000L
    }
}
