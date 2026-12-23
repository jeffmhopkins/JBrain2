package com.jbrain.app.alarms

import java.time.Duration
import java.time.Instant
import org.json.JSONArray
import org.json.JSONObject

/** What the phone holds of its alarms, kept across restarts: the rows as last synced and the
 * version they came at, plus what only the phone knows — what already rang, what is snoozed
 * until when, since when it has known each one, and what it has yet to tell the box. Pure state
 * over a string, for the tests. */
class Book(private val load: () -> String?, private val save: (String) -> Unit) {
    data class Pending(val id: String, val event: String, val at: Instant)

    /** A ring that came due while nothing could ring it (the phone off, or asleep past it). */
    data class Late(val alarm: Alarm, val due: Instant)

    var version = 0L
        private set

    /** Which pairing these rows came from: a phone paired again starts its book over. */
    var owner = ""
        private set
    private val alarms = linkedMapOf<String, Alarm>()
    private val handled = mutableMapOf<String, Instant>()
    private val snoozed = mutableMapOf<String, Instant>()
    private val seen = mutableMapOf<String, Instant>()
    private val pending = mutableListOf<Pending>()

    init {
        read()
    }

    @Synchronized fun all(): List<Alarm> = alarms.values.toList()

    @Synchronized fun get(id: String): Alarm? = alarms[id]

    @Synchronized fun pending(): List<Pending> = pending.toList()

    @Synchronized fun snoozedUntil(id: String): Instant? = snoozed[id]

    /** Whether the ring due at [at] already began (or was reported missed): a second call for
     * it, a stale broadcast or a late ring queued behind another, must not ring it again. */
    @Synchronized fun done(id: String, at: Instant): Boolean = handled[id]?.let { it >= at } ?: false

    /** Forget everything: a new pairing, or a box that was restored behind what the phone holds. */
    @Synchronized fun reset(owner: String) {
        this.owner = owner
        version = 0
        alarms.clear()
        handled.clear()
        snoozed.clear()
        seen.clear()
        pending.clear()
        write()
    }

    /** Rows past [version] from the box; a deleted one goes. */
    @Synchronized fun apply(rows: List<Alarm>, next: Long, now: Instant = Instant.now()) {
        for (row in rows) {
            val old = alarms[row.id]
            if (row.deleted) {
                alarms.remove(row.id)
                handled.remove(row.id)
                snoozed.remove(row.id)
                seen.remove(row.id)
                continue
            }
            // A new time, or switched back on, is a new promise: what rang and any snooze are past.
            val renewed = old != null && (
                old.minute != row.minute || old.days != row.days || old.zone != row.zone || old.ringAt != row.ringAt ||
                    old.fireAt != row.fireAt || (!old.enabled && row.enabled)
                )
            if (renewed) handled.remove(row.id)
            if (renewed || !row.enabled) snoozed.remove(row.id)
            // What came due before the phone knew of it is no miss of the phone's.
            if (old == null || renewed) seen[row.id] = now
            alarms[row.id] = row
        }
        version = maxOf(version, next)
        write()
    }

    /** When [id] next rings after [now]: its snooze if one stands, else its own next time past
     * whatever already rang. A one-off or a timer that rang is done until the box changes it. */
    @Synchronized fun next(id: String, now: Instant): Instant? {
        val alarm = alarms[id] ?: return null
        if (!alarm.enabled) return null
        snoozed[id]?.let { if (it > now) return it }
        val rang = handled[id]
        if (rang != null && (alarm.timer || alarm.days == 0)) return null
        return alarm.nextRing(maxOf(now, rang ?: now))
    }

    /** Rings that came due since the phone knew of them and were never rung: within [grace]
     * they still ring, late; older, they were missed. A standing snooze counts as due too. */
    @Synchronized fun late(now: Instant): List<Late> = alarms.values.mapNotNull { alarm ->
        if (!alarm.enabled) return@mapNotNull null
        val snooze = snoozed[alarm.id]?.takeIf { it <= now }
        val due = snooze ?: alarm.lastDue(now) ?: return@mapNotNull null
        val known = seen[alarm.id] ?: Instant.EPOCH
        val rang = handled[alarm.id]
        if (due <= known || (snooze == null && rang != null && rang >= due)) null else Late(alarm, due)
    }

    fun missed(late: Late, now: Instant, grace: Duration) = late.due < now - grace

    /** The ring at [at] is over, or has begun: it never rings again for that time. */
    @Synchronized fun rang(id: String, at: Instant) {
        handled[id] = maxOf(handled[id] ?: Instant.EPOCH, at)
        snoozed.remove(id)
        write()
    }

    @Synchronized fun snooze(id: String, until: Instant) {
        snoozed[id] = until
        write()
    }

    @Synchronized fun tell(id: String, event: String, at: Instant) {
        pending += Pending(id, event, at)
        while (pending.size > MAX_PENDING) pending.removeAt(0)
        write()
    }

    @Synchronized fun told(sent: Pending) {
        pending.remove(sent)
        write()
    }

    private fun read() {
        val o = runCatching { JSONObject(load() ?: return) }.getOrNull() ?: return
        version = o.optLong("version", 0)
        owner = o.optString("owner", "")
        o.optJSONArray("alarms")?.let { a ->
            for (i in 0 until a.length()) a.optJSONObject(i)?.let(Alarm::parse)?.let { alarms[it.id] = it }
        }
        times(o.optJSONObject("handled"), handled)
        times(o.optJSONObject("snoozed"), snoozed)
        times(o.optJSONObject("seen"), seen)
        o.optJSONArray("pending")?.let { a ->
            for (i in 0 until a.length()) {
                val p = a.optJSONObject(i) ?: continue
                runCatching { pending += Pending(p.getString("id"), p.getString("event"), Instant.ofEpochMilli(p.getLong("at"))) }
            }
        }
    }

    private fun times(from: JSONObject?, into: MutableMap<String, Instant>) {
        from?.keys()?.forEach { k -> into[k] = Instant.ofEpochMilli(from.optLong(k)) }
    }

    private fun write() {
        val o = JSONObject()
            .put("version", version)
            .put("owner", owner)
            .put("alarms", JSONArray(alarms.values.map(Alarm::toJson)))
            .put("handled", JSONObject(handled.mapValues { it.value.toEpochMilli() }))
            .put("snoozed", JSONObject(snoozed.mapValues { it.value.toEpochMilli() }))
            .put("seen", JSONObject(seen.mapValues { it.value.toEpochMilli() }))
            .put("pending", JSONArray(pending.map { JSONObject().put("id", it.id).put("event", it.event).put("at", it.at.toEpochMilli()) }))
        save(o.toString())
    }

    private companion object {
        const val MAX_PENDING = 200
    }
}
