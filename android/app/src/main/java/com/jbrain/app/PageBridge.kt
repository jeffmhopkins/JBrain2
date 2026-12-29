package com.jbrain.app

import com.jbrain.boxlink.HomePath
import com.jbrain.boxlink.Tunnel
import com.jbrain.boxlink.OWNER_HOST
import android.net.Uri
import com.jbrain.app.dictate.Ear
import com.jbrain.app.notify.Tapped
import android.webkit.WebView
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.WebMessageCompat
import androidx.webkit.WebViewCompat
import org.json.JSONException
import org.json.JSONObject

/** What the box's pages may ask of the phone: say how signing in went, open the share sheet, save
 * a file, say which chat it shows, offer a held picture's menu, open GrowBot's creature in the page's place, start (or recheck) location tracking, listen for the owner's Tiles, open Add a watch or Update the watch, open the phone keyboard's setup, and set its noise gate.
 * Only the box's own origin, and only its main frame; anything else is dropped. */
class PageBridge(
    private val web: WebView,
    private val host: Host,
    private val creature: (String) -> Unit,
    private val trackLocation: () -> Unit,
    /** Add a watch, or with `true` Update the watch. */
    private val addWatch: (update: Boolean) -> Unit,
    /** Device settings → Tiles: listen, stop, or say which. */
    private val tiles: (Tiles) -> Unit = {},
    /** Ring the owner's Tile with this id from the phone. */
    private val ringTile: (String) -> Unit = {},
    /** The chat the page shows, as its tap target, or null for none (notify/OnScreen.kt). */
    private val viewing: (String?) -> Unit = {},
) {
    enum class Tiles { ON, OFF, STATE }

    interface Host {
        fun started(answer: StartPage.Answer, homeAddress: String?, awayUrl: String?)
        fun share(title: String?, text: String)
        /** [size] is the file's weight as the box gave it, 0 when it didn't. */
        fun save(name: String, type: String, keep: Keep, size: Long): Saver
        fun saved(ok: Boolean, name: String, keep: Keep)

        /** The page's picture at [url] was held; [done] hears what to do with it, if anything. */
        fun pictureMenu(url: String, done: (Keep) -> Unit)

        /** The assist sheet's "Open in JBrain": the app proper, on [target]. Only the sheet acts. */
        fun assistOpen(target: String) = Unit

        /** The assist sheet is done with. */
        fun assistClose() = Unit

        /** Android's assistant settings, where the switch that shares the screen is. */
        fun assistSettings() = Unit

        /** The sheet's page is on screen, and when its own parts of that came, in ms since it
         * began loading (AssistApp's `ShownTiming`). */
        fun assistShown(mount: Long, shot: Long, shown: Long, by: String) = Unit

        /** Device settings → This phone → Phone keyboard: the keyboard's setup screen. */
        fun keyboard() = Unit

        /** Device settings' dictation noise gate, for the voice keyboard to hear with. */
        fun dictateGate(gate: Ear.Gate) = Unit
    }

    /** Where a file being saved goes. */
    interface Saver {
        fun write(chunk: ByteArray)
        fun finish()
        fun abandon()
    }

    private var saving: Saver? = null
    private var name = ""
    private var keep = Keep.DOWNLOADS

    fun install() {
        val origins = setOf(OWNER_ORIGIN)
        WebViewCompat.addWebMessageListener(web, NAME, origins) { _, message, origin, mainFrame, reply ->
            if (mainFrame && isBox(origin)) receive(message, reply)
        }
        WebViewCompat.addDocumentStartJavaScript(web, SCRIPT, origins)
    }

    /** The page is gone, and with it the rest of the file and the chat it showed. */
    fun reset() {
        viewing(null)
        saving?.abandon()
        saving = null
    }

    private fun isBox(origin: Uri) = origin.scheme == "https" && origin.host == OWNER_HOST && origin.port in setOf(-1, 443)

    private fun receive(message: WebMessageCompat, reply: JavaScriptReplyProxy) {
        if (message.type == WebMessageCompat.TYPE_ARRAY_BUFFER) return chunk(message.arrayBuffer, reply)
        val o = try {
            JSONObject(message.data ?: return)
        } catch (_: JSONException) {
            return
        }
        when (o.optString("do")) {
            "start" -> StartPage.answer(o.optString("state"))?.let {
                host.started(it, o.optString("home").takeIf(HomePath::isHomeAddress), Tunnel.origin(o.optString("away")))
            }
            "share" -> {
                val text = listOf("text", "url").map(o::optString).filter(String::isNotEmpty).joinToString("\n")
                if (text.isNotEmpty()) host.share(o.optString("title").ifEmpty { null }, text)
            }
            "creature" -> creature(o.optString("url"))
            "save" -> {
                reset()
                name = o.optString("name")
                keep = when (o.optString("to")) {
                    "copy" -> Keep.CLIPBOARD
                    "share" -> Keep.SHARE
                    else -> Keep.DOWNLOADS
                }
                saving = runCatching { host.save(name, o.optString("type"), keep, o.optLong("size").coerceAtLeast(0)) }.getOrNull()
                next(reply)
            }
            "saved" -> {
                val ok = saving?.let { runCatching(it::finish).isSuccess } ?: false
                saving = null
                host.saved(ok, name, keep)
            }
            "picture" -> o.optString("url").takeIf(Pictures::isPicture)?.let { url ->
                host.pictureMenu(url) { picked ->
                    // The page may have changed while the menu was up: only the box's page hears.
                    if (!isBox(Uri.parse(web.url.orEmpty()))) return@pictureMenu
                    val to = when (picked) {
                        Keep.CLIPBOARD -> "copy"
                        Keep.SHARE -> "share"
                        Keep.DOWNLOADS -> "download"
                    }
                    web.evaluateJavascript("window.__jbrainPicture?.(${JSONObject.quote(url)}, \"$to\")", null)
                }
            }
            "assist_open" -> assistTarget(o.optString("chat"))?.let(host::assistOpen)
            "assist_close" -> host.assistClose()
            "assist_settings" -> host.assistSettings()
            "assist_shown" -> host.assistShown(
                o.optLong("mount"), o.optLong("shot"), o.optLong("shown"), o.optString("by").take(8),
            )
            "location" -> trackLocation()
            "tiles" -> tiles(Tiles.ON)
            "tiles_off" -> tiles(Tiles.OFF)
            "tiles_state" -> tiles(Tiles.STATE)
            "tiles_ring" -> o.optString("id").takeIf { TILE_ID.matches(it) }?.let(ringTile)
            "watch" -> addWatch(false)
            "watch_update" -> addWatch(true)
            "viewing" -> viewing(o.optString("chat").takeIf(String::isNotEmpty)?.let(::assistTarget))
            "keyboard" -> host.keyboard()
            "dictate_gate" -> Ear.Gate.named(o.optString("level"))?.let(host::dictateGate)
            "unsaved" -> {
                reset()
                host.saved(false, name, keep)
            }
        }
    }

    private fun chunk(data: ByteArray, reply: JavaScriptReplyProxy) {
        val written = saving?.let { runCatching { it.write(data) }.isSuccess } ?: return
        if (!written) reset()
        next(reply)
    }

    /** The page waits for this before it sends more, so a large file never piles up in memory. */
    private fun next(reply: JavaScriptReplyProxy) = reply.postMessage(if (saving != null) "next" else "stop")

    companion object {
        private const val NAME = "jbrainApp"
        private val TILE_ID = Regex("^[0-9A-Za-z_-]{1,64}$")

        /** Only a chat, in the tap-target grammar: the page can steer the app nowhere a notification couldn't. */
        internal fun assistTarget(chat: String) = "chat:$chat".takeIf(Tapped::allowed)

        // The WebView has no share sheet of its own, and its downloads would go to a system service
        // that can't reach the box. One file at a time, since the pieces carry no name.
        private val SCRIPT = """
            (() => {
              if (window !== window.top) return;
              const app = window.jbrainApp;
              const tell = (o) => app.postMessage(JSON.stringify(o));
              navigator.share ??= async (d = {}) => {
                if (d.files?.length) throw new DOMException("text only", "NotAllowedError");
                // Android passes about half a megabyte to the share sheet, and holds the text twice.
                const size = [d.title, d.text, d.url].join("").length;
                if (size > 50_000) throw new DOMException("too long", "DataError");
                tell({ do: "share", title: d.title, text: d.text, url: d.url && new URL(d.url, location.href).href });
              };
              // GrowBot can't run in a frame here, which gets no camera; the app opens it instead.
              window.__jbrainCreature = (url) => tell({ do: "creature", url: String(url) });
              // The power button's sheet: on to the chat in the app, or closed. Inert in the app itself.
              window.__jbrainAssist = {
                open: (chat) => tell({ do: "assist_open", chat: String(chat) }),
                close: () => tell({ do: "assist_close" }),
                settings: () => tell({ do: "assist_settings" }),
                shown: (t = {}) => tell({ do: "assist_shown", mount: t.mount, shot: t.shot, shown: t.shown, by: String(t.by) }),
              };
              const answer = () => new Promise((done, stop) => {
                app.onmessage = (e) => (e.data === "next" ? done() : stop(new Error("not saved")));
              });
              const save = async (url, name, type, to) => {
                try {
                  const r = await fetch(url);
                  if (!r.ok) throw new Error(String(r.status));
                  type ||= (r.headers.get("content-type") ?? "").split(";")[0].trim();
                  name ??= pictureName(type);
                  const size = Number(r.headers.get("content-length")) || 0;
                  let ready = answer();
                  tell({ do: "save", name, type, to, size });
                  await ready;
                  const from = r.body.getReader();
                  for (;;) {
                    const { done, value } = await from.read();
                    if (done) break;
                    ready = answer();
                    app.postMessage(value.slice().buffer);
                    await ready;
                  }
                  tell({ do: "saved" });
                } catch {
                  tell({ do: "unsaved" });
                }
              };
              // The app hears of a download only by its address, so the name a page gave it is kept here.
              let named = {};
              const note = (a) => { if (a?.download) named = { url: a.href, name: a.download }; };
              const click = HTMLAnchorElement.prototype.click;
              HTMLAnchorElement.prototype.click = function () { note(this); return click.call(this); };
              addEventListener("click", (e) => note(e.target.closest?.("a[download]")), true);
              // Pages let go of a file as soon as they have clicked it; the app reads it a moment later.
              const revoke = URL.revokeObjectURL.bind(URL);
              URL.revokeObjectURL = (url) => { setTimeout(revoke, 60_000, url); };
              // A picture's file name: the box's addresses carry ids, not names.
              const pictureName = (type) => {
                const ext = { "image/jpeg": "jpg", "image/svg+xml": "svg" }[type] ?? type.split("/")[1] ?? "png";
                const at = new Date().toISOString().slice(0, 19).replace(/[-:]/g, "").replace("T", "-");
                return "jbrain-" + at + "." + ext;
              };
              // WebView offers nothing on a held picture; the page's own hold menus come first.
              const own = (url) => url.startsWith(location.origin + "/") || url.startsWith("blob:" + location.origin + "/") || url.startsWith("data:image/");
              addEventListener("contextmenu", (e) => {
                if (e.defaultPrevented) return;
                const at = e.target;
                // A badge or a clear layer over the picture is still a hold on the picture; text over
                // it is held to be selected.
                const bare = at instanceof Element && !at.textContent.trim();
                const img = document.elementsFromPoint(e.clientX, e.clientY)
                  .find((el) => el instanceof HTMLImageElement && (el === at || (bare && el.parentElement?.contains(at))));
                const url = img?.currentSrc || img?.src;
                if (!url || !own(url)) return;
                e.preventDefault();
                tell({ do: "picture", url });
              });
              window.__jbrainPicture = (url, to) => {
                last = last.then(() => save(url, null, "", to === "download" ? undefined : to));
              };
              window.__jbrainTrackLocation = () => tell({ do: "location" });
              window.__jbrainListenTiles = () => tell({ do: "tiles" });
              window.__jbrainTiles = {
                state: () => tell({ do: "tiles_state" }),
                on: () => tell({ do: "tiles" }),
                off: () => tell({ do: "tiles_off" }),
                ring: (id) => tell({ do: "tiles_ring", id: String(id) }),
              };
              // The chat on screen, "" for none: its question needs no notification while it shows.
              window.__jbrainViewing = (chat) => tell({ do: "viewing", chat: String(chat ?? "") });
              window.__jbrainAddWatch = () => tell({ do: "watch" });
              window.__jbrainUpdateWatch = () => tell({ do: "watch_update" });
              window.__jbrainKeyboard = {
                open: () => tell({ do: "keyboard" }),
                gate: (level) => tell({ do: "dictate_gate", level }),
              };
              let last = Promise.resolve();
              window.__jbrainSave = (url, name, type, unnamed) => {
                if (unnamed && named.url === url) name = named.name;
                last = last.then(() => save(url, name, type, undefined));
              };
            })();
        """.trimIndent()
    }
}
