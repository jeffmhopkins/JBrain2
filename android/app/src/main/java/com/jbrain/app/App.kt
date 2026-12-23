package com.jbrain.app

import android.app.Application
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

    /** Process-wide, as the WebView's proxy setting is. */
    val proxy: BoxProxy by lazy {
        val home = HomePath(
            name = { pairing.homeHost },
            address = { pairing.homeAddress },
            last = { pairing.lastAddress },
            remember = { pairing.lastAddress = it },
        )
        BoxProxy(OWNER_HOST, home::dial).apply { start() }
    }
}
