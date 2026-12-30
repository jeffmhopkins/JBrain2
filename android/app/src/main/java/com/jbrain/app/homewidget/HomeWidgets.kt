package com.jbrain.app.homewidget

import android.content.Context
import android.util.Base64
import androidx.core.content.edit
import java.io.File
import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.util.Locale
import org.json.JSONObject

/** The phone's side of `/api/app/widgets` (backend api/phone_widgets.py). Pure apart from
 * [decode], so its parsing is JVM-unit-tested. */
object HomeWidgets {
    const val LIST = "/api/app/widgets/list"
    fun refreshPath(id: String) = "/api/app/widgets/$id/refresh"

    // A picture is a few hundred kilobytes of PNG, a third more as base64; this leaves room.
    const val MAX_REPLY = 8 * 1024 * 1024
    // The box gives a run up to 120 s (agent/widgets.py RUN_WALL_SECONDS), then draws it.
    const val REFRESH_TIMEOUT_MS = 150_000

    /** A 404 that means the item is gone, not a box without these routes or any other miss. */
    fun removed(status: Int, body: String) = status == 404 && body.contains("no such library widget")

    private val ID = Regex("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

    data class Item(val id: String, val title: String, val topic: String)

    data class Picture(val title: String, val drawnAtMs: Long?, val png: ByteArray?, val error: String?)

    /** The library as the picker lists it; an id the box would never send is dropped, since it
     * lands in a path. */
    fun items(reply: String): List<Item> = runCatching {
        val rows = JSONObject(reply).getJSONArray("items")
        (0 until rows.length()).mapNotNull { i ->
            val o = rows.getJSONObject(i)
            val id = o.optString("id").takeIf(ID::matches) ?: return@mapNotNull null
            Item(id, o.optString("title").ifBlank { "Untitled widget" }, o.optString("topic"))
        }
    }.getOrDefault(emptyList())

    fun picture(reply: String, decode: (String) -> ByteArray = ::base64): Picture? = runCatching {
        val o = JSONObject(reply)
        val png = o.optString("png").takeIf { o.has("png") && !o.isNull("png") && it.isNotEmpty() }?.let(decode)
        val at = o.optString("preview_at").takeIf { o.has("preview_at") && !o.isNull("preview_at") }
            ?.let { OffsetDateTime.parse(it).toInstant().toEpochMilli() }
        val error = o.optString("error").takeIf { o.has("error") && !o.isNull("error") && it.isNotBlank() }
        Picture(o.optString("title"), at, png, error)
    }.getOrNull()

    fun allowed(id: String) = ID.matches(id)

    /** The footer: what it is and when its picture was drawn, as the chat card's time chip says it. */
    fun footer(title: String, drawnAtMs: Long?, nowMs: Long, zone: ZoneId = ZoneId.systemDefault(), locale: Locale = Locale.getDefault()): String {
        if (drawnAtMs == null) return title
        val at = Instant.ofEpochMilli(drawnAtMs).atZone(zone)
        val now = Instant.ofEpochMilli(nowMs).atZone(zone)
        val time = DateTimeFormatter.ofLocalizedTime(FormatStyle.SHORT).withLocale(locale).format(at)
        val day = when {
            at.toLocalDate() == now.toLocalDate() -> time
            at.year == now.year -> DateTimeFormatter.ofPattern("MMM d", locale).format(at) + ", " + time
            else -> DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM).withLocale(locale).format(at)
        }
        return "$title · $day"
    }

    private fun base64(text: String): ByteArray = Base64.decode(text, Base64.DEFAULT)
}

/** Which library widget each home-screen widget shows, and the last picture it drew, so a
 * redraw (a reboot, a launcher restart) paints at once rather than waiting on the box. In the
 * app's no-backup storage: it is the box's data, never sent to a cloud backup. */
class HomeWidgetStore(private val context: Context) {
    private val prefs = context.getSharedPreferences("home_widgets", Context.MODE_PRIVATE)
    private val dir get() = File(context.noBackupFilesDir, "home_widgets").apply { mkdirs() }

    data class Shown(val itemId: String, val title: String, val drawnAtMs: Long?)

    fun shown(widgetId: Int): Shown? {
        val item = prefs.getString("$widgetId.item", null)?.takeIf(HomeWidgets::allowed) ?: return null
        val at = prefs.getLong("$widgetId.at", -1).takeIf { it >= 0 }
        return Shown(item, prefs.getString("$widgetId.title", null).orEmpty(), at)
    }

    fun pick(widgetId: Int, item: HomeWidgets.Item) {
        val changed = prefs.getString("$widgetId.item", null) != item.id
        prefs.edit {
            putString("$widgetId.item", item.id)
            putString("$widgetId.title", item.title)
            if (changed) remove("$widgetId.at")
        }
        if (changed) file(widgetId).delete()
    }

    fun drew(widgetId: Int, picture: HomeWidgets.Picture) {
        prefs.edit {
            if (picture.title.isNotBlank()) putString("$widgetId.title", picture.title)
            if (picture.drawnAtMs != null) putLong("$widgetId.at", picture.drawnAtMs)
        }
        picture.png?.let { file(widgetId).writeBytes(it) }
    }

    fun png(widgetId: Int): ByteArray? = file(widgetId).takeIf { it.isFile }?.readBytes()

    fun forget(widgetId: Int) {
        prefs.edit { listOf("item", "title", "at").forEach { remove("$widgetId.$it") } }
        file(widgetId).delete()
    }

    private fun file(widgetId: Int) = File(dir, "$widgetId.png")
}
