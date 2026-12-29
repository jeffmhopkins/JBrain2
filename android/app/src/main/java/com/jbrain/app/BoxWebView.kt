package com.jbrain.app

import com.jbrain.app.notify.OnScreen
import com.jbrain.boxlink.DeviceKey
import com.jbrain.boxlink.OWNER_HOST
import com.jbrain.app.assist.AssistQuote
import com.jbrain.app.assist.AssistShot
import android.annotation.SuppressLint
import android.graphics.Bitmap
import android.net.Uri
import android.net.http.SslError
import android.view.View
import android.webkit.ClientCertRequest
import android.webkit.GeolocationPermissions
import android.webkit.HttpAuthHandler
import android.webkit.PermissionRequest
import android.webkit.SslErrorHandler
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.core.net.toUri
import androidx.webkit.ProxyConfig
import androidx.webkit.ServiceWorkerClientCompat
import androidx.webkit.ServiceWorkerControllerCompat
import androidx.webkit.ProxyController
import androidx.webkit.WebViewFeature
import org.json.JSONObject

/** The box's web app in a WebView that can reach the box and nothing else on its behalf: its host
 * goes through [BoxProxy], its certificate must come from the owner CA (res/xml/network_security),
 * and the phone answers with its own. Links elsewhere open in the browser. */
