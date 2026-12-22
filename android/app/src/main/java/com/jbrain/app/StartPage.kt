package com.jbrain.app

/** The page the app signs in from, served by the app itself on the box's origin, so that its two
 * requests go through the WebView's own connection: the phone's certificate, and a key exchange
 * Android's own HTTP stack may not have. It says how it went over the bridge ([PageBridge]). */
object StartPage {
    const val PATH = "/__app/start"
    const val URL = OWNER_ORIGIN + PATH

    /** How the box answered. */
    enum class Answer { IN, WAITING, REMOVED, LOST }

    fun answer(word: String): Answer? = Answer.entries.firstOrNull { it.name.equals(word, ignoreCase = true) }

    // 403 is the device guard's: pending, or no phone it knows.
    val HTML = """
        <!doctype html><meta charset="utf-8"><meta name="color-scheme" content="dark light"><title>JBrain</title>
        <script>
        (async () => {
          const say = (state) => jbrainApp.postMessage(JSON.stringify({ do: "start", state }));
          const refused = async (r) =>
            (await r.text()).includes("device not enrolled") ? "removed" : "waiting";
          try {
            const me = await fetch("/api/auth/me", { cache: "no-store" });
            if (me.ok) return say("in");
            if (me.status === 403) return say(await refused(me));
            if (me.status !== 401) return say("lost");
            const mint = await fetch("/api/owner-devices/session", { method: "POST" });
            if (mint.ok) return say("in");
            say(mint.status === 403 ? await refused(mint) : "lost");
          } catch {
            say("lost");
          }
        })();
        </script>
    """.trimIndent()
}
