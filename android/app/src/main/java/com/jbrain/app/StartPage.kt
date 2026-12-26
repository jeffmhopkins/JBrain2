package com.jbrain.app

import com.jbrain.boxlink.HomePath
import com.jbrain.boxlink.Tunnel

/** The page the app signs in from, served by the app itself on the box's origin, so that its two
 * requests go through the WebView's own connection: the phone's certificate, and a key exchange
 * Android's own HTTP stack may not have. It says how it went over the bridge ([PageBridge]). */
object StartPage {
    const val PATH = "/__app/start"
    const val URL = OWNER_ORIGIN + PATH

    /** The query that signs in without asking where the box is (the assistant's sheet). */
    const val QUICK = "quick"

    /** How the box answered. */
    enum class Answer { IN, WAITING, REMOVED, LOST }

    fun answer(word: String): Answer? = Answer.entries.firstOrNull { it.name.equals(word, ignoreCase = true) }

    // 403 is the device guard's: pending, or no phone it knows.
    val HTML = """
        <!doctype html><meta charset="utf-8"><meta name="color-scheme" content="dark light"><title>JBrain</title>
        <script>
        (async () => {
          const say = (state, home, away) => jbrainApp.postMessage(JSON.stringify({ do: "start", state, home, away }));
          // Where to find it from now on, at home ([HomePath]) and away ([Tunnel]). Never worth
          // waiting long for.
          const signedIn = async () => {
            if (new URLSearchParams(location.search).has("$QUICK")) return say("in");
            let at = {};
            try {
              const r = await fetch("/api/owner-devices/home-address", { signal: AbortSignal.timeout(1500) });
              if (r.ok) at = await r.json();
            } catch {}
            say("in", at.address ?? undefined, at.public_url ?? undefined);
          };
          const refused = async (r) =>
            (await r.text()).includes("device not enrolled") ? "removed" : "waiting";
          try {
            const me = await fetch("/api/auth/me", { cache: "no-store" });
            if (me.ok) return signedIn();
            if (me.status === 403) return say(await refused(me));
            if (me.status !== 401) return say("lost");
            const mint = await fetch("/api/owner-devices/session", { method: "POST" });
            if (mint.ok) return signedIn();
            say(mint.status === 403 ? await refused(mint) : "lost");
          } catch {
            say("lost");
          }
        })();
        </script>
    """.trimIndent()
}
