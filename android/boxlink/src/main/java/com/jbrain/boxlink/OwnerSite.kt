package com.jbrain.boxlink

import java.io.IOException
import java.net.Socket
import java.security.PrivateKey
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.KeyManager
import javax.net.ssl.SNIHostName
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLException
import javax.net.ssl.SSLSocket

/** The owner site, called from outside the WebView: the phone's location tracker and the watch's
 * talk. It reaches the box the way the WebView's proxy does, shows the device's key, and trusts nothing but a
 * certificate the owner CA issued for the box's private name, the same rule the WebView keeps. */
class OwnerSite(
    private val dial: () -> Socket,
    private val credentials: () -> Pair<PrivateKey, X509Certificate>?,
    private val ownerCa: X509Certificate,
) {
    /** One request and its answer, read whole up to [max] bytes within [timeoutMs]: the defaults fit
     * every JSON reply but a home-screen widget's, whose picture is larger and whose run on the box
     * can take up to two minutes. */
    fun call(method: String, path: String, body: String?, max: Int = MAX_REPLY, timeoutMs: Int = TIMEOUT_MS): Http.Answer =
        open(timeoutMs).use {
            it.outputStream.apply {
                write(Http.request(method, OWNER_HOST, path, body))
                flush()
            }
            Http.read(it.inputStream, max)
        }

    /** A line to the owner site that has shown this device's key and checked the box's: for a caller
     * that streams its own request, as the watch's talk does. */
    fun open(timeoutMs: Int = TIMEOUT_MS): SSLSocket {
        val (key, cert) = credentials() ?: throw IOException("not paired")
        val raw = dial()
        val tls = try {
            raw.soTimeout = timeoutMs
            BoxTls.offer(context(key, cert).socketFactory.createSocket(raw, OWNER_HOST, HomePath.PORT, true) as SSLSocket)
        } catch (e: Exception) {
            raw.close()
            throw e
        }
        try {
            tls.sslParameters = tls.sslParameters.apply {
                endpointIdentificationAlgorithm = "HTTPS"
                serverNames = listOf(SNIHostName(OWNER_HOST))
            }
            tls.startHandshake()
            if (!HttpsURLConnection.getDefaultHostnameVerifier().verify(OWNER_HOST, tls.session)) {
                throw SSLException("not the box")
            }
            return tls
        } catch (e: Exception) {
            tls.close()
            throw e
        }
    }

    private fun context(key: PrivateKey, cert: X509Certificate): SSLContext {
        // The owner CA alone, checked as the phone's BoxLink checks it: the platform's trust managers bring the
        // network security config's certificate transparency, which this CA can never meet.
        return BoxTls.context().apply {
            init(arrayOf<KeyManager>(ClientKey(key, cert)), arrayOf(OwnerCaTrust(ownerCa)), null)
        }
    }

    private companion object {
        const val TIMEOUT_MS = 15_000
        const val MAX_REPLY = 64 * 1024
    }
}
