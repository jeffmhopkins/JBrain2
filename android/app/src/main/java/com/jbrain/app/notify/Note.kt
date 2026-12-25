package com.jbrain.app.notify

import org.json.JSONException
import org.json.JSONObject

/** One notification as the box sends it (backend api/notifications.py `wire`). */
data class Note(
    val kind: String,
    val channel: String,
    val title: String,
    val body: String,
    val open: String,
    val collapse: String,
    val private: Boolean,
    val signal: Boolean,
    val seq: Long,
    /** The phone's alone: a watch talk's reply, kept off the watch that just spoke it. */
    val local: Boolean,
    val id: String,
) {
    /** What the system keys it by: one slot per collapse key, else one per notification. */
    val tag: String get() = collapse.ifEmpty { id.ifEmpty { "seq:$seq" } }

    companion object {
        fun parse(data: String): Note? = try {
            val o = JSONObject(data)
            Note(
                kind = o.text("kind"),
                channel = o.text("channel").takeIf { it in Channels.FROM_BOX } ?: Channels.RESULTS,
                title = o.text("title").take(MAX_TITLE),
                body = o.text("body").take(MAX_BODY),
                open = o.text("open"),
                collapse = o.text("collapse"),
                private = o.optBoolean("private", false),
                signal = o.optBoolean("signal", false),
                seq = if (o.isNull("seq")) 0 else o.optLong("seq", 0),
                local = o.optBoolean("local", false),
                id = o.text("id"),
            )
        } catch (_: JSONException) {
            null
        }

        // Android reads a JSON null as the word "null".
        private fun JSONObject.text(key: String) = if (isNull(key)) "" else optString(key)

        private const val MAX_TITLE = 512
        private const val MAX_BODY = 4_000
    }
}