// RequiresFeature: [supported] is asked before one is made.
@SuppressLint("SetJavaScriptEnabled", "RequiresFeature")
class BoxWebView(
    val web: WebView,
    private val app: App,
    private val host: Host,
    /** The power button's sheet, the one page that may read the screenshot. */
    private val assistant: Boolean = false,
) {
    interface Host : PageBridge.Host {
        fun lost()
        fun died()
        fun signedOut()
        fun openOutside(uri: Uri)
        fun pickFiles(params: WebChromeClient.FileChooserParams, done: (Array<Uri>?) -> Unit)
        fun ask(permissions: List<String>, done: (Set<String>) -> Unit)
        fun openAppSettings()
        fun fullscreen(view: View?)

        /** Health Connect's own permission screen for [permissions]; [done] hears what it granted. */
        fun askHealth(permissions: Set<String>, done: (Set<String>) -> Unit) = done(emptySet())

        /** A page of the box's has drawn its first frame. */
        fun drawn(path: String) = Unit
    }

    // The power button's sheet sits over another app's screen, so a chat open there says nothing
    // about the app proper's: only the app's own page names the chat on screen.
    private val bridge = PageBridge(web, host, ::openCreature, ::askToTrack, ::openAddWatch, ::tiles, ::ringTile) {
        if (!assistant) OnScreen.viewing = it
    }

    /** The power button's sheet has no watch to walk, so only the app proper offers it. */
    private val native = if (assistant) null else NativeBridge(web, app, host::askHealth)

    /** GrowBot's creature, which the box page asked to show in its place: the one other origin the
     * page may become, until the box's page is back. It needs the camera and microphone, which a
     * frame here never gets. */
    // Written here, read on the WebView's own thread by shouldInterceptRequest.
    @Volatile private var guest: String? = null
    @Volatile private var returnTo = "$OWNER_ORIGIN/"
    private val checkSession = Runnable {
        if (view().let { isBox(it) && it.path != StartPage.PATH }) web.evaluateJavascript("fetch('$ME').then(() => 0)", null)
    }

    init {
        // Also on the WebView itself: the power button's sheet may host it outside an activity's root.
        Unseen.keep(web)
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            mediaPlaybackRequiresUserGesture = false
            // The app has its own text size (Settings), which the phone's would multiply; the
            // browser leaves that one out too.
            textZoom = 100
            // Tells the page its back key is this app's (frontend/src/useBackGesture.ts), and which
            // version to offer an update to (DevicesSettings.tsx).
            userAgentString = "$userAgentString JBrainOwner/${BuildConfig.VERSION_CODE}"
        }
        web.webViewClient = Client()
        web.webChromeClient = Chrome()
        web.setDownloadListener { url, _, disposition, type, _ ->
            val uri = Uri.parse(url)
            if (isBox(uri) || url.startsWith("blob:$OWNER_ORIGIN/") || uri.scheme == "data") {
                val args = listOf(url, URLUtil.guessFileName(url, disposition, type), type.orEmpty())
                // A name the box sent wins over the one the page gave, as in a browser.
                val unnamed = disposition.isNullOrEmpty()
                web.evaluateJavascript("__jbrainSave(${args.joinToString(transform = JSONObject::quote)}, $unnamed)", null)
            } else {
                host.openOutside(uri)
            }
        }
        bridge.install()
        native?.install()
    }

    /** Signs in and says how it went through [Host.started]. */
    fun start() {
        val config = ProxyConfig.Builder()
            .addProxyRule("${BoxProxy.ADDRESS}:${app.proxy.port}")
            // Reversed: the box's host is the only one that takes the proxy.
            .addBypassRule(OWNER_HOST)
            .setReverseBypassEnabled(true)
            .build()
        // The sheet skips the home-address lookup: it is a round trip (up to 1.5 s) the app's
        // next start makes anyway, between the power button and anything on screen.
        val start = if (assistant) "${StartPage.URL}?${StartPage.QUICK}" else StartPage.URL
        ProxyController.getInstance().setProxyOverride(config, app.mainExecutor) { web.loadUrl(start) }
        // The web app's service worker passes the screenshot's fetch on from its own side, which
        // the page's client never sees.
        if (WebViewFeature.isFeatureSupported(WebViewFeature.SERVICE_WORKER_SHOULD_INTERCEPT_REQUEST)) {
            ServiceWorkerControllerCompat.getInstance().setServiceWorkerClient(object : ServiceWorkerClientCompat() {
                override fun shouldInterceptRequest(request: WebResourceRequest): WebResourceResponse? {
                    if (!NavigationPolicy.sameOrigin(OWNER_ORIGIN, request.url.toString())) return null
                    return when (request.url.path) {
                        AssistShot.PATH -> AssistShot.forWorker()
                        AssistQuote.PATH -> if (AssistShot.sheets > 0) AssistQuote.response() else null
                        AssistShot.SETUP -> if (AssistShot.sheets > 0 && AssistShot.isSetup(request)) AssistShot.setupResponse(app) else null
                        else -> null
                    }
                }
            })
        }
    }

    /** Between asking for the app and its page arriving. The WebView's own URL can't tell: it names
     * the page asked for from the start. */
    private var opening = false

    /** Sends the page already showing to [target]; reloads with it if the page can't be told. */
    fun open(target: String) {
        // Only the box's own page is told: a guest page (a creature) could answer for it.
        if (!isBox(view())) return openApp(target)
        web.evaluateJavascript("window.__jbrainOpen?.(${JSONObject.quote(target)}) ?? null") { result ->
            if (result == "null") openApp(target)
        }
    }

    /** The web app, sent straight on to [target] (a notification's tap) once it is up. */
    fun openApp(target: String? = null) {
        opening = true
        web.loadUrl("$OWNER_ORIGIN/" + (target?.let { "#open=" + Uri.encode(it) } ?: ""))
    }

    /** The power button's sheet ([com.jbrain.app.assist.AssistActivity]) in place of the app.
     * [top] and [bottom] are the status and navigation bars' heights in CSS px: the sheet reaches
     * under both, so the page can't learn them from `env(safe-area-inset-*)`, which the app's own
     * padding zeroes. */
    fun openAssist(top: Int, bottom: Int, corner: Int) {
        opening = true
        web.loadUrl("$OWNER_ORIGIN$ASSIST?top=$top&bottom=$bottom&corner=$corner")
    }

    private fun openCreature(url: String) {
        val origin = NavigationPolicy.creatureOrigin(url) ?: return
        if (!isBox(view())) return
        returnTo = web.url ?: "$OWNER_ORIGIN/"
        guest = origin
        web.loadUrl(url)
    }

    /** Back to the box page that opened the creature. Not by history: the creature's way in is a
     * one-time link, spent by now. */
    private fun leaveCreature() = web.loadUrl(returnTo)

    /** The page let go of its own view when it handed the link over, so only the app can say. */
    private fun creatureFailed() {
        Toast.makeText(web.context, R.string.creature_failed, Toast.LENGTH_LONG).show()
        leaveCreature()
    }

    /** Lets the page close its top layer, if it has one open; [nothing] when there was none. */
    fun back(nothing: () -> Unit = {}) {
        if (isGuest(view())) return leaveCreature()
        web.evaluateJavascript("window.__jbrainBack ? window.__jbrainBack() === true : null") { closed ->
            // Not the app's own page: a file it opened in its place.
            if (closed == "null" && web.canGoBack()) web.goBack()
            else if (closed != "true") nothing()
        }
    }

    private fun view() = Uri.parse(web.url.orEmpty())

    /** Asks the box once whether this page is still signed in; [ME] failing is what tells. */
    private fun checkSoon() {
        web.removeCallbacks(checkSession)
        web.postDelayed(checkSession, CHECK_MS)
    }

    fun close() {
        web.removeCallbacks(checkSession)
        bridge.reset()
        native?.close()
        web.destroy()
    }

    /** Precise or approximate, then leave to keep going with the app closed. Android asks for the
     * second on a page of its own, and only once the first is given. */
    private var sentToSettings = false

    // Device settings → Phones & watch opens it too: some launchers never show the icon's shortcut.
    private fun openAddWatch(update: Boolean) = com.jbrain.app.watch.AddWatchActivity.open(web.context, update)

    private fun askToTrack() {
        val where = listOf(android.Manifest.permission.ACCESS_FINE_LOCATION, android.Manifest.permission.ACCESS_COARSE_LOCATION)
        host.ask(where) { granted ->
            if (granted.isEmpty()) return@ask
            host.ask(listOf(android.Manifest.permission.POST_NOTIFICATIONS)) {
                LocationService.start(app, fromForeground = true)
                val askedAt = android.os.SystemClock.elapsedRealtime()
                host.ask(listOf(android.Manifest.permission.ACCESS_BACKGROUND_LOCATION)) { allowed ->
                    LocationService.start(app, fromForeground = true)
                    // Once refused, Android answers the ask itself without showing a thing, and the
                    // tracker dies with the app; only the app's own settings page can allow it now.
                    val unseen = android.os.SystemClock.elapsedRealtime() - askedAt < SILENT_ASK_MS
                    // Once a run: a recheck from the page mustn't send someone who chose
                    // "only while open" to settings every time.
                    if (allowed.isEmpty() && unseen && !sentToSettings) {
                        sentToSettings = true
                        host.openAppSettings()
                    }
                }
            }
        }
    }

    /** Device settings → Tiles: on asks for Nearby devices if it must, and the tracker then
     * starts the scan and keeps it with the location switch; off stops it. Each answers with
     * what the switch now shows. */
    private fun tiles(ask: PageBridge.Tiles) {
        when (ask) {
            PageBridge.Tiles.STATE -> tellTiles()
            PageBridge.Tiles.OFF -> {
                TileScan.want(app, false)
                // The scan is the system's, so it stops even with no tracker running to do it;
                // telling the tracker would start one that sharing may not want.
                TileScan.stop(app)
                tellTiles()
            }
            PageBridge.Tiles.ON -> {
                TileScan.want(app, true)
                val askedAt = android.os.SystemClock.elapsedRealtime()
                host.ask(listOf(android.Manifest.permission.BLUETOOTH_SCAN)) { granted ->
                    if (granted.isNotEmpty()) LocationService.tilesChanged(app)
                    // Once refused twice, Android answers the ask itself with nothing shown: only
                    // the app's own settings page can allow it then.
                    else if (android.os.SystemClock.elapsedRealtime() - askedAt < SILENT_ASK_MS) host.openAppSettings()
                    tellTiles()
                }
            }
        }
    }

    /** One ring at a time: two links to one Tile would fight over its channel. */
    @Volatile private var ringing = false

    private fun ringTile(id: String) {
        if (ringing) return rang(id, false, "Already ringing a Tile from this phone.")
        val need = listOf(android.Manifest.permission.BLUETOOTH_SCAN, android.Manifest.permission.BLUETOOTH_CONNECT)
        host.ask(need) { granted ->
            if (granted.size < need.size) return@ask rang(id, false, "Allow Nearby devices for JBrain to ring from this phone.")
            if (ringing) return@ask rang(id, false, "Already ringing a Tile from this phone.")
            ringing = true
            Thread {
                val (ok, said) = try {
                    val name = PhoneRing(app, id, app.ownerSite::call) { step -> web.post { tellRing(id, step) } }.ring()
                    true to "${name.ifEmpty { "The Tile" }} is ringing from this phone."
                } catch (e: PhoneRing.RingError) {
                    false to "Couldn't ring it from this phone: ${e.message}."
                } catch (_: Exception) {
                    false to "Couldn't ring it from this phone."
                } finally {
                    ringing = false
                }
                web.post { rang(id, ok, said) }
            }.apply {
                name = "tile-ring"
                isDaemon = true
            }.start()
        }
    }

    private fun tellRing(id: String, step: String) {
        if (!isBox(view())) return
        val o = JSONObject().put("id", id).put("step", step)
        web.evaluateJavascript("window.__jbrainTileRang?.($o)", null)
    }

    private fun rang(id: String, ok: Boolean, message: String) {
        if (!isBox(view())) return
        val o = JSONObject().put("id", id).put("done", true).put("ok", ok).put("message", message)
        web.evaluateJavascript("window.__jbrainTileRang?.($o)", null)
    }

    private fun tellTiles() {
        if (!isBox(view())) return
        web.evaluateJavascript("window.__jbrainTilesState?.(${TileScan.state(app)})", null)
    }

    private fun isBox(uri: Uri) = NavigationPolicy.sameOrigin(OWNER_ORIGIN, uri.toString())

    private fun isGuest(uri: Uri) = guest?.let { NavigationPolicy.sameOrigin(it, uri.toString()) } == true

    private inner class Client : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            // The creature may leave for the box only by the way it came: it must not pick which
            // of the box's pages loads with the app's key and bridge.
            if (isBox(request.url) && request.isForMainFrame && isGuest(view())) {
                leaveCreature()
                return true
            }
            if (isBox(request.url) || isGuest(request.url)) return false
            // A frame may show what the page's own policy lets it; only the page itself is held.
            if (!request.isForMainFrame) return false
            host.openOutside(request.url)
            return true
        }

        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
            // A form's POST gets past shouldOverrideUrlLoading, and would put a stranger's page
            // where the owner expects this app.
            if (!isBox(request.url)) return if (request.isForMainFrame && !isGuest(request.url)) nothing() else null
            // Signing out ends the session without an error, and the page's own sign-in can't
            // work on this site.
            if (request.url.path == "/api/auth/logout") web.post(::checkSoon)
            if (request.url.path == AssistShot.PATH) return if (assistant) AssistShot.response() else AssistShot.missing()
            if (assistant && AssistShot.isSetup(request)) return AssistShot.setupResponse(app)
            if (request.url.path == AssistQuote.PATH) return if (assistant) AssistQuote.response() else null
            if (request.url.path != StartPage.PATH) return null
            return WebResourceResponse(
                "text/html", "utf-8", 200, "OK",
                mapOf("Cache-Control" to "no-store"),
                StartPage.HTML.byteInputStream(),
            )
        }

        private fun nothing() =
            WebResourceResponse("text/plain", "utf-8", 403, "Forbidden", emptyMap(), "".byteInputStream())

        override fun onPageCommitVisible(view: WebView, url: String) {
            val uri = url.toUri()
            if (isBox(uri)) host.drawn(uri.path.orEmpty())
        }

        override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {
            opening = false
            bridge.reset()
            native?.reset()
            // Whatever got past the checks above, a POST's redirect say, ends here.
            val uri = Uri.parse(url)
            if (isBox(uri)) guest = null
            else if (!isGuest(uri) && !url.startsWith("blob:$OWNER_ORIGIN/")) openApp()
        }

        override fun onReceivedClientCertRequest(view: WebView, request: ClientCertRequest) {
            val key = app.pairing.keyAlias?.let(DeviceKey::load)
            val cert = app.pairing.certificate
            if (request.host != OWNER_HOST || key == null || cert == null) return request.cancel()
            request.proceed(key.private, arrayOf(cert))
        }

        override fun onReceivedHttpAuthRequest(view: WebView, handler: HttpAuthHandler, host: String, realm: String) {
            // A 407 names the proxy, never a page's host.
            if (host == BoxProxy.ADDRESS && realm == app.proxy.realm) handler.proceed(app.proxy.user, app.proxy.password)
            else handler.cancel()
        }

        // Whatever is wrong with it, it is not the box: there is no "proceed anyway".
        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            handler.cancel()
            // Canceled, the page is dropped without another word.
            if (opening) host.lost() else if (isGuest(Uri.parse(error.url))) creatureFailed()
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (!request.isForMainFrame) return
            // The creature not opening says nothing about the box: back to the page that asked.
            if (isGuest(request.url)) creatureFailed() else host.lost()
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            val path = request.url.path.orEmpty()
            val refused = isBox(request.url) && response.statusCode in setOf(401, 403)
            if (!refused || view().path == StartPage.PATH) return
            // "Who am I" failing means the session ended or the phone was removed. Any other call
            // may have been refused for a reason of its own, so that only asks.
            if (path == ME) host.signedOut() else if (path.startsWith("/api/")) checkSoon()
        }

        override fun onRenderProcessGone(view: WebView, detail: android.webkit.RenderProcessGoneDetail): Boolean {
            host.died()
            return true
        }
    }

    private inner class Chrome : WebChromeClient() {
        private var leave: CustomViewCallback? = null

        // A video with no frame yet otherwise shows the WebView's gray play button, stretched
        // (the assistant's viewfinder flashed it for a second while the camera started).
        override fun getDefaultVideoPoster(): android.graphics.Bitmap =
            android.graphics.Bitmap.createBitmap(1, 1, android.graphics.Bitmap.Config.ARGB_8888)

        override fun onShowFileChooser(
            view: WebView,
            callback: ValueCallback<Array<Uri>>,
            params: FileChooserParams,
        ): Boolean {
            host.pickFiles(params, callback::onReceiveValue)
            return true
        }

        override fun onPermissionRequest(request: PermissionRequest) {
            val wanted = request.resources.mapNotNull {
                when (it) {
                    PermissionRequest.RESOURCE_AUDIO_CAPTURE -> it to android.Manifest.permission.RECORD_AUDIO
                    PermissionRequest.RESOURCE_VIDEO_CAPTURE -> it to android.Manifest.permission.CAMERA
                    else -> null
                }
            }
            if (!(isBox(request.origin) || isGuest(request.origin)) || wanted.isEmpty()) return request.deny()
            host.ask(wanted.map { it.second }) { granted ->
                val given = wanted.filter { it.second in granted }.map { it.first }
                // All or nothing: a page told yes to both would find one of them silent.
                if (given.size == wanted.size) request.grant(given.toTypedArray()) else request.deny()
            }
        }

        override fun onGeolocationPermissionsShowPrompt(origin: String, callback: GeolocationPermissions.Callback) {
            if (!isBox(Uri.parse(origin))) return callback.invoke(origin, false, false)
            val where = listOf(
                android.Manifest.permission.ACCESS_FINE_LOCATION,
                android.Manifest.permission.ACCESS_COARSE_LOCATION,
            )
            // Approximate is an answer too.
            host.ask(where) { granted -> callback.invoke(origin, granted.isNotEmpty(), false) }
        }

        override fun onShowCustomView(view: View, callback: CustomViewCallback) {
            leave = callback
            host.fullscreen(view)
        }

        override fun onHideCustomView() {
            host.fullscreen(null)
            // The page only learns it has left when it is told.
            leave.also { leave = null }?.onCustomViewHidden()
        }
    }

    fun leaveFullscreen() = (web.webChromeClient as? Chrome)?.onHideCustomView()

    companion object {
        private const val ME = "/api/auth/me"
        /** The web app's own route for the sheet (frontend). */
        const val ASSIST = "/assist"
        private const val CHECK_MS = 1_000L
        // Faster than anyone can read a dialog or a settings page: Android answered by itself.
        private const val SILENT_ASK_MS = 400L

        /** Whether this phone's WebView has what the app can't do without. */
        fun supported() = listOf(
            WebViewFeature.PROXY_OVERRIDE,
            WebViewFeature.PROXY_OVERRIDE_REVERSE_BYPASS,
            WebViewFeature.WEB_MESSAGE_LISTENER,
            WebViewFeature.DOCUMENT_START_SCRIPT,
        ).all(WebViewFeature::isFeatureSupported)
    }
}
