package com.jbrain.app

import java.io.IOException
import java.net.Socket
import java.security.KeyStore
import java.security.Principal
import java.security.PrivateKey
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.KeyManager
import javax.net.ssl.SNIHostName
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLException
import javax.net.ssl.SSLSocket
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509ExtendedKeyManager

/** The owner site, called from outside the WebView: the location tracker's own requests. It
 * reaches the box the way the WebView's proxy does, shows the phone's key, and trusts nothing but a
 * certificate the owner CA issued for the box's private name, the same rule the WebView keeps. */
class OwnerSite(
    private val dial: () -> Socket,
    private val credentials: () -> Pair<PrivateKey, X509Certificate>?,
    private val ownerCa: X509Certificate,
) {
    fun call(method: String, path: String, body: String?): Http.Answer {
        val (key, cert) = credentials() ?: throw IOException("not paired")
        val raw = dial()
        val tls = try {
            raw.soTimeout = TIMEOUT_MS
            BoxTls.offer(context(key, cert).socketFactory.createSocket(raw, OWNER_HOST, HomePath.PORT, true) as SSLSocket)
        } catch (e: Exception) {
            raw.close()
            throw e
        }
        tls.use {
            it.sslParameters = it.sslParameters.apply {
                endpointIdentificationAlgorithm = "HTTPS"
                serverNames = listOf(SNIHostName(OWNER_HOST))
            }
            it.startHandshake()
            if (!HttpsURLConnection.getDefaultHostnameVerifier().verify(OWNER_HOST, it.session)) {
                throw SSLException("not the box")
            }
            it.outputStream.apply {
                write(Http.request(method, OWNER_HOST, path, body))
                flush()
            }
            return Http.read(it.inputStream, MAX_REPLY)
        }
    }

    private fun context(key: PrivateKey, cert: X509Certificate): SSLContext {
        val anchors = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
            load(null)
            setCertificateEntry("owner", ownerCa)
        }
        val trust = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm()).apply { init(anchors) }
        return BoxTls.context().apply {
            init(arrayOf<KeyManager>(PhoneKey(key, cert)), trust.trustManagers, null)
        }
    }

    /** Offers the one key this phone has, and only to a box asking for an EC key. */
    private class PhoneKey(private val key: PrivateKey, private val cert: X509Certificate) : X509ExtendedKeyManager() {
        private fun ours(types: Array<out String>?) = if (types == null || "EC" in types) ALIAS else null

        override fun chooseClientAlias(keyType: Array<out String>?, issuers: Array<out Principal>?, socket: Socket?) =
            ours(keyType)

        override fun chooseEngineClientAlias(
            keyType: Array<out String>?,
            issuers: Array<out Principal>?,
            engine: javax.net.ssl.SSLEngine?,
        ) = ours(keyType)

        override fun getClientAliases(keyType: String?, issuers: Array<out Principal>?) = arrayOf(ALIAS)

        override fun getServerAliases(keyType: String?, issuers: Array<out Principal>?): Array<String>? = null

        override fun chooseServerAlias(keyType: String?, issuers: Array<out Principal>?, socket: Socket?): String? = null

        override fun getCertificateChain(alias: String?) = if (alias == ALIAS) arrayOf(cert) else null

        override fun getPrivateKey(alias: String?) = if (alias == ALIAS) key else null
    }

    private companion object {
        const val ALIAS = "phone"
        const val TIMEOUT_MS = 15_000
        const val MAX_REPLY = 64 * 1024
    }
}
