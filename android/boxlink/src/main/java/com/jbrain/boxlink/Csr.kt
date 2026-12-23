package com.jbrain.boxlink

import java.security.PublicKey
import java.util.Base64

/** A PKCS#10 certificate request, written out by hand because Android has no public class for one
 * and this is all the ASN.1 the app needs. The box takes only the key from it. */
object Csr {
    // 1.2.840.10045.4.3.3, ecdsa-with-SHA384
    private val ECDSA_SHA384 = seq(tlv(0x06, bytes(0x2a, 0x86, 0x48, 0xce, 0x3d, 0x04, 0x03, 0x03)))
    // 2.5.4.3, commonName
    private val COMMON_NAME = tlv(0x06, bytes(0x55, 0x04, 0x03))

    /** [sign] is SHA384withECDSA with the private half of [key], which never leaves the Keystore. */
    fun pem(key: PublicKey, sign: (ByteArray) -> ByteArray): String {
        val name = seq(tlv(0x31, seq(COMMON_NAME + tlv(0x0c, "JBrain phone".toByteArray()))))
        val info = seq(tlv(0x02, bytes(0)) + name + key.encoded + tlv(0xa0, ByteArray(0)))
        val der = seq(info + ECDSA_SHA384 + tlv(0x03, bytes(0) + sign(info)))
        val body = Base64.getMimeEncoder(64, "\n".toByteArray()).encodeToString(der)
        return "-----BEGIN CERTIFICATE REQUEST-----\n$body\n-----END CERTIFICATE REQUEST-----\n"
    }

    private fun seq(content: ByteArray) = tlv(0x30, content)

    private fun tlv(tag: Int, content: ByteArray): ByteArray {
        val n = content.size
        val length = when {
            n < 0x80 -> bytes(n)
            n < 0x100 -> bytes(0x81, n)
            else -> bytes(0x82, n shr 8, n)
        }
        return bytes(tag) + length + content
    }

    private fun bytes(vararg v: Int) = ByteArray(v.size) { v[it].toByte() }
}
