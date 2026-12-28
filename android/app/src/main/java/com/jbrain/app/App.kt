package com.jbrain.app

import com.jbrain.boxlink.BoxPath
import com.jbrain.boxlink.BoxProver
import com.jbrain.boxlink.HomePath
import com.jbrain.boxlink.Tunnel
import com.jbrain.boxlink.TuningStore
import com.jbrain.boxlink.Enrollment
import com.jbrain.boxlink.DeviceKey
import com.jbrain.boxlink.OwnerSite
import com.jbrain.boxlink.OWNER_HOST
import android.app.Activity
import android.app.Application
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import androidx.core.content.ContextCompat
import android.net.ConnectivityManager
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.os.UserManager
import com.jbrain.app.notify.BoxLink
import com.jbrain.app.notify.BoxSession
import com.jbrain.app.notify.NotifyService
import com.jbrain.app.assist.AssistActivity
import com.jbrain.app.notify.OnScreen
import java.security.cert.X509Certificate

const val OWNER_ORIGIN = "https://$OWNER_HOST"

class App : Application() {
    val pairing by lazy { Pairing(this) }

    /** A var because no JVM test has a real WebView to ask. */
    internal var webViewReady: () -> Boolean = BoxWebView::supported

    /** The one certificate this build trusts, both here and for the WebView. */
    val ownerCa: X509Certificate by lazy {
        resources.openRawResource(com.jbrain.boxlink.R.raw.owner_ca).use { Enrollment.certificate(it.readBytes().decodeToString()) }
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
            proof = BoxProver(ownerCa),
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
        registerActivityLifecycleCallbacks(Unseen)
        runCatching { OldAlarms.clear(this) }
        runCatching { com.jbrain.app.watch.WatchNudge.onStart(this) }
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
        // Unlocking resumes the app if it was on top, which then holds the update off itself.
        ContextCompat.registerReceiver(
            this,
            object : BroadcastReceiver() {
                override fun onReceive(context: Context, intent: Intent) = AutoUpdate.unlocked(this@App)
            },
            IntentFilter(Intent.ACTION_USER_PRESENT),
            ContextCompat.RECEIVER_NOT_EXPORTED,
        )
        registerActivityLifecycleCallbacks(object : ActivityLifecycleCallbacks {
            override fun onActivityResumed(activity: Activity) {
                OnScreen.resumed(sheet = activity is AssistActivity)
                AutoUpdate.stay()
                LocationService.start(this@App, fromForeground = true)
                // Listening too, if it stopped while the app stayed open (the box refused it, or
                // the system ended it): opening the app is the one moment it may surely start.
                // Not before the first unlock, when the pairing can't be read.
                if (getSystemService(UserManager::class.java).isUserUnlocked) {
                    runCatching { NotifyService.start(this@App, "opened") }
                    Trail.of(this@App).shipSoon()
                }
            }
            override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) = Unit
            override fun onActivityStarted(activity: Activity) = Unit
            override fun onActivityPaused(activity: Activity) = OnScreen.paused(sheet = activity is AssistActivity)
            // Gone from the screen, not just behind another of its own: the moment an update may land.
            override fun onActivityStopped(activity: Activity) {
                if (OnScreen.showing) return
                AutoUpdate.lockedOver = !getSystemService(PowerManager::class.java).isInteractive
                if (!AutoUpdate.lockedOver) AutoUpdate.soon(this@App)
            }
            override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) = Unit
            override fun onActivityDestroyed(activity: Activity) = Unit
        })
    }

    /** The numbers the box tunes this app by (LocationTuning), asked on [box]. */
    val tuning by lazy { TuningStore(this, "/api/owner-devices/tuning/phone") }

    /** The app's own signed-in line to the box, for its notifications. */
    /** The line [box] sends on, and that a phrase streamed while it is said takes as it is. */
    val link: BoxLink by lazy { BoxLink({ path.dial() }, ::identity, ownerCa) }

    val box: BoxSession by lazy {
        val trail = Trail.of(this)
        BoxSession(link) { event, fields ->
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
