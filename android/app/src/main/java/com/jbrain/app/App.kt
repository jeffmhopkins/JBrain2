package com.jbrain.app

import android.app.Application
import com.jbrain.app.notify.BoxLink
import com.jbrain.app.notify.BoxSession
import java.security.cert.X509Certificate

/** The box's private name. It resolves nowhere; only this app's own proxy knows the way. */
const val OWNER_HOST = "owner.jbrain.home.arpa"
const val OWNER_ORIGIN = "https://$OWNER_HOST"

class App : Application() {
    val pairing by lazy { Pairing(this) }

    /** A var because no JVM test has a real WebView to ask. */
    internal var webViewReady: () -> Boolean = BoxWebView::supported

    /** The one certificate this build trusts, both here and for the WebView. */
    val ownerCa: X509Certificate by lazy {
        resources.openRawResource(R.raw.owner_ca).use { Enrollment.certificate(it.readBytes().decodeToString()) }
    }

    /** The road to the box, for the WebView's proxy and the notification stream alike. */
    val home: HomePath by lazy {
        HomePath(
            name = { pairing.homeHost },
            address = { pairing.homeAddress },
            last = { pairing.lastAddress },
            remember = { pairing.lastAddress = it },
        )
    }

    /** The app's own signed-in line to the box, for its notifications and alarms. */
    val box: BoxSession by lazy { BoxSession(BoxLink(home::dial, ::identity, ownerCa)) }

    /** This phone's key and certificate, once the box has let it in. */
    fun identity(): BoxLink.Identity? {
        if (!pairing.confirmed) return null
        val key = pairing.keyAlias?.let(DeviceKey::load) ?: return null
        val cert = pairing.certificate ?: return null
        return BoxLink.Identity(key.private, arrayOf(cert))
    }

    /** Process-wide, as the WebView's proxy setting is. */
    val proxy: BoxProxy by lazy { BoxProxy(OWNER_HOST, home::dial).apply { start() } }
}
