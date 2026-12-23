package com.jbrain.boxlink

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
import javax.net.ssl.SSLEngine
import javax.net.ssl.SSLHandshakeException
import javax.net.ssl.SSLSocket
import javax.net.ssl.X509ExtendedKeyManager
import javax.net.ssl.X509TrustManager

/** The box's private name. It resolves nowhere; only the apps' own roads ([BoxPath]) know the way. */
const val OWNER_HOST = "owner.jbrain.home.arpa"

/** The owner CA and nothing else, checked by PKIX directly. The platform's trust managers
 * would bring the network security config's policies (certificate transparency among them),
 * which this CA, logging nothing, can never meet; the WebView's config turns them off by
 * name, and this is the same choice for the apps' own lines. */
@Suppress("CustomX509TrustManager")
class OwnerCaTrust(private val ca: X509Certificate) : X509TrustManager {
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

/** Offers the one key this device has, and only to a box asking for an EC key. */
class ClientKey(private val key: PrivateKey, private val cert: X509Certificate) : X509ExtendedKeyManager() {
    private fun ours(types: Array<out String>?) = if (types == null || "EC" in types) ALIAS else null

    override fun chooseClientAlias(keyType: Array<out String>?, issuers: Array<out Principal>?, socket: Socket?) =
        ours(keyType)

    override fun chooseEngineClientAlias(keyType: Array<out String>?, issuers: Array<out Principal>?, engine: SSLEngine?) =
        ours(keyType)

    override fun getClientAliases(keyType: String?, issuers: Array<out Principal>?) = arrayOf(ALIAS)

    override fun getServerAliases(keyType: String?, issuers: Array<out Principal>?): Array<String>? = null

    override fun chooseServerAlias(keyType: String?, issuers: Array<out Principal>?, socket: Socket?): String? = null

    override fun getCertificateChain(alias: String?) = if (alias == ALIAS) arrayOf(cert) else null

    override fun getPrivateKey(alias: String?) = if (alias == ALIAS) key else null

    private companion object {
        const val ALIAS = "phone"
    }
}

/** Whether the box is at the other end of a socket. Its certificate says so in its first reply, so
 * this needs no identity of the device's, which a stranger there has no business seeing. */
class BoxProver(ca: X509Certificate) : (Socket) -> Proof {
    private val tls = BoxTls.context().apply { init(null, arrayOf(OwnerCaTrust(ca)), SecureRandom()) }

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

    private companion object {
        const val PROOF_MS = 3_000
        // The port the WebView asks for; the box listens elsewhere, and the road knows where.
        const val PORT = 443
    }
}
