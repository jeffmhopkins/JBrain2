package com.jbrain.app

import com.jbrain.boxlink.Tunnel
import com.jbrain.boxlink.Enrollment
import com.jbrain.boxlink.DeviceKey
import com.jbrain.boxlink.BoxClient
import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Notification
import android.content.ActivityNotFoundException
import android.content.Intent
import android.app.KeyguardManager
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.MediaStore
import android.provider.Settings
import android.view.RoundedCorner
import android.view.View
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebStorage
import android.webkit.WebView
import android.widget.FrameLayout
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts.RequestMultiplePermissions
import androidx.activity.result.contract.ActivityResultContracts.StartActivityForResult
import androidx.camera.view.PreviewView
import androidx.core.content.FileProvider
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.health.connect.client.PermissionController
import androidx.core.view.doOnLayout
import androidx.webkit.WebStorageCompat
import androidx.webkit.WebViewFeature
import java.io.File
import com.jbrain.app.assist.AssistQuote
import com.jbrain.app.assist.AssistSession
import com.jbrain.app.assist.AssistShot
import com.jbrain.app.health.HealthConnectSource
import com.jbrain.app.notify.NotifyService
import com.jbrain.app.notify.Tapped
import kotlin.concurrent.thread

/** The whole app: the camera until this phone is paired, its words until the owner confirms it, and
 * the box's web app from then on. Open for [com.jbrain.app.assist.AssistActivity], the same sign-in
 * and page showing only the assist sheet. */
open class MainActivity : ComponentActivity(), BoxWebView.Host {
    /** The power button's sheet over another app, rather than the app itself. */
    protected open val assistant = false

    private val app get() = application as App
    private val pairing get() = app.pairing
    private val main = Handler(Looper.getMainLooper())
    private lateinit var root: FrameLayout
    private lateinit var screens: Screens
    private lateinit var camera: PreviewView
    private lateinit var scanner: QrScanner
    private val updater by lazy { Updater(this) { toast(R.string.update_failed) } }
    private var box: BoxWebView? = null
    private var fullscreen: View? = null
    private var pairingNow = false
    private var scanning = false
    private var lastSignIn = 0L
    private var asked: (() -> Unit)? = null
    private var needsCamera = false
    private val scanScreen by lazy { screens.scan(camera, R.string.scan_title, R.string.scan_hint) }
    private var picked: ((Array<Uri>?) -> Unit)? = null
    private var capture: Uri? = null
    private var photoFile: File? = null

    // A notification's tap that came before the web app was up to take it.
    private var tapped: String? = null

    private val askPermissions = registerForActivityResult(RequestMultiplePermissions()) {
        asked.also { asked = null }?.invoke()
    }

    private var healthAsked: ((Set<String>) -> Unit)? = null
    private val askHealthLauncher = registerForActivityResult(PermissionController.createRequestPermissionResultContract()) {
        healthAsked.also { healthAsked = null }?.invoke(it)
    }

