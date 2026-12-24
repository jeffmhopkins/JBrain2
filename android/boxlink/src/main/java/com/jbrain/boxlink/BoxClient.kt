package com.jbrain.boxlink

import java.io.IOException
import java.net.URI
import java.net.URL
import java.net.URLConnection
import java.security.SecureRandom
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager

/** Sends one enrollment to the box over its home-network site.
 *
 * That site's certificate is deliberately not checked here. The box has no way to prove itself on
 * this connection that the scanned code could not have faked, so the proof is in the answer: the
 * owner CA's signature over the QR, the request and everything returned ([Enrollment.verify]).
 * Nothing sent is secret: a public key, the phone's name, and a MAC made with the code on show. */
class BoxClient(
    private val open: (URL) -> HttpsURLConnection = { connect(it) },
    private val post: ((URL, String) -> Answer)? = null,
) {
    class Answer(val status: Int, val body: String)

    fun enroll(lan: String, body: String): Answer {
        val url = URI(lan).resolve("/api/owner-devices/enroll").toURL()
        post?.let { return it(url, body) }
        val http = open(url)
        try {
            http.requestMethod = "POST"
            http.connectTimeout = TIMEOUT_MS
            http.readTimeout = TIMEOUT_MS
            http.instanceFollowRedirects = false
            http.doOutput = true
            http.setRequestProperty("Content-Type", "application/json")
            http.outputStream.use { it.write(body.toByteArray()) }
            val status = http.responseCode
            val stream = if (status < 400) http.inputStream else http.errorStream
            val text = stream?.use { it.readNBytes(MAX_REPLY).decodeToString() }.orEmpty()
            return Answer(status, text)
        } finally {
            http.disconnect()
        }
    }

    companion object {
        private const val TIMEOUT_MS = 10_000
        private const val MAX_REPLY = 64 * 1024

        /** Enrolls over [lan] by the box's IPv4 address first ([HomePath]): a client that dials the
         * name itself may take its IPv6 address, which the box's container network relays, so the box
         * can't see the call comes from home and refuses it as from elsewhere. The watch met exactly
         * that: "The code ran out" for a code just handed over (2026-12-24). */
        fun overLan(lan: Lan, address: String? = null): BoxClient = BoxClient(post = { url, body ->
            val port = if (url.port > 0) url.port else 443
            // [address], the box's own IPv4 address as the phone had it, comes before any IPv6 the name has.
            val home = HomePath(name = { url.host }, port = port, address = { address })
            // HomePath swallows a failed lookup; said here, it tells the owner the name is the trouble.
            if (home.candidates(lan).isEmpty()) throw java.net.UnknownHostException(url.host)
            val raw = home.dial(lan)
            val tls = try {
                unchecked().createSocket(raw, url.host, port, true) as javax.net.ssl.SSLSocket
            } catch (e: IOException) {
                raw.close()
                throw e
            }
            tls.use {
                it.soTimeout = TIMEOUT_MS
                it.startHandshake()
                it.outputStream.write(Http.request("POST", url.host, url.path, body))
                it.outputStream.flush()
                val answer = Http.read(it.inputStream, MAX_REPLY)
                Answer(answer.status, answer.body)
            }
        })

        private fun unchecked() = SSLContext.getInstance("TLS").run {
            init(null, arrayOf(Unchecked), SecureRandom())
            socketFactory
        }

        /** The whole exchange: a new key, the request, and the checked answer. */
        fun pair(client: BoxClient, qr: Enrollment.Qr, key: DeviceKey, label: String, ownerCa: X509Certificate):
            Pair<Enrollment.Paired, String> {
            val csr = Csr.pem(key.public, key::sign)
            val mac = Enrollment.appMac(qr.code, csr)
            val answer = try {
                client.enroll(qr.lan, Enrollment.request(csr, label, mac))
            } catch (e: IOException) {
                throw Enrollment.Refused(Enrollment.Problem.UNREACHABLE, e)
            }
            when (answer.status) {
                200 -> Unit
                // The code was used, stopped or ran out; the box doesn't say which.
                403 -> throw Enrollment.Refused(Enrollment.Problem.EXPIRED)
                else -> throw Enrollment.Refused(Enrollment.Problem.FAILED)
            }
            val paired = Enrollment.verify(answer.body, qr, mac, key.public, ownerCa)
            return paired to org.json.JSONObject(answer.body).getString("cert")
        }

        /** [open] is how the connection is made: a watch makes it on its home Wi-Fi. */
        fun connect(url: URL, open: (URL) -> URLConnection = { it.openConnection(java.net.Proxy.NO_PROXY) }): HttpsURLConnection =
            (open(url) as HttpsURLConnection).apply {
                sslSocketFactory = unchecked()
                setHostnameVerifier { _, _ -> true }
            }

        @Suppress("CustomX509TrustManager", "TrustAllX509TrustManager") // see the class comment
        private object Unchecked : X509TrustManager {
            override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) = Unit
            override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) = Unit
            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }
    }
}
