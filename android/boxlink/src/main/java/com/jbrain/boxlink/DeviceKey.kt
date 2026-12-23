package com.jbrain.boxlink

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.PublicKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.UUID

/** The phone's identity: a P-384 key made in the phone's secure hardware, which never gives it up.
 * Not StrongBox, which makes only P-256 keys and the box refuses those. */
class DeviceKey private constructor(val alias: String) {
    private val entry = store().getEntry(alias, null) as KeyStore.PrivateKeyEntry
    val private: PrivateKey get() = entry.privateKey
    val public: PublicKey get() = entry.certificate.publicKey

    fun sign(data: ByteArray): ByteArray =
        Signature.getInstance("SHA384withECDSA").run {
            initSign(private)
            update(data)
            sign()
        }

    companion object {
        private const val PREFIX = "jbrain-device-"

        private fun store() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

        /** A new key, under a name of its own: every scan enrolls a fresh one, and the phone's
         * working key must survive a pairing that fails. */
        fun create(): DeviceKey = make(unlockedOnly = false)

        /** The watch's key, which signs nothing while the watch is locked: a watch off its owner's
         * wrist locks, and then it is no way into the box. The phone's key is not made so, as its
         * location tracker and notifications reach the box from a phone in a pocket. */
        fun createUnlockedOnly(): DeviceKey = make(unlockedOnly = true)

        private fun make(unlockedOnly: Boolean): DeviceKey {
            val alias = PREFIX + UUID.randomUUID()
            KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore").run {
                initialize(
                    KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
                        .setAlgorithmParameterSpec(ECGenParameterSpec("secp384r1"))
                        // NONE for a WebView that hands over the digest already made, and for the
                        // bundled Conscrypt, whose TLS client signature is NONEwithECDSA over the
                        // digest BoringSSL made (CryptoUpcalls): so the watch's key needs it too.
                        .setDigests(KeyProperties.DIGEST_SHA384, KeyProperties.DIGEST_NONE)
                        .setUnlockedDeviceRequired(unlockedOnly)
                        .build(),
                )
                generateKeyPair()
            }
            return DeviceKey(alias)
        }

        fun load(alias: String): DeviceKey? =
            if (store().isKeyEntry(alias)) DeviceKey(alias) else null

        /** Drops every key but [alias]. */
        fun keepOnly(alias: String?) {
            val store = store()
            store.aliases().toList()
                .filter { it.startsWith(PREFIX) && it != alias }
                .forEach(store::deleteEntry)
        }
    }
}
