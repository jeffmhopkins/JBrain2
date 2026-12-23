package com.jbrain.boxlink

import org.json.JSONObject
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.PublicKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.security.spec.X509EncodedKeySpec
import java.util.Base64

/** Against one exchange the box's own code made (backend/tests/unit/test_android_vector.py). */
class EnrollmentTest {
    private val v = JSONObject(javaClass.getResource("/enrollment.json")!!.readText())
    private val ca = Enrollment.certificate(v.getString("owner_ca"))
    private val pin = Enrollment.pin(ca)
    private val key: PublicKey =
        KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(Base64.getDecoder().decode(v.getString("key"))))
    private val qr = Enrollment.read(v.getString("qr"), pin)!!
    private val mac = Enrollment.appMac(qr.code, v.getString("csr"))
    private val reply = v.getJSONObject("reply")

    private fun verify(
        reply: JSONObject = this.reply,
        qr: Enrollment.Qr = this.qr,
        mac: ByteArray = this.mac,
        key: PublicKey = this.key,
    ) = Enrollment.verify(reply.toString(), qr, mac, key, ca)

    private fun refused(problem: Enrollment.Problem, run: () -> Any?) =
        assertEquals(problem, assertThrows(Enrollment.Refused::class.java) { run() }.problem)

    @Test
    fun `both ends of a hand-over show the same four characters, of the code alone`() {
        val text = v.getString("qr")
        val check = Enrollment.handoverCheck(text)
        assertEquals(true, check.matches(Regex("[0-9A-F]{4}")))
        assertEquals(check, Enrollment.handoverCheck("$text\n"))
        // Pinned, so a change to it on one end alone fails here, not in the owner's hands.
        assertEquals("2CF2", Enrollment.handoverCheck("hello"))
        assertEquals(false, check == Enrollment.handoverCheck(text.replaceFirst('"', ' ')))
    }

    @Test
    fun `reads the box's own code`() {
        assertEquals("https://jbrain.local", qr.lan)
        assertEquals("https://example.test", qr.away)
        assertArrayEquals(ByteArray(32) { it.toByte() }, qr.code)
        assertEquals(v.getString("mac"), Base64.getUrlEncoder().withoutPadding().encodeToString(mac))
    }

    @Test
    fun `another box's code is refused before anything is sent`() {
        val other = JSONObject(v.getString("qr")).put("ca", "someone else").toString()
        refused(Enrollment.Problem.NOT_OUR_BOX) { Enrollment.read(other, pin) }
        val newer = JSONObject(v.getString("qr")).put("v", 2).toString()
        refused(Enrollment.Problem.NOT_OUR_BOX) { Enrollment.read(newer, pin) }
        for (lan in listOf("http://jbrain.local", "jbrain.local", "")) {
            val plain = JSONObject(v.getString("qr")).put("lan", lan).toString()
            refused(Enrollment.Problem.NOT_OUR_BOX) { Enrollment.read(plain, pin) }
        }
    }

    @Test
    fun `any other QR in view is let pass`() {
        assertNull(Enrollment.read("https://example.com/menu", pin))
        assertNull(Enrollment.read("{\"wifi\":1}", pin))
    }

    @Test
    fun `a signed reply gives this phone's words, not the reply's`() {
        val paired = verify()
        assertEquals(List(6) { v.getJSONArray("words").getString(it) }, paired.words)
        assertEquals(reply.getString("device_id"), paired.deviceId)
        assertEquals(key, paired.certificate.publicKey)
    }

    @Test
    fun `whatever the box did not sign is refused`() {
        fun changed(name: String, value: String) = JSONObject(reply.toString()).put(name, value)
        // A fake box looking for an id that makes this phone show another one's words.
        refused(Enrollment.Problem.NOT_OUR_BOX) { verify(changed("device_id", "another")) }
        refused(Enrollment.Problem.NOT_OUR_BOX) { verify(changed("enroll_ca", reply.getString("owner_ca"))) }
        refused(Enrollment.Problem.NOT_OUR_BOX) { verify(changed("sig", "")) }
        refused(Enrollment.Problem.NOT_OUR_BOX) { verify(changed("sig", "!!")) }
        refused(Enrollment.Problem.NOT_OUR_BOX) { verify(JSONObject()) }
        // A code whose address was planted, and an answer to some other request.
        val planted = Enrollment.read(JSONObject(v.getString("qr")).put("lan", "https://evil.test").toString(), pin)!!
        refused(Enrollment.Problem.NOT_OUR_BOX) { verify(qr = planted) }
        refused(Enrollment.Problem.NOT_OUR_BOX) { verify(mac = ByteArray(32)) }
    }

    @Test
    fun `a signature by the CA the reply brings along is worth nothing`() {
        val fake = newKey()
        val statement = Enrollment.statement(
            qr.text, mac, "chosen", reply.getString("cert"), reply.getString("owner_ca"), reply.getString("enroll_ca"),
        )
        val sig = Signature.getInstance("SHA384withECDSA").run { initSign(fake.private); update(statement); sign() }
        val forged = JSONObject(reply.toString()).put("device_id", "chosen")
            .put("sig", Base64.getUrlEncoder().withoutPadding().encodeToString(sig))
        refused(Enrollment.Problem.NOT_OUR_BOX) { verify(forged) }
    }

    @Test
    fun `a certificate for another key is refused`() {
        refused(Enrollment.Problem.NOT_OUR_BOX) { verify(key = newKey().public) }
    }

    @Test
    fun `a request is signed by the key in it`() {
        val pair = newKey()
        val sign = { data: ByteArray ->
            Signature.getInstance("SHA384withECDSA").run { initSign(pair.private); update(data); sign() }
        }
        var signed: ByteArray? = null
        val pem = Csr.pem(pair.public) { signed = it; sign(it) }
        val der = Base64.getMimeDecoder().decode(pem.lines().filterNot { it.startsWith("-") }.joinToString(""))
        // The signed part sits whole inside the request, after the outer header.
        assertArrayEquals(signed, der.copyOfRange(4, 4 + signed!!.size))
        assertNotNull(pem.lines().firstOrNull { it == "-----BEGIN CERTIFICATE REQUEST-----" })
        System.getProperty("csr.out")?.let { java.io.File(it).writeText(pem) }
    }

    private fun newKey() = KeyPairGenerator.getInstance("EC").run {
        initialize(ECGenParameterSpec("secp384r1"))
        generateKeyPair()
    }
}
