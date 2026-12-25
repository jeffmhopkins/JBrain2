package com.jbrain.app.assist

import android.content.ClipboardManager
import android.content.Context
import android.webkit.WebResourceResponse
import org.json.JSONObject

/** Text for the sheet's box to quote: picked in another app's selection menu ([AskText]), or just
 * copied, which the page offers for one tap. Kept in memory for the one sheet it came with: a
 * new hold or the sheet closing bumps [AssistShot.generation], and the quote goes with it. */
object AssistQuote {
    const val PATH = "/__assist/quote"

    // Long enough for a paragraph or two; past this the box would be all quote.
    private const val MAX_CHARS = 4_000

    // Only a copy this fresh is offered: an old one was copied for something else.
    private const val COPIED_MS = 120_000L

    private data class Held(val text: String, val from: String, val kind: String, val of: Long)

    @Volatile private var held: Held? = null

    /** From another app's selection menu, for the sheet about to open (after [AssistShot.clear]). */
    fun pick(text: CharSequence, from: String) {
        held = Held(text.toString().take(MAX_CHARS), from, "picked", AssistShot.generation)
    }

    /** What the owner just copied, if anything fresh: read once the sheet has focus, the one
     * moment Android lets an app that isn't the keyboard see the clipboard. False if nothing new. */
    fun offerCopied(context: Context, now: Long = System.currentTimeMillis()): Boolean {
        if (held?.of == AssistShot.generation) return false
        val clipboard = context.getSystemService(ClipboardManager::class.java) ?: return false
        // The description first: reading the clip itself shows Android's "pasted from your
        // clipboard" notice, so it is read only for a fresh copy that will be offered.
        val description = clipboard.primaryClipDescription ?: return false
        // A password manager marks what it copies as sensitive: never offered.
        if (description.extras?.getBoolean(SENSITIVE) == true) return false
        if (now - description.timestamp > COPIED_MS) return false
        if (!description.hasMimeType("text/*")) return false
        val clip = clipboard.primaryClip ?: return false
        if (clip.itemCount == 0) return false
        val text = clip.getItemAt(0).text?.toString()?.trim().orEmpty()
        if (text.isEmpty()) return false
        held = Held(text.take(MAX_CHARS), "", "copied", AssistShot.generation)
        return true
    }

    private fun current(): Held? = held?.takeIf { it.of == AssistShot.generation }

    /** The open sheet's page, told when a quote is picked while it is up (its own selection
     * menu lists Ask JBrain too): restarting it would lose the conversation. */
    @Volatile var onPicked: (() -> Unit)? = null

    /** What the sheet's page gets at [PATH]: the quote as JSON, or 404 when there is none. */
    fun response(): WebResourceResponse {
        val now = current()
        val headers = mapOf("Cache-Control" to "no-store")
        if (now == null) return WebResourceResponse("application/json", "utf-8", 404, "Not Found", headers, "".byteInputStream())
        val json = JSONObject().put("text", now.text).put("from", now.from).put("kind", now.kind).toString()
        return WebResourceResponse("application/json", "utf-8", 200, "OK", headers, json.byteInputStream())
    }

    fun clear() {
        held = null
    }

    /** Clears the quote only if it is still the one of [of]: a sheet closing late must not take
     * the next one's, picked as it was being replaced. */
    fun clear(of: Long) {
        if (held?.of == of) held = null
    }

    // ClipDescription.EXTRA_IS_SENSITIVE, by its value so it reads on every Android version.
    private const val SENSITIVE = "android.content.extra.IS_SENSITIVE"
}
