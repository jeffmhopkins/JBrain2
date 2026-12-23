package com.jbrain.app.watch

import org.json.JSONArray
import org.json.JSONObject

/** What the walkthrough reads from the box: the watch build it offers
 * (`GET /api/owner-devices/app/watch`), the pairing code's contents (`POST /enroll/show`'s
 * `qr_text`) and Settings → Devices's list, where the watch shows up once it joins. Pure, so it is
 * JVM-unit-tested; anything that does not read is null, never a guess. */
object BoxAnswers {
    const val OFFERED = "/api/owner-devices/app/watch"
    const val APK = "/api/owner-devices/app/jbrain-watch.apk"
    const val SHOW = "/api/owner-devices/enroll/show"
    const val DEVICES = "/api/owner-devices"

    fun confirm(id: String) = "$DEVICES/$id/confirm"

    data class Offered(val version: Int, val size: Long)

    data class Device(
        val id: String,
        val label: String,
        val words: List<String>,
        val confirmed: Boolean,
        val revoked: Boolean,
        val lapsed: Boolean,
        /** The box has had a request from it over the owner site. */
        val seen: Boolean,
    )

    /** Null for "no build yet" (the box's `null`) and for anything unreadable. */
    fun offered(body: String): Offered? = runCatching {
        val o = JSONObject(body)
        Offered(o.getInt("version"), o.getLong("size")).takeIf { it.version > 0 && it.size > 0 }
    }.getOrNull()

    /** The QR's contents, only for a code handed back (never when a TV shows it). */
    fun qrText(body: String): String? = runCatching {
        JSONObject(body).optString("qr_text").takeIf { it.isNotBlank() && it.length <= MAX_QR }
    }.getOrNull()

    fun devices(body: String): List<Device> = runCatching {
        val list = JSONArray(body)
        (0 until list.length()).mapNotNull { i ->
            val d = list.optJSONObject(i) ?: return@mapNotNull null
            val words = d.optJSONArray("words") ?: JSONArray()
            Device(
                id = d.optString("id").takeIf { it.isNotEmpty() } ?: return@mapNotNull null,
                label = d.optString("label"),
                words = (0 until words.length()).map { words.optString(it) },
                confirmed = d.optBoolean("confirmed"),
                revoked = d.optBoolean("revoked"),
                lapsed = d.optBoolean("lapsed"),
                seen = !d.isNull("last_seen_at") && d.has("last_seen_at"),
            )
        }
    }.getOrDefault(emptyList())

    /** The device that joined since [before] was read: new, still waiting for the owner, not
     * removed. Two at once is not this watch alone, so neither is offered for confirming. */
    fun joined(devices: List<Device>, before: Set<String>): Device? =
        devices.filter { it.id !in before && !it.revoked && !it.confirmed && !it.lapsed }.singleOrNull()

    private const val MAX_QR = 8 * 1024
}