    private val pickFile = registerForActivityResult(StartActivityForResult()) { result ->
        // Several files come as clip data, which FileChooserParams.parseResult doesn't read.
        val many = result.data?.clipData?.let { clip -> Array(clip.itemCount) { clip.getItemAt(it).uri } }
        val one = result.data?.data?.let { arrayOf(it) }
        // The camera answers with neither: its photo is where it was told to put it.
        val photo = capture?.takeIf { (photoFile?.length() ?: 0) > 0 }?.let { arrayOf(it) }
        picked?.invoke((many ?: one ?: photo).takeIf { result.resultCode == RESULT_OK })
        picked = null
        capture = null
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        root = FrameLayout(this)
        setContentView(root)
        ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or
                    WindowInsetsCompat.Type.ime(),
            )
            // The sheet's scrim reaches up under the status bar, over the app it was opened on, and
            // down under the navigation bar too (the camera's picture would stop short of it): the
            // page keeps its box clear of the bar itself, unless the keyboard already lifts it.
            statusTop = bars.top
            val keyboard = insets.isVisible(WindowInsetsCompat.Type.ime())
            navBottom = if (assistant && !keyboard) bars.bottom else 0
            val bottom = if (assistant && !keyboard) 0 else bars.bottom
            if (fullscreen == null) view.setPadding(bars.left, if (assistant) 0 else bars.top, bars.right, bottom)
            else view.setPadding(0, 0, 0, 0)
            if (assistant) box?.web?.evaluateJavascript(
                "document.documentElement.style.setProperty('--assist-bottom','${css(navBottom)}px')",
                null,
            )
            WindowInsetsCompat.CONSUMED
        }
        if (!assistant) updater.start()
        screens = Screens(this)
        camera = PreviewView(this)
        scanner = QrScanner(this, camera, ::scanned)
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() = back()
        })
        // A tap waiting for the app is the app's, not the sheet's.
        if (!assistant) tapped = Tapped.take()
        shotOf = AssistShot.generation
        opened = SystemClock.elapsedRealtime()
        if (assistant) AssistShot.sheets++
        // Until the page draws the sheet the window is see-through yet takes every touch: a tap
        // then closes it rather than leave the phone looking frozen while the box answers.
        if (assistant) root.setOnClickListener { if (box?.web?.parent !== root) finish() }
        if (assistant && locked()) unlockThen(::open) else open()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (assistant) return
        val target = Tapped.take() ?: return
        val page = box
        if (page != null && page.web.parent === root) page.open(target) else tapped = target
    }

    // Tells this sheet's page a quote came in from its own selection menu (AskText).
    private val quoteNotice: () -> Unit = {
        main.post { box?.web?.evaluateJavascript("window.dispatchEvent(new Event('jbrain-quote'))", null) }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        // Only now may the sheet see the clipboard: what was just copied, offered for one tap.
        if (assistant && hasFocus && AssistQuote.offerCopied(this)) {
            box?.web?.evaluateJavascript("window.dispatchEvent(new Event('jbrain-quote'))", null)
        }
    }

    override fun onResume() {
        super.onResume()
        if (!assistant) updater.shown(true)
        // In the foreground now, the hold may ask Android for the screen under the sheet.
        if (assistant) AssistSession.current?.get()?.askForScreen()
        // Only a sheet in front takes a quote picked in its own selection menu.
        if (assistant) AssistQuote.onPicked = quoteNotice
        // It may have been turned on in the phone's own settings meanwhile.
        if (needsCamera && has(Manifest.permission.CAMERA)) scan()
        // Health Connect's screen answered an activity that is gone: its waiting ask reads the grant.
        if (healthAsked == null) HealthConnectSource.settle()
    }

    override fun onPause() {
        if (!assistant) updater.shown(false)
        super.onPause()
    }

    override fun onStop() {
        super.onStop()
        // Not in onPause: Ask JBrain picked in the sheet's own menu pauses it on the way in.
        if (AssistQuote.onPicked === quoteNotice) AssistQuote.onPicked = null
        // Each hold of the power button starts afresh, on whatever screen is under it then; but not
        // while Android's own unlock, a file picker or a permission question (the camera's, the
        // first time) is over the sheet.
        if (assistant && !unlocking && picked == null && asked == null) finish()
    }

    override fun onDestroy() {
        main.removeCallbacksAndMessages(null)
        scanner.close()
        if (assistant) {
            AssistShot.sheets--
            AssistShot.clear(shotOf)
            // Gone with its sheet, not just hidden: it may be what the owner copied.
            AssistQuote.clear(shotOf)
            stopWatchingScreen()
        } else {
            updater.stop()
        }
        box?.close()
        super.onDestroy()
    }

    private fun open() {
        if (assistant && !(app.webViewReady() && pairing.confirmed && pairing.certificate != null)) return handOff(null)
        when {
            !app.webViewReady() -> show(
                screens.message(R.string.webview_title, R.string.webview_body, Screens.Action(R.string.webview_open) {
                    openOutside(Uri.parse("https://play.google.com/store/apps/details?id=com.google.android.webview"))
                }),
            )
            pairing.certificate == null || pairing.keyAlias?.let(DeviceKey::load) == null -> scan()
            pairing.confirmed -> signIn()
            else -> showWords()
        }
    }

    // --- Pairing ---

    private fun scan(title: Int = R.string.scan_title, body: Int = R.string.scan_hint) {
        val needed = buildList {
            add(Manifest.permission.CAMERA)
            if (Build.VERSION.SDK_INT >= 37) add(Manifest.permission.ACCESS_LOCAL_NETWORK)
        }
        needsCamera = !has(Manifest.permission.CAMERA)
        if (needsCamera) {
            scanning = false
            show(
                screens.message(R.string.camera_title, R.string.camera_body, Screens.Action(R.string.allow) {
                    // Asked and refused for good: only the system's own page can turn it on now.
                    val settled = !shouldShowRequestPermissionRationale(Manifest.permission.CAMERA) && askedCamera
                    askedCamera = true
                    if (settled) appSettings() else ask(needed) { scan(title, body) }
                }),
            )
            return
        }
        scanning = true
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        screens.say(scanScreen, title, body)
        show(scanScreen)
        scanner.start()
    }

    private var askedCamera = false

    /** Called for every frame with a code in it, so anything not worth a word is let pass. */
    internal fun scanned(text: String) {
        if (pairingNow || !scanning) return
        val qr = try {
            Enrollment.read(text, Enrollment.pin(app.ownerCa)) ?: return
        } catch (e: Enrollment.Refused) {
            return refused(e.problem)
        }
        if (text == spent) return
        pairingNow = true
        scan(R.string.scan_title, R.string.scan_busy)
        localNetwork {
            thread(name = "pair") {
                val result = runCatching {
                    val key = DeviceKey.create()
                    val (paired, cert) = BoxClient.pair(BoxClient(), qr, key, Build.MODEL, app.ownerCa)
                    pairing.save(paired, cert, key, java.net.URI(qr.lan).host, qr.away)
                }
                runOnUiThread { if (!isDestroyed) paired(text, result.exceptionOrNull()) }
            }
        }
    }

    /** The end of one try with the code [text]: this phone is enrolled, or [e] says why not. */
    internal fun paired(text: String, e: Throwable?) {
        val problem = e?.let { (it as? Enrollment.Refused)?.problem ?: Enrollment.Problem.FAILED }
        // One that never reached the box can still be used.
        if (problem != Enrollment.Problem.UNREACHABLE) spent = text
        // Until the words are up: the camera still sees the code while the old page is cleared.
        if (problem == null) return clearPage {
            pairingNow = false
            showWords()
        }
        pairingNow = false
        if (problem == Enrollment.Problem.UNREACHABLE && networkRefused()) showNetworkRefused { scan() }
        else refused(problem)
    }

    /** A code already tried: the camera keeps seeing it, and it works once. */
    private var spent: String? = null

    private fun refused(problem: Enrollment.Problem) {
        val (title, body) = when (problem) {
            Enrollment.Problem.NOT_OUR_BOX -> R.string.wrong_title to R.string.wrong_body
            Enrollment.Problem.EXPIRED -> R.string.late_title to R.string.late_body
            Enrollment.Problem.UNREACHABLE -> R.string.unreachable_title to R.string.unreachable_scan
            Enrollment.Problem.FAILED -> R.string.failed_title to R.string.failed_body
        }
        scan(title, body)
        // Long enough to read before the same code is tried again.
        scanning = false
        main.postDelayed({ scanning = !pairingNow && scanScreen.parent === root }, READ_MS)
    }

    private fun showWords() {
        show(screens.words(pairing.words) { startOver() })
        ask(listOf(Manifest.permission.POST_NOTIFICATIONS)) { if (it.isNotEmpty() && !pairing.confirmed) notifyWords() }
        waitForConfirm.run()
    }

    private val waitForConfirm = Runnable { localNetwork { page().start() } }

    private fun askAgainSoon() {
        main.removeCallbacks(waitForConfirm)
        main.postDelayed(waitForConfirm, POLL_MS)
    }

    private fun startOver() {
        main.removeCallbacksAndMessages(null)
        forget()
        scan()
    }

    private fun forget() {
        NotifyService.stop(this)
        app.box.clear()
        pairing.forget()
        clearPage()
        notifications().cancel(WORDS_NOTE)
    }

    /** Nothing of an earlier pairing may be left for the next one to use. */
    @SuppressLint("RequiresFeature")
    private fun clearPage(then: () -> Unit = {}) {
        box?.web?.clearCache(true)
        closePage()
        File(cacheDir, CAPTURES).deleteRecursively()
        WebView.clearClientCertPreferences(null)
        CookieManager.getInstance().removeAllCookies(null)
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.DELETE_BROWSING_DATA)) {
            WebStorage.getInstance().deleteAllData()
            return then()
        }
        // This one takes the web app's service worker and its caches too.
        WebStorageCompat.deleteBrowsingData(WebStorage.getInstance(), mainExecutor) { if (!isDestroyed) then() }
    }

    private fun notifyWords() {
        notifications().createNotificationChannel(
            NotificationChannel(CHANNEL, getString(R.string.channel_pairing), NotificationManager.IMPORTANCE_LOW),
        )
        val back = Intent(this, MainActivity::class.java)
        val text = pairing.words.joinToString(" · ")
        notifications().notify(
            WORDS_NOTE,
            Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(getString(R.string.words_title))
                .setContentText(text)
                .setStyle(Notification.BigTextStyle().bigText(text))
                .setContentIntent(PendingIntent.getActivity(this, 0, back, PendingIntent.FLAG_IMMUTABLE))
                .setOngoing(true)
                .build(),
        )
    }

    // --- The box's web app ---

    private fun signIn() {
        main.removeCallbacks(signInAgain)
        lastSignIn = SystemClock.elapsedRealtime()
        // The sheet stays see-through until the page draws it.
        if (!assistant) show(screens.message(R.string.opening_title, R.string.opening_body))
        localNetwork { page().start() }
    }

    private fun page(): BoxWebView = box ?: BoxWebView(WebView(this), app, this, assistant).also {
        if (assistant) it.web.setBackgroundColor(Color.TRANSPARENT)
        box = it
    }

    // The sheet's touch guard calls performClick itself; lint can't see that through the lambda.
    @SuppressLint("ClickableViewAccessibility")
    override fun started(answer: StartPage.Answer, homeAddress: String?, awayUrl: String?) {
        if (homeAddress != null && homeAddress != pairing.homeAddress) {
            pairing.homeAddress = homeAddress
            // The page would otherwise stay on the connection that asked, which may be over IPv6.
            app.path.reset()
            app.proxy.hangUp()
        }
        if (awayUrl != null) pairing.awayUrl = awayUrl
        when (answer) {
            StartPage.Answer.IN -> if (assistant) {
                Trail.of(this).note("assist.in", "ms" to SystemClock.elapsedRealtime() - opened)
                val page = page()
                // Laid out but unseen until /assist commits ([drawn]): nothing of the start page it
                // still holds belongs on screen. Clear rather than INVISIBLE, so the touch guard
                // below still catches a tap meanwhile.
                page.web.alpha = 0f
                // Until /assist draws, the see-through page would take every touch with nothing
                // to show for it: a tap then closes the sheet, as the window's own tap does.
                page.web.setOnTouchListener { view, e ->
                    if (sheetDrawn) return@setOnTouchListener false
                    if (e.actionMasked == android.view.MotionEvent.ACTION_UP) {
                        view.performClick()
                        finish()
                    }
                    true
                }
                // Nothing drawn until the screen under the sheet is taken, or it would be in it.
                AssistShot.afterShot(main, SHOT_WAIT_MS) {
                    if (box !== page || isFinishing) return@afterShot
                    show(page.web)
                    page.web.doOnLayout { if (box === page) page.openAssist(css(statusTop), css(navBottom), css(screenCorner())) }
                }
            } else {
                pairing.confirmed = true
                notifications().cancel(WORDS_NOTE)
                // Notifications first: two system prompts at once and one is lost.
                ask(listOf(Manifest.permission.POST_NOTIFICATIONS)) { Tapped.signedIn(this) }
                val page = page()
                show(page.web)
                // Not before it has a size: the app would measure itself against a window of none.
                page.web.doOnLayout {
                    if (box === page) {
                        page.openApp(tapped)
                        tapped = null
                    }
                }
            }
            // The app itself says what is wrong, and does something about it.
            StartPage.Answer.WAITING, StartPage.Answer.REMOVED -> if (assistant) handOff(null) else waitingOrRemoved(answer)
            StartPage.Answer.LOST -> lost()
        }
    }

    private fun waitingOrRemoved(answer: StartPage.Answer) {
        when (answer) {
            StartPage.Answer.WAITING -> {
                pairing.confirmed = false
                NotifyService.stop(this)
                // The box lets no phone in that waited longer than this.
                if (pairing.waitedTooLong()) {
                    forget()
                    scan(R.string.late_title, R.string.late_confirm)
                } else {
                    askAgainSoon()
                }
            }
            else -> {
                forget()
                scan(R.string.removed_title, R.string.removed_body)
            }
        }
    }

    override fun lost() {
        if (assistant) {
            toast(R.string.assist_lost)
            return finish()
        }
        // While the words are up they matter more, and the box is asked again on its own.
        if (!pairing.confirmed) {
            askAgainSoon()
            return
        }
        // With no tunnel, whatever answers there is taken for the box, and it may be another machine's
        // by now, which would keep the box's other addresses untried.
        if (pairing.awayUrl == null) pairing.homeAddress = null
        closePage()
        // Nothing may take the screen away while an address is being typed on it.
        main.removeCallbacks(signInAgain)
        val away = pairing.awayUrl
        val blocked = networkRefused()
        val body = when {
            blocked -> R.string.lost_network
            away == null -> R.string.lost_home
            app.path.refused -> R.string.lost_refused
            else -> R.string.lost_body
        }
        val fix = if (blocked) Screens.Action(R.string.settings, quiet = true) { appSettings() }
        else Screens.Action(R.string.wifi, quiet = true) { startActivity(Intent(Settings.ACTION_WIFI_SETTINGS)) }
        val known = away?.removePrefix("https://").orEmpty()
        show(screens.address(R.string.unreachable_title, body, known, R.string.connect, ::goAway, fix))
    }

    /** Tries the public address the owner typed; left empty, it is one more try at home. */
    internal fun goAway(text: String) {
        if (text.isNotBlank()) {
            pairing.awayUrl = Tunnel.typed(text) ?: return toast(R.string.address_wrong)
            app.path.reset()
        }
        signIn()
    }

    private fun networkRefused() = Build.VERSION.SDK_INT >= 37 && !has(Manifest.permission.ACCESS_LOCAL_NETWORK)

    private fun showNetworkRefused(retry: () -> Unit) = show(
        screens.message(
            R.string.network_title,
            R.string.network_body,
            Screens.Action(R.string.settings) { appSettings() },
            Screens.Action(R.string.retry, quiet = true, run = retry),
        ),
    )

    /** Android took the page's process back; the WebView can't be used again. */
    override fun died() {
        closePage()
        if (pairing.confirmed) signedOut() else askAgainSoon()
    }

    /** Drops the WebView but not what it stored. */
    private fun closePage() {
        if (fullscreen != null) fullscreen(null)
        box?.let {
            root.removeView(it.web)
            it.close()
        }
        box = null
    }

    override fun signedOut() {
        // Not in a loop: a box that signs in and then refuses is not helped by asking faster.
        val wait = lastSignIn + SIGN_IN_AGAIN_MS - SystemClock.elapsedRealtime()
        main.removeCallbacks(signInAgain)
        if (wait <= 0) return signIn()
        if (assistant) return handOff(null)
        show(screens.message(R.string.opening_title, R.string.opening_body))
        main.postDelayed(signInAgain, wait)
    }

    private val signInAgain = Runnable { signIn() }

    /** Closes what is open and nothing more: with nothing left it does nothing, and the app is
     * left by Home or the app switcher. */
    private fun back() {
        val page = box
        if (fullscreen != null) page?.leaveFullscreen()
        else if (page != null && page.web.parent === root) page.back { if (assistant) finish() }
        else if (assistant) finish()
    }

    // --- The assist sheet ---

    private var unlocking = false
    private var sheetDrawn = false
    // Apart from [sheetDrawn], which the page's own word can set first: `assist.drawn` is kept for
    // comparison with `assist.shown`.
    private var drawnNoted = false
    private var statusTop = 0
    private var navBottom = 0

    private fun css(px: Int) = (px / resources.displayMetrics.density).toInt()

    // The screen's own corner, so the edge glow follows its curve (owner, 2026-12-26: "make sure
    // the glow follows the rounded corners"). Asked of the phone, not looked up: no maker
    // publishes it, and it differs by model.
    private fun screenCorner(): Int {
        val insets = window.decorView.rootWindowInsets ?: return 0
        return listOf(RoundedCorner.POSITION_TOP_LEFT, RoundedCorner.POSITION_BOTTOM_LEFT)
            .maxOf { insets.getRoundedCorner(it)?.radius ?: 0 }
    }

    override fun drawn(path: String) {
        if (path != BoxWebView.ASSIST) return
        // Every draw, not just the first: a sign-in again (the session lapsed, or the renderer
        // died) clears the page once more.
        box?.web?.alpha = 1f
        sheetDrawn = true
        if (drawnNoted) return
        drawnNoted = true
        // From the window opening to the sheet's page on screen (owner, 2026-12-26: "almost two
        // seconds"), beside `assist.in` for how much of it the sign-in took.
        Trail.of(this).note("assist.drawn", "ms" to SystemClock.elapsedRealtime() - opened)
    }

    // When this window was created, for the sheet's timing notes.
    private var opened = 0L
    private var shotOf = 0L

    // The screen going off during Android's unlock may never call back, which would leave the
    // sheet allowed over the lock screen.
    private var screenOff: android.content.BroadcastReceiver? = null

    private fun stopWatchingScreen() {
        screenOff?.let(::unregisterReceiver)
        screenOff = null
    }

    private fun locked() = getSystemService(KeyguardManager::class.java).isKeyguardLocked

    /** The sheet never shows the box over the lock screen: Android's own unlock comes first, and
     * giving up on it closes the sheet. Shown over the lock screen only for as long as that asks. */
    private fun unlockThen(then: () -> Unit) {
        unlocking = true
        setShowWhenLocked(true)
        screenOff = object : android.content.BroadcastReceiver() {
            override fun onReceive(context: android.content.Context, intent: Intent) = finish()
        }.also { registerReceiver(it, android.content.IntentFilter(Intent.ACTION_SCREEN_OFF), RECEIVER_NOT_EXPORTED) }
        getSystemService(KeyguardManager::class.java).requestDismissKeyguard(
            this,
            object : KeyguardManager.KeyguardDismissCallback() {
                override fun onDismissSucceeded() {
                    unlocking = false
                    stopWatchingScreen()
                    setShowWhenLocked(false)
                    if (!isFinishing) then()
                }

                override fun onDismissCancelled() = finish()
                override fun onDismissError() = finish()
            },
        )
    }

    /** The app proper, on [target] if given, in place of the sheet. */
    private fun handOff(target: String?) {
        Tapped.hold(target)
        startActivity(
            Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
        )
        finish()
    }

    override fun assistOpen(target: String) {
        if (assistant) handOff(target)
    }

    override fun assistClose() {
        if (assistant) finish()
    }

    // Beside `assist.drawn`: since the page paints nothing until the sheet shows, which picture
    // or wait let it is what says where an opening's time went (owner, 2026-12-26).
    override fun assistShown(mount: Long, shot: Long, shown: Long, by: String) {
        if (!assistant) return
        // The page's own word that the sheet is up came ~450 ms before [drawn] on build 338
        // (`assist.shown` ~240 ms, `assist.drawn` ~700 ms after the window opened), and the page
        // stayed clear all that while: the opening the owner felt was slower. The page says so a
        // frame after the sheet first draws, and the start page before it paints nothing.
        box?.web?.alpha = 1f
        sheetDrawn = true
        Trail.of(this).note(
            "assist.shown",
            "ms" to SystemClock.elapsedRealtime() - opened,
            "mount" to mount,
            "shot" to shot,
            "page" to shown,
            "by" to by,
        )
    }

    override fun keyboard() {
        if (!assistant) startActivity(Intent(this, com.jbrain.app.dictate.KeyboardActivity::class.java))
    }

    override fun dictateGate(gate: com.jbrain.app.dictate.Ear.Gate) {
        com.jbrain.app.dictate.GateSetting.save(this, gate)
    }

    override fun assistSettings() {
        if (!assistant) return
        val tries = listOf(Settings.ACTION_VOICE_INPUT_SETTINGS, Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS)
        for (action in tries) {
            try {
                startActivity(Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                return finish()
            } catch (_: ActivityNotFoundException) {
                // The next one, then nothing: the sheet's own words still say where it is.
            }
        }
    }

    override fun openOutside(uri: Uri) {
        if (uri.scheme !in setOf("https", "http", "mailto", "tel", "geo", "sms")) return
        try {
            startActivity(Intent(Intent.ACTION_VIEW, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (_: ActivityNotFoundException) {
            // Nothing on this phone opens it; staying put is the answer.
        }
    }

    override fun share(title: String?, text: String) {
        val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text)
        try {
            startActivity(Intent.createChooser(send, title))
        } catch (_: RuntimeException) {
            // More text than Android passes between apps; the page is told so before it gets here.
        }
    }

    override fun save(name: String, type: String, keep: Keep, size: Long): PageBridge.Saver = when {
        keep != Keep.DOWNLOADS -> Pictures.open(this, name, type, keep)
        Updater.isApp(name, type) -> {
            // The page says so too, but the file is seconds coming before the installer shows.
            toast(R.string.updating)
            handedOn(updater.open(), DownloadNote(this, name, size))
        }
        else -> {
            // Its notification may be off, and a big file is minutes coming: say at once it started.
            if (size == 0L || size >= Downloads.SLOW_BYTES) {
                Toast.makeText(this, getString(R.string.downloading, Downloads.safeName(name)), Toast.LENGTH_SHORT).show()
            }
            Downloads(this).open(name, type, size)
        }
    }

    /** The app's own update shows how far it has got, then gives way to Android's installer. */
    private fun handedOn(saver: PageBridge.Saver, note: DownloadNote) = object : PageBridge.Saver {
        override fun write(chunk: ByteArray) {
            saver.write(chunk)
            note.add(chunk.size)
        }

        override fun finish() {
            try {
                saver.finish()
            } catch (e: Exception) {
                note.failed()
                throw e
            }
            note.cancel()
        }

        override fun abandon() {
            saver.abandon()
            note.failed()
        }
    }

    override fun saved(ok: Boolean, name: String, keep: Keep) {
        when {
            // Android's installer, clipboard and share sheet speak for themselves.
            ok && (keep != Keep.DOWNLOADS || name == "jbrain.apk") -> return
            ok -> toast(R.string.saved)
            keep == Keep.CLIPBOARD -> toast(R.string.picture_copy_failed)
            keep == Keep.SHARE -> toast(R.string.picture_share_failed)
            else -> toast(R.string.save_failed)
        }
    }

    override fun pictureMenu(url: String, done: (Keep) -> Unit) = Pictures.menu(this, done)

    private fun toast(text: Int) = Toast.makeText(this, text, Toast.LENGTH_SHORT).show()

    override fun pickFiles(params: WebChromeClient.FileChooserParams, done: (Array<Uri>?) -> Unit) {
        picked?.invoke(null)
        picked = done
        if (!PhotoPick.takes(params.acceptTypes)) return choose(params, take = null)
        // Pairing's scan is the only other ask, and an "Only this time" answer there is long gone by
        // now; after two refusals Android answers at once, so a no doesn't cost a dialog each time.
        ask(listOf(Manifest.permission.CAMERA)) { held ->
            if (picked !== done) return@ask
            choose(params, take = if (Manifest.permission.CAMERA in held) takePhoto() else null)
        }
    }

    private fun choose(params: WebChromeClient.FileChooserParams, take: Intent?) {
        val choose = params.createIntent().apply {
            if (params.mode == WebChromeClient.FileChooserParams.MODE_OPEN_MULTIPLE) {
                putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
            }
        }
        val intent = when {
            take == null -> choose
            params.isCaptureEnabled -> take
            else -> Intent.createChooser(choose, params.title).putExtra(Intent.EXTRA_INITIAL_INTENTS, arrayOf(take))
        }
        try {
            pickFile.launch(intent)
        } catch (_: ActivityNotFoundException) {
            picked.also { picked = null }?.invoke(null)
        }
    }

    private fun takePhoto(): Intent {
        val folder = File(cacheDir, CAPTURES).apply { mkdirs() }
        // The last upload is done with its photo by the time another is taken.
        folder.listFiles()?.filter { it.lastModified() < System.currentTimeMillis() - DAY_MS }?.forEach(File::delete)
        val file = File.createTempFile("photo", ".jpg", folder)
        val uri = FileProvider.getUriForFile(this, "$packageName.files", file)
        photoFile = file
        capture = uri
        return Intent(MediaStore.ACTION_IMAGE_CAPTURE).putExtra(MediaStore.EXTRA_OUTPUT, uri)
            .addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
    }

    override fun fullscreen(view: View?) {
        fullscreen?.let(root::removeView)
        fullscreen = view
        val bars = WindowCompat.getInsetsController(window, root)
        if (view != null) {
            root.addView(view)
            bars.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            bars.hide(WindowInsetsCompat.Type.systemBars())
        } else {
            bars.show(WindowInsetsCompat.Type.systemBars())
        }
        ViewCompat.requestApplyInsets(root)
    }

    // --- Shared ---

    private fun has(permission: String) = checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED

    override fun askHealth(permissions: Set<String>, done: (Set<String>) -> Unit) {
        // One screen at a time: a second ask while the first is up hears nothing granted.
        if (healthAsked != null) return done(emptySet())
        healthAsked = done
        runCatching { askHealthLauncher.launch(permissions) }.onFailure {
            healthAsked = null
            done(emptySet())
        }
    }

    /** Asks for what is missing, then says which of [permissions] the app holds. Android shows one
     * such question at a time, so one asked meanwhile is answered with how things stand. */
    override fun ask(permissions: List<String>, done: (Set<String>) -> Unit) {
        val missing = permissions.filterNot(::has)
        if (missing.isEmpty() || asked != null) return done(permissions.filter(::has).toSet())
        asked = { done(permissions.filter(::has).toSet()) }
        askPermissions.launch(missing.toTypedArray())
    }

    /** Runs [then] once Android has been asked to let the app talk to the home network. Refused, it
     * runs all the same: the box then fails to answer, and that screen says what to do. */
    private fun localNetwork(then: () -> Unit) {
        if (Build.VERSION.SDK_INT < 37) return then()
        ask(listOf(Manifest.permission.ACCESS_LOCAL_NETWORK)) { then() }
    }

    private fun show(view: View) {
        if (view.parent === root && root.childCount == 1) return
        root.removeAllViews()
        root.addView(view)
        if (view !== scanScreen) {
            scanner.stop()
            scanning = false
            window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        }
    }

    override fun openAppSettings() = appSettings()

    private fun appSettings() =
        startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)))

    private fun notifications() = getSystemService(NotificationManager::class.java)

    private companion object {
        const val CAPTURES = "captures"
        const val CHANNEL = "pairing"
        const val WORDS_NOTE = 1
        const val POLL_MS = 2_500L
        // Past the hold's own wait for the screen (AssistSession), so its answer always comes first.
        const val SHOT_WAIT_MS = 5_000L
        const val READ_MS = 4_000L
        const val SIGN_IN_AGAIN_MS = 30_000L
        const val DAY_MS = 86_400_000L
    }
}
