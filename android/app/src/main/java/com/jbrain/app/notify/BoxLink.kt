package com.jbrain.app.notify

import com.jbrain.boxlink.BoxTls
import com.jbrain.boxlink.OWNER_HOST
import com.jbrain.boxlink.OwnerCaTrust
import java.io.BufferedInputStream
import java.io.Closeable
import java.io.IOException
import java.io.InputStream
import java.net.Socket
import java.security.Principal
import java.security.PrivateKey
import java.security.SecureRandom
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLPeerUnverifiedException
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLEngine
import javax.net.ssl.X509ExtendedKeyManager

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
        val (raw, tls) = line(readTimeoutMs, held)
        try {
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

    /** Dialed, handshaken and checked: the box's own name under the owner CA, the phone's key offered. */
    private fun line(readTimeoutMs: Int, held: (Closeable) -> Unit): Pair<Socket, SSLSocket> {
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
            return raw to tls
        } catch (e: Exception) {
            raw.close()
            throw e as? IOException ?: IOException(e)
        }
    }

    /** A POST whose body is sent as it is made: dialed now, so the handshake is done while the owner
     * is still speaking, and only the answer is left to wait for at the end (the watch's talk works
     * the same way). */
    fun upload(path: String, headers: Map<String, String>, readTimeoutMs: Int = READ_MS, held: (Closeable) -> Unit = {}): Upload {
        val (raw, tls) = line(readTimeoutMs, held)
        try {
            val out = java.io.BufferedOutputStream(tls.outputStream, 16 * 1024)
            out.write(Http.streaming("POST", path, host, headers))
            out.flush()
            return Upload(raw, tls, out)
        } catch (e: Exception) {
            raw.close()
            throw e as? IOException ?: IOException(e)
        }
    }

    class Upload internal constructor(private val raw: Socket, private val tls: SSLSocket, private val out: java.io.OutputStream) : Closeable {
        fun write(data: ByteArray) {
            if (data.isEmpty()) return
            out.write(Http.chunk(data))
            out.flush()
        }

        /** The last chunk, then the box's answer, read by the caller and closed with it. */
        fun finish(): Response {
            out.write(Http.LAST)
            out.flush()
            val input = BufferedInputStream(tls.inputStream)
            val (status, heads) = Http.head(input)
            return Response(status, heads, Http.body(input, heads), tls)
        }

        /** Given up: the box sees the body cut short and hears nothing. */
        override fun close() = raw.close()
    }

    private fun context(me: Identity): SSLContext =
        BoxTls.context().apply { init(arrayOf(Phone(me)), arrayOf(OwnerCaTrust(ca)), SecureRandom()) }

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

    companion object {
        const val READ_MS = 15_000
        private const val ALIAS = "phone"
        // The port the WebView asks for; the box listens elsewhere, and [dial] knows where.
        private const val PORT = 443
    }
}
