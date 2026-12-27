package com.jbrain.app

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.webkit.WebView
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.WebViewCompat
import com.jbrain.app.health.HealthBridge
import com.jbrain.app.health.HealthConnectSource
import com.jbrain.app.watch.WatchBridge
import com.jbrain.app.watch.WatchWork
import com.jbrain.boxlink.OWNER_HOST
import java.util.concurrent.Executors
import org.json.JSONException
import org.json.JSONObject

/** The app's versioned bridge (docs/plans/ANDROID_APP_PLAN.md design change 11): a fixed set of
 * phone abilities that the box's pages drive, so what a walkthrough says and in what order it goes
 * changes with an Ops → Update, not a new app build. The page sees `window.__jbrainNative`, with its
 * [VERSION], `capabilities()` and `call(name, args, onProgress)`, which resolves with `{ok, …}`.
 * Only the box's own origin and main frame are heard. [PageBridge]'s older one-way hooks stay as they
 * are beside it. */
class NativeBridge(
    private val web: WebView,
    context: Context,
    /** Health Connect's permission screen, which only the activity can show. */
    askHealth: (Set<String>, (Set<String>) -> Unit) -> Unit,
) {
    private val context = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val work = Executors.newSingleThreadExecutor { Thread(it, "native-bridge").apply { isDaemon = true } }
    // Health Connect's permission screen can hold a call for minutes; the watch's walk never waits on it.
    private val healthWork = Executors.newSingleThreadExecutor { Thread(it, "native-health").apply { isDaemon = true } }
    private val made = lazy { WatchWork(this.context) }
    private val steps by made
    private val watch by lazy { WatchBridge(steps, Pins(this.context)) }
    private val health by lazy { HealthBridge(HealthConnectSource(this.context, askHealth)) }

    /** Bumped when the page goes, so an answer for the old one is never posted to the new. */
    @Volatile private var page = 0

    fun install() {
        val origins = setOf(OWNER_ORIGIN)
        WebViewCompat.addWebMessageListener(web, NAME, origins) { _, message, origin, mainFrame, reply ->
            val data = message.data ?: return@addWebMessageListener
            if (mainFrame && isBox(origin) && data.length <= MAX_MESSAGE) receive(data, reply)
        }
        WebViewCompat.addDocumentStartJavaScript(web, SCRIPT, origins)
    }

    /** The page is gone: its calls' answers go nowhere, and the watch is no longer looked for. */
    fun reset() {
        page++
        if (made.isInitialized()) work.execute { steps.stop() }
    }

    fun close() {
        reset()
        work.shutdown()
        healthWork.shutdown()
    }

    private fun isBox(origin: Uri) = origin.scheme == "https" && origin.host == OWNER_HOST && origin.port in setOf(-1, 443)

    private fun receive(data: String, reply: JavaScriptReplyProxy) {
        val o = try {
            JSONObject(data)
        } catch (_: JSONException) {
            return
        }
        val id = o.optInt("id", -1).takeIf { it >= 0 } ?: return
        val call = o.optString("call").takeIf { it in WatchBridge.CALLS || it in HealthBridge.CALLS }
        val args = o.optJSONObject("args") ?: JSONObject()
        val asOf = page
        // Only the watch's walk looks for anything on the Wi-Fi.
        if (call != null && call in WatchBridge.CALLS) askForNearby(asOf)
        val on = if (call != null && call in HealthBridge.CALLS) healthWork else work
        on.execute {
            // A page that has gone has its waiting calls dropped, not only their answers.
            if (asOf != page) return@execute
            val answer = runCatching {
                if (call == null) JSONObject().put("ok", false).put("fix", WatchBridge.UNKNOWN)
                else if (call in HealthBridge.CALLS) health.handle(call, args)
                else watch.handle(call, args) { tell(asOf, reply, JSONObject().put("id", id).put("progress", it)) }
            }.getOrElse {
                Trail.of(context).failed("bridge.failed", it, "call" to call)
                JSONObject().put("ok", false).put("fix", "FAILED")
            }
            tell(asOf, reply, answer.put("id", id))
        }
    }

    /** The proxy is the WebView's, so it is told on its own thread. */
    private fun tell(asOf: Int, reply: JavaScriptReplyProxy, o: JSONObject) = main.post {
        if (asOf == page) reply.postMessage(o.toString())
    }

    @Volatile private var askedOn = -1

    /** API 37 finds nothing on the Wi-Fi without it; the next call looks once it is given. Asked
     * once a page, so a page can't keep Android's question up. */
    private fun askForNearby(asOf: Int) {
        if (Build.VERSION.SDK_INT < 37 || askedOn == asOf || context.checkSelfPermission(Manifest.permission.ACCESS_LOCAL_NETWORK) == PackageManager.PERMISSION_GRANTED) return
        askedOn = asOf
        main.post { (web.context as? Activity)?.requestPermissions(arrayOf(Manifest.permission.ACCESS_LOCAL_NETWORK), NEARBY) }
    }

    /** The watch's host, in the app's own prefs; at first the native walk's, so moving to the page
     * does not pair the watch again for nothing. */
    private class Pins(context: Context) : WatchBridge.Pins {
        private val prefs = context.getSharedPreferences("watch_bridge", Context.MODE_PRIVATE)
        private val native = context.getSharedPreferences("add_watch", Context.MODE_PRIVATE)

        override var host: String?
            get() = (prefs.getString(HOST, null) ?: native.getString(HOST, null))?.takeIf(HOST_FORM::matches)
            set(value) {
                prefs.edit().putString(HOST, value).apply()
            }
    }

    companion object {
        const val VERSION = 1
        private const val NAME = "jbrainNative"
        private const val NEARBY = 37
        /** The largest call is a pairing code's contents, 8 KiB at most. */
        private const val MAX_MESSAGE = 16 * 1024
        private const val HOST = "host"
        private val HOST_FORM = Regex("[0-9A-Za-z.:%-]{1,253}")

        /** What this build can do, each named with its own version. */
        val CAPABILITIES = listOf(WatchBridge.CAPABILITY, HealthBridge.CAPABILITY)

        private val SCRIPT = """
            (() => {
              if (window !== window.top) return;
              const link = window.$NAME;
              const waiting = new Map();
              let next = 0;
              link.onmessage = (e) => {
                let m;
                try { m = JSON.parse(e.data); } catch { return; }
                const w = waiting.get(m.id);
                if (!w) return;
                if (m.progress) return w.progress?.(m.progress);
                waiting.delete(m.id);
                delete m.id;
                w.done(m);
              };
              const capabilities = ${CAPABILITIES.joinToString(prefix = "[", postfix = "]") { JSONObject.quote(it) }};
              window.__jbrainNative = Object.freeze({
                version: $VERSION,
                capabilities: () => capabilities.slice(),
                call: (name, args = {}, progress) => new Promise((done) => {
                  const id = next++;
                  waiting.set(id, { done, progress });
                  link.postMessage(JSON.stringify({ id, call: String(name), args }));
                }),
              });
            })();
        """.trimIndent()
    }
}
