package com.jbrain.app

import android.app.Activity
import android.app.Application
import android.net.ConnectivityManager
import android.os.Build
import android.os.Bundle
import android.os.UserManager
import com.jbrain.app.notify.BoxLink
import com.jbrain.app.alarms.Alarms
import com.jbrain.app.notify.BoxSession
import com.jbrain.app.notify.NotifyService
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

    /** The road to the box, for the WebView's proxy, the notification stream and the location tracker
     * alike: straight there at home, through the tunnel from anywhere else. */
    val path: BoxPath by lazy {
        BoxPath(
            home = HomePath(
                name = { pairing.homeHost },
                address = { pairing.homeAddress },
                last = { pairing.lastAddress },
                remember = { pairing.lastAddress = it },
            ),
            away = { tunnel()?.let { it::dial } },
            lan = networks::lan,
            proof = BoxLink.Prover(ownerCa),
        )
    }

    private val networks: Networks by lazy {
        Networks(getSystemService(ConnectivityManager::class.java)) { path.reset() }
    }

    private fun tunnel(): Tunnel? {
        val origin = pairing.awayUrl ?: return null
        val cert = pairing.certificate.takeIf { pairing.confirmed } ?: return null
        val key = pairing.keyAlias?.let(DeviceKey::load) ?: return null
        val agent = "Mozilla/5.0 (Linux; Android ${Build.VERSION.RELEASE}) JBrainOwner/${BuildConfig.VERSION_CODE}"
        return Tunnel(origin, Tunnel.Phone(cert.publicKey, key::sign), agent)
    }

    /** Process-wide, as the WebView's proxy setting is. */
    val proxy: BoxProxy by lazy { BoxProxy(OWNER_HOST, { path.hungUp(it) }) { path.dial(page = true) }.apply { start() } }

    /** The location tracker's own way to the box, with the same key and the same one CA. */
    val ownerSite: OwnerSite by lazy {
        OwnerSite(
            dial = { path.dial() },
            credentials = {
                val key = pairing.keyAlias?.let(DeviceKey::load)
                val cert = pairing.certificate
                if (key != null && cert != null) key.private to cert else null
            },
            ownerCa = ownerCa,
        )
    }

    override fun onCreate() {
        super.onCreate()
        // A new process: a gap before this line is the system having ended the app.
        runCatching {
            Trail.of(this).note(
                "app.start",
                "version" to BuildConfig.VERSION_CODE,
                "android" to Build.VERSION.SDK_INT,
                "unlocked" to getSystemService(UserManager::class.java).isUserUnlocked,
            )
        }
        // Opening the app starts tracking, or picks it up after the owner turned it back on: a
        // foreground service may start while an activity is showing, and not from the background.
        registerActivityLifecycleCallbacks(object : ActivityLifecycleCallbacks {
            override fun onActivityResumed(activity: Activity) {
                LocationService.start(this@App, fromForeground = true)
                // Listening too, if it stopped while the app stayed open (the box refused it, or
                // the system ended it): opening the app is the one moment it may surely start.
                // Not before the first unlock, when the pairing can't be read (the ring screen).
                // And catch the alarms up: a timer set while the line was down reaches the phone now.
                if (getSystemService(UserManager::class.java).isUserUnlocked) {
                    runCatching { NotifyService.start(this@App, "opened") }
                    if (pairing.confirmed) runCatching { Alarms.of(this@App).syncSoon() }
                    Trail.of(this@App).shipSoon()
                }
            }
            override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) = Unit
            override fun onActivityStarted(activity: Activity) = Unit
            override fun onActivityPaused(activity: Activity) = Unit
            override fun onActivityStopped(activity: Activity) = Unit
            override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) = Unit
            override fun onActivityDestroyed(activity: Activity) = Unit
        })
    }

    /** The app's own signed-in line to the box, for its notifications and alarms. */
    val box: BoxSession by lazy {
        val trail = Trail.of(this)
        BoxSession(BoxLink({ path.dial() }, ::identity, ownerCa)) { event, fields ->
            trail.note(event, *fields.toList().toTypedArray())
        }
    }

    /** This phone's key and certificate, once the box has let it in. */
    fun identity(): BoxLink.Identity? {
        if (!pairing.confirmed) return null
        val key = pairing.keyAlias?.let(DeviceKey::load) ?: return null
        val cert = pairing.certificate ?: return null
        return BoxLink.Identity(key.private, arrayOf(cert))
    }
}
