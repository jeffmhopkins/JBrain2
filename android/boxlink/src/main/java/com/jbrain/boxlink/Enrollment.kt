package com.jbrain.boxlink

import org.json.JSONException
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.net.URI
import java.security.GeneralSecurityException
import java.security.MessageDigest
import java.security.PublicKey
import java.security.Signature
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.util.Base64
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** The phone's half of pairing by QR; the box's is `backend/src/jbrain/owner_tunnel/enrollment.py`
 * and the two must agree byte for byte. Pure JVM code, so all of it is unit-tested.
 *
 * The code in the QR is not a secret and proves nothing about who drew it. What proves the box is
 * its owner CA's signature over the whole exchange ([verify]), checked with the certificate this
 * build carries, before the phone shows words or keeps anything. */
object Enrollment {
    private const val FORMAT = 1
    private const val WORD_COUNT = 6
    private val APP_TO_BOX = "jbrain-enroll app->box\u0000".toByteArray()
    private val BOX_SIGNED = "jbrain-enroll box signed\u0000".toByteArray()
    private val WORDS_LABEL = "jbrain-enroll words\u0000".toByteArray()

    /** Why a pairing did not go through, for the screen to say. */
    enum class Problem { NOT_OUR_BOX, EXPIRED, UNREACHABLE, FAILED }

    class Refused(val problem: Problem, cause: Throwable? = null) : Exception(problem.name, cause)

    /** A scanned QR. [text] is kept as it was read, since the box signs it whole. */
    class Qr(val text: String, val code: ByteArray, val lan: String, val away: String?)

    /** The box's answer, once [verify] has passed it. */
    class Paired(val deviceId: String, val certificate: X509Certificate, val words: List<String>)

    /** The QR if it is a pairing code of the box this app was built for; null when it is some
     * other QR altogether. Throws [Problem.NOT_OUR_BOX] for another box's pairing code, before a
     * key is made or anything is sent. */
    fun read(text: String, ownerCaPin: String): Qr? {
        val o = try {
            JSONObject(text)
        } catch (_: JSONException) {
            return null
        }
        if (!o.has("code") || !o.has("ca")) return null
        if (o.optInt("v") != FORMAT || o.optString("ca") != ownerCaPin) throw Refused(Problem.NOT_OUR_BOX)
        val code = decode(o.optString("code"))
        val lan = o.optString("lan")
        val uri = runCatching { URI(lan) }.getOrNull()
        if (code?.size != 32 || uri?.scheme != "https" || uri.host == null) throw Refused(Problem.NOT_OUR_BOX)
        return Qr(text, code, lan, Tunnel.origin(o.optString("public")))
    }

    fun appMac(code: ByteArray, csrPem: String): ByteArray =
        Mac.getInstance("HmacSHA256").run {
            init(SecretKeySpec(code, algorithm))
            doFinal(APP_TO_BOX + csrPem.toByteArray())
        }

    fun request(csrPem: String, label: String, mac: ByteArray): String =
        JSONObject().put("csr", csrPem).put("label", label).put("mac", encode(mac)).toString()

    /** Checks the box's [reply] to the request made with [mac] and [key] after scanning [qr], and
     * throws unless this build's owner CA signed exactly that exchange. */
    fun verify(reply: String, qr: Qr, mac: ByteArray, key: PublicKey, ownerCa: X509Certificate): Paired {
        try {
            val o = JSONObject(reply)
            val id = o.getString("device_id")
            val cert = o.getString("cert")
            val statement = statement(qr.text, mac, id, cert, o.getString("owner_ca"), o.getString("enroll_ca"))
            val signed = Signature.getInstance("SHA384withECDSA").run {
                initVerify(ownerCa.publicKey)
                update(statement)
                verify(decode(o.getString("sig")) ?: ByteArray(0))
            }
            val certificate = certificate(cert)
            if (!signed || certificate.publicKey != key) throw Refused(Problem.NOT_OUR_BOX)
            // Made here from this phone's own key, never taken from the reply.
            return Paired(id, certificate, words(key, id))
        } catch (e: JSONException) {
            throw Refused(Problem.NOT_OUR_BOX, e)
        } catch (e: GeneralSecurityException) {
            throw Refused(Problem.NOT_OUR_BOX, e)
        }
    }

    fun statement(qr: String, mac: ByteArray, vararg issued: String): ByteArray {
        val out = ByteArrayOutputStream()
        out.write(BOX_SIGNED)
        out.write(mac)
        for (part in listOf(qr, *issued).map { it.toByteArray() }) {
            for (shift in intArrayOf(24, 16, 8, 0)) out.write(part.size ushr shift)
            out.write(part)
        }
        return out.toByteArray()
    }

    fun words(key: PublicKey, deviceId: String): List<String> {
        val hash = MessageDigest.getInstance("SHA-256").digest(point(key))
        val digest = MessageDigest.getInstance("SHA-256").run {
            update(WORDS_LABEL)
            update(hash)
            digest(deviceId.toByteArray())
        }
        return digest.take(WORD_COUNT).map { WORDS[it.toInt() and 0xff] }
    }

    /** Four characters both ends of a hand-over show (the phone's Add a watch, the watch's Join
     * screen), so the owner sees the code reached this watch and not some other device on the
     * Wi-Fi before tapping Join. Of the QR's contents as the watch reads them: trimmed. */
    fun handoverCheck(qrText: String): String =
        MessageDigest.getInstance("SHA-256").digest(qrText.trim().toByteArray())
            .take(2).joinToString("") { "%02X".format(it.toInt() and 0xff) }

    /** The certificate's key as the QR names it: base64 of the SHA-256 of its public key's DER. */
    fun pin(cert: X509Certificate): String =
        Base64.getEncoder().encodeToString(MessageDigest.getInstance("SHA-256").digest(cert.publicKey.encoded))

    fun certificate(pem: String): X509Certificate =
        CertificateFactory.getInstance("X.509").generateCertificate(pem.byteInputStream()) as X509Certificate

    /** The uncompressed point, which a P-384 key's DER always ends with. */
    private fun point(key: PublicKey): ByteArray = key.encoded.takeLast(1 + 2 * 48).toByteArray()

    private fun encode(data: ByteArray): String = Base64.getUrlEncoder().withoutPadding().encodeToString(data)

    private fun decode(text: String): ByteArray? =
        runCatching { Base64.getUrlDecoder().decode(text) }.getOrNull()
}
