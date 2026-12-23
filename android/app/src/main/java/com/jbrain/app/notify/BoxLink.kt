package com.jbrain.app.notify

import com.jbrain.app.BoxTls
import com.jbrain.app.OWNER_HOST
import com.jbrain.app.Proof
import java.io.BufferedInputStream
import java.io.Closeable
import java.io.IOException
import java.io.InputStream
import java.net.Socket
import java.security.GeneralSecurityException
import java.security.Principal
import java.security.PrivateKey
import java.security.SecureRandom
import java.security.cert.CertPathValidator
import java.security.cert.CertificateException
import java.security.cert.CertificateFactory
import java.security.cert.PKIXParameters
import java.security.cert.TrustAnchor
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLHandshakeException
import javax.net.ssl.SSLPeerUnverifiedException
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLEngine
import javax.net.ssl.X509ExtendedKeyManager
import javax.net.ssl.X509TrustManager

/** One request to the box; [BoxLink] in the app, a fake in the tests. */
interface BoxSend {
    fun send(
        method: String,
        path: String,
        headers: Map<String, String> = emptyMap(),
        body: ByteArray? = null,
        readTimeoutMs: Int = BoxLink.READ_MS,
        held: (Closeable) -> Unit = {},
    ): BoxLink.Response
}

/** The app's own connection to the box, beside the WebView's: the same road ([dial], which is
 * what the WebView's proxy takes), the same proof of who it is (the Keystore key and its
 * certificate), and only the owner CA trusted for the box's name. One request per connection,
 * since a notification stream holds its connection and an ack is rare. */
class BoxLink(
    private val dial: () -> Socket,
    private val identity: () -> Identity?,
    private val ca: X509Certificate,
    private val host: String = OWNER_HOST,
) : BoxSend {
    class Identity(val key: PrivateKey, val chain: Array<X509Certificate>)

    class Response(
        val status: Int,
        private val headers: Map<String, List<String>>,
        val body: InputStream,
        private val line: Closeable,
    ) : Closeable {
        fun header(name: String): List<String> = headers[name.lowercase()].orEmpty()
        override fun close() = line.close()
    }

    override fun send(
        method: String,
        path: String,
        headers: Map<String, String>,
        body: ByteArray?,
        readTimeoutMs: Int,
        held: (Closeable) -> Unit,
    ): Response {
        val me = identity() ?: throw IOException("not paired")
        val raw = dial()
        // The plain socket, so a stop can cut the line at any stage, handshake included, and
        // without a TLS goodbye (network I/O) on the caller's thread.
        held(raw)
        try {
            raw.soTimeout = READ_MS
            val tls = BoxTls.offer(context(me).socketFactory.createSocket(raw, host, PORT, true) as SSLSocket)
            tls.soTimeout = READ_MS
            tls.startHandshake()
            tls.soTimeout = readTimeoutMs
            // The anchor alone would let any certificate the owner CA ever signed stand in.
            if (!HttpsURLConnection.getDefaultHostnameVerifier().verify(host, tls.session)) {
                throw SSLPeerUnverifiedException(host)
            }
            tls.outputStream.run {
                write(Http.request(method, path, host, headers, body))
                flush()
            }
            val input = BufferedInputStream(tls.inputStream)
            val (status, heads) = Http.head(input)
            return Response(status, heads, Http.body(input, heads), tls)
        } catch (e: Exception) {
            raw.close()
            throw e as? IOException ?: IOException(e)
        }
    }

    private fun context(me: Identity): SSLContext =
        BoxTls.context().apply { init(arrayOf(Phone(me)), arrayOf(OwnerCa(ca)), SecureRandom()) }

    /** The owner CA and nothing else, checked by PKIX directly. The platform's trust managers
     * would bring the network security config's policies (certificate transparency among them),
     * which this CA, logging nothing, can never meet; the WebView's config turns them off by
     * name, and this is the same choice for the app's own line. */
    @Suppress("CustomX509TrustManager")
    internal class OwnerCa(private val ca: X509Certificate) : X509TrustManager {
        override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
            if (chain.isEmpty()) throw CertificateException("no chain")
            try {
                val path = CertificateFactory.getInstance("X.509").generateCertPath(chain.toList())
                val params = PKIXParameters(setOf(TrustAnchor(ca, null))).apply { isRevocationEnabled = false }
                CertPathValidator.getInstance("PKIX").validate(path, params)
            } catch (e: GeneralSecurityException) {
                throw e as? CertificateException ?: CertificateException(e)
            }
        }

        override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) =
            throw CertificateException("a client only")

        override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf(ca)
    }

    /** Offers the one identity this phone has, whatever the box asks for: the box knows no other. */
    private class Phone(private val me: Identity) : X509ExtendedKeyManager() {
        override fun chooseClientAlias(keyType: Array<String>?, issuers: Array<Principal>?, socket: Socket?) = ALIAS
        override fun chooseEngineClientAlias(keyType: Array<String>?, issuers: Array<Principal>?, engine: SSLEngine?) = ALIAS
        override fun getClientAliases(keyType: String?, issuers: Array<Principal>?) = arrayOf(ALIAS)
        override fun getCertificateChain(alias: String?) = me.chain
        override fun getPrivateKey(alias: String?) = me.key
        override fun getServerAliases(keyType: String?, issuers: Array<Principal>?): Array<String>? = null
        override fun chooseServerAlias(keyType: String?, issuers: Array<Principal>?, socket: Socket?): String? = null
    }

    /** Whether the box is at the other end of a socket. Its certificate says so in its first reply, so
     * this needs no identity of the phone's, which a stranger there has no business seeing. */
    class Prover(ca: X509Certificate) : (Socket) -> Proof {
        private val tls = BoxTls.context().apply { init(null, arrayOf(OwnerCa(ca)), SecureRandom()) }

        override fun invoke(raw: Socket): Proof {
            raw.soTimeout = PROOF_MS
            val line = BoxTls.offer(tls.socketFactory.createSocket(raw, OWNER_HOST, PORT, true) as SSLSocket)
            try {
                line.startHandshake()
            } catch (e: SSLHandshakeException) {
                // The box takes only the post-quantum key exchange. A phone whose own TLS has none is
                // turned away before it sees a certificate, though its WebView would be let in. So may
                // a stranger turn it away: the WebView's own try settles it ([BoxPath.hungUp]).
                val told = e.message.orEmpty()
                return if (told.contains("alert", true) && told.contains("handshake", true)) Proof.MAYBE else Proof.STRANGER
            }
            val named = HttpsURLConnection.getDefaultHostnameVerifier().verify(OWNER_HOST, line.session)
            return if (named) Proof.BOX else Proof.STRANGER
        }
    }

    companion object {
        private const val PROOF_MS = 3_000
        const val READ_MS = 15_000
        private const val ALIAS = "phone"
        // The port the WebView asks for; the box listens elsewhere, and [dial] knows where.
        private const val PORT = 443
    }
}
