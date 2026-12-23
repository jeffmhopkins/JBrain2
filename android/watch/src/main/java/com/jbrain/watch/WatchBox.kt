package com.jbrain.watch

import android.content.Context
import android.net.ConnectivityManager
import android.os.Build
import com.jbrain.boxlink.BoxPath
import com.jbrain.boxlink.BoxProver
import com.jbrain.boxlink.DeviceKey
import com.jbrain.boxlink.Enrollment
import com.jbrain.boxlink.HomePath
import com.jbrain.boxlink.OwnerSite
import com.jbrain.boxlink.Tunnel
import java.net.Socket
import java.security.cert.X509Certificate
import javax.net.ssl.SSLSocket

/** The watch's way to the box, built from the phone app's own pieces (android/boxlink): the road
 * [BoxPath] picks, home `:8443` when the box answers on this Wi-Fi and the tunnel otherwise, the
 * post-quantum TLS, the Keystore key and the one owner CA. One for the process. */
class WatchBox private constructor(context: Context) {
    private val app = context.applicationContext
    val pairing = WatchPairing(app)
    val appFiles: java.io.File get() = app.filesDir

    /** The marker the tile and the complication put on their launches ([Launch]). Apart from the
     * pairing's, which a new pairing clears, so a tile already drawn keeps working. */
    val launchToken: String by lazy {
        val prefs = app.getSharedPreferences("launch", Context.MODE_PRIVATE)
        prefs.getString("token", null) ?: Launch.newToken().also { prefs.edit().putString("token", it).commit() }
    }

    val ownerCa: X509Certificate by lazy {
        app.resources.openRawResource(com.jbrain.boxlink.R.raw.owner_ca).use {
            Enrollment.certificate(it.readBytes().decodeToString())
        }
    }

    val net = WatchNet(app.getSystemService(ConnectivityManager::class.java)) { path.reset() }

    private val path: BoxPath by lazy {
        BoxPath(
            home = HomePath(
                name = { pairing.homeHost },
                last = { pairing.lastAddress },
                remember = { pairing.lastAddress = it },
            ),
            away = { tunnel()?.let { it::dial } },
            lan = net::lan,
            proof = BoxProver(ownerCa),
            // Each turn dials anew and so takes the best road then; a turn's line is never cut for a
            // better one mid-answer, which would lose that answer.
            quietMs = TURN_LONGEST_MS,
        )
    }

    private fun tunnel(): Tunnel? {
        val origin = pairing.awayUrl ?: return null
        val cert = pairing.certificate ?: return null
        val key = pairing.keyAlias?.let(DeviceKey::load) ?: return null
        val agent = "Mozilla/5.0 (Linux; Android ${Build.VERSION.RELEASE}; Wear OS) JBrainWatch/${BuildConfig.VERSION_CODE}"
        return Tunnel(origin, Tunnel.Phone(cert.publicKey, key::sign), agent) { host, port ->
            Tunnel.secure(host, port, net.tunnelLan())
        }
    }

    private fun credentials() = pairing.keyAlias?.let(DeviceKey::load)?.let { key ->
        pairing.certificate?.let { key.private to it }
    }

    /** A line to the owner site for one turn: [tls] to talk over, [raw] under it to cut it with (a
     * close that writes nothing, so it may come from any thread), and which road it took. */
    class Line(val tls: SSLSocket, val raw: Socket, val road: Talking.Road)

    fun openLine(timeoutMs: Int): Line {
        var raw: Socket? = null
        val wifi = net.wifiUp
        val tls = OwnerSite({ path.dial().also { raw = it } }, ::credentials, ownerCa).open(timeoutMs)
        val under = raw ?: tls
        return Line(tls, under, Talking.Road.of(path.road(under), wifi))
    }

    /** One plain request to the owner site, such as ending a talk. */
    fun call(method: String, path: String) = OwnerSite({ this.path.dial() }, ::credentials, ownerCa).call(method, path, null)

    fun lookAgain() = path.reset()

    companion object {
        /** Longer than any turn the box follows (its TURN_CAP_S is 90 s), with the speech on top. */
        private const val TURN_LONGEST_MS = 5 * 60_000L

        @Volatile private var one: WatchBox? = null

        fun of(context: Context): WatchBox = one ?: synchronized(this) { one ?: WatchBox(context).also { one = it } }
    }
}
