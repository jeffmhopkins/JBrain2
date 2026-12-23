package com.jbrain.watch

import android.content.Context
import com.jbrain.boxlink.DeviceKey
import com.jbrain.boxlink.Enrollment
import java.security.cert.X509Certificate

/** What this watch keeps of its pairing, as the phone app's `Pairing` does. None of it is secret: the
 * key is in the Keystore, and the certificate is no use without it. */
class WatchPairing(context: Context) {
    private val prefs = context.getSharedPreferences("pairing", Context.MODE_PRIVATE)

    val certificate: X509Certificate? get() = prefs.getString("cert", null)?.let(Enrollment::certificate)
    val keyAlias: String? get() = prefs.getString("key", null)
    val words: List<String> get() = prefs.getString("words", null)?.split(" ").orEmpty()
    val homeHost: String? get() = prefs.getString("home", null)
    val awayUrl: String? get() = prefs.getString("away", null)

    val paired: Boolean get() = certificate != null && keyAlias?.let(DeviceKey::load) != null

    /** The words were looked at on the watch; until then they are what it shows. */
    var wordsSeen: Boolean
        get() = prefs.getBoolean("seen", false)
        set(value) = prefs.edit().putBoolean("seen", value).apply()

    /** Where the box last answered at home, for a network whose resolver has lost its name. */
    var lastAddress: String?
        get() = prefs.getString("address", null)
        set(value) = prefs.edit().putString("address", value).apply()

    fun save(paired: Enrollment.Paired, certPem: String, key: DeviceKey, home: String, away: String?) {
        prefs.edit().clear()
            .putString("cert", certPem)
            .putString("key", key.alias)
            .putString("words", paired.words.joinToString(" "))
            .putString("home", home)
            .putString("away", away)
            .commit()
        DeviceKey.keepOnly(key.alias)
    }

    fun forget() {
        prefs.edit().clear().commit()
        DeviceKey.keepOnly(null)
    }
}
