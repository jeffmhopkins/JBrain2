package com.jbrain.app.alarms

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.content.edit
import com.jbrain.app.App
import com.jbrain.app.Trail
import com.jbrain.app.notify.BoxSession
import com.jbrain.app.notify.Channels
import com.jbrain.app.notify.Opened
import com.jbrain.app.notify.Tapped
import java.time.Duration
import java.time.Instant
import java.util.concurrent.Executors
import org.json.JSONObject

/** The phone's own alarm clock (docs/archive/OWNER_NOTIFICATIONS_PLAN.md wave N5): keeps the
 * [Book] in step with the box, arms the next ring of each alarm with the system, and tells the
 * box what rang. Separate from the desk panel's alarms, which ring there and only there. */
class Alarms private constructor(private val context: Context) {
    // Device-protected: after a restart the alarms ring before the owner first unlocks.
    private val store: Context = context.createDeviceProtectedStorageContext()
    val book = Book(
        load = { prefs().getString(KEY, null) },
        save = { prefs().edit { putString(KEY, it) } },
    )
    private val work = Executors.newSingleThreadExecutor { Thread(it, "alarms").apply { isDaemon = true } }
    private val manager get() = context.getSystemService(AlarmManager::class.java)
    private val app get() = context.applicationContext as App
    private val box: BoxSession get() = app.box
    private val trail get() = Trail.of(context)

    /** Catch up with the box off the caller's thread; one at a time, in order. */
    fun syncSoon() {
        work.execute { runCatching(::sync).onFailure { trail.failed("alarms.sync", it) } }
    }

    /** Tell the box what rang, then take what changed since [Book.version] and re-arm. */
    fun sync() {
        val owner = app.pairing.keyAlias ?: return
        if (book.owner != owner) book.reset(owner)
        flush()
        repeat(2) {
            val after = book.version
            val (status, body) = box.call("GET", "/api/alarms/sync?after=$after")
            if (status != 200) {
                trail.note("alarms.sync", "status" to status, "after" to after)
                return
            }
            val o = JSONObject(body)
            // The box holds less than the phone does: restored or replaced. Start over from it.
            if (o.optLong("head", book.version) < book.version) {
                trail.note("alarms.sync", "status" to status, "after" to after, "head" to o.optLong("head"), "reset" to true)
                book.reset(owner)
                return@repeat
            }
            val rows = o.optJSONArray("alarms")
            val parsed = (0 until (rows?.length() ?: 0)).mapNotNull { rows?.optJSONObject(it)?.let(Alarm::parse) }
            book.apply(parsed, o.optLong("version", book.version))
            trail.note(
                "alarms.sync",
                "status" to status,
                "after" to after,
                "version" to o.optLong("version"),
                "head" to o.optLong("head"),
                "rows" to (rows?.length() ?: 0),
                "parsed" to parsed.size,
            )
            arm()
            return
        }
    }

    /** Hands the system the next ring of every alarm. setAlarmClock rings through Doze and shows
     * in the status bar, as the phone's Clock app's alarms do. One caller at a time: a sync and
     * a clock change arming at once would each cancel what the other set. */
    @Synchronized
    fun arm(now: Instant = Instant.now()) {
        val live = book.all().map { it.id }.toSet()
        val wasArmed = prefs().getStringSet(ARMED, emptySet()).orEmpty()
        (wasArmed - live).forEach { runCatching { manager.cancel(ring(it, 0)) } }
        val armed = mutableSetOf<String>()
        val exact = runCatching { manager.canScheduleExactAlarms() }.getOrDefault(false)
        for (alarm in book.all()) {
            val at = book.next(alarm.id, now)
            if (at == null || !exact) {
                runCatching { manager.cancel(ring(alarm.id, 0)) }
                continue
            }
            val show = PendingIntent.getActivity(
                context,
                0,
                Intent(context, Opened::class.java)
                    .setAction(Channels.ACTION_OPEN)
                    .putExtra(Channels.EXTRA_OPEN, Tapped.ALARMS),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            // One alarm the system refuses must not leave every one after it unarmed. A timer is
            // exact too, but not an alarm clock: the status bar's next alarm is a real one.
            runCatching {
                val call = ring(alarm.id, at.toEpochMilli())
                if (alarm.rings) {
                    manager.setAlarmClock(AlarmManager.AlarmClockInfo(at.toEpochMilli(), show), call)
                } else {
                    manager.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at.toEpochMilli(), call)
                }
                armed += alarm.id
            }
        }
        prefs().edit { putStringSet(ARMED, armed) }
        trail.note("alarms.armed", "alarms" to book.all().size, "armed" to armed.size, "exact" to exact)
        runCatching { Timers.show(context, book.all().filter { it.timer && book.next(it.id, now) != null }, now) }
        // Due while the phone was off or asleep past it: a little late still rings; later is a miss.
        for (late in book.late(now)) {
            // Ringing now, or waiting its turn behind another: it is being rung, not missed.
            if (RingService.busy(late.alarm.id)) continue
            if (!late.alarm.rings) {
                // A pop-up is the whole of a timer's ring, however late: it says when it was done.
                book.rang(late.alarm.id, late.due)
                book.tell(late.alarm.id, STOPPED, now)
                runCatching { TimerDone.post(context, late.alarm, late.due) }
                work.execute { runCatching(::flush) }
            } else if (book.missed(late, now, LATE)) {
                book.rang(late.alarm.id, late.due)
                book.tell(late.alarm.id, MISSED, now)
                runCatching { RingService.missedNote(context, late.alarm, late.due, null) }
            } else {
                runCatching { RingService.ring(context, late.alarm.id, late.due.toEpochMilli()) }
            }
        }
    }

    /** What the owner did with a ring, or the 10 minutes ran out. */
    fun ended(id: String, at: Instant, event: String) {
        book.rang(id, at)
        book.tell(id, event, Instant.now())
        if (event == SNOOZED) book.get(id)?.let { book.snooze(id, Instant.now() + Duration.ofMinutes(it.snoozeMin.toLong())) }
        arm()
        work.execute { runCatching(::flush) }
    }

    /** The phone no longer belongs to that box: nothing of its alarms stays armed, shown or kept. */
    @Synchronized
    fun forget() {
        val armed = prefs().getStringSet(ARMED, emptySet()).orEmpty() + book.all().map { it.id }
        armed.forEach { runCatching { manager.cancel(ring(it, 0)) } }
        prefs().edit { remove(ARMED) }
        book.reset("")
        RingService.send(context, RingService.STOP)
        Channels.clearAll(context)
    }

    fun cancelTimer(id: String) {
        work.execute {
            runCatching {
                box.call("PATCH", "/api/alarms/${Uri.encode(id)}", JSONObject().put("enabled", false).toString())
                sync()
            }
        }
    }

    /** A timer's time came: its pop-up, and the box told it is over, as a stopped ring would.
     * On [arm]'s lock, whose late path could otherwise pop the same timer up between the check
     * and the post. */
    @Synchronized
    fun timerDone(alarm: Alarm, at: Instant) {
        if (!alarm.enabled || book.done(alarm.id, at)) return
        runCatching { TimerDone.post(context, alarm, at) }
        ended(alarm.id, at, STOPPED)
    }

    /** A ring has begun: marked at once, so a crash or a restart mid-ring can't ring it again. */
    fun rang(id: String, at: Instant) {
        book.rang(id, at)
        book.tell(id, "rang", Instant.now())
        arm()
        work.execute { runCatching(::flush) }
    }

    private fun flush() {
        for (p in book.pending()) {
            val body = JSONObject().put("event", p.event).put("at", p.at.toString()).toString()
            val (status, _) = box.call("POST", "/api/alarms/${Uri.encode(p.id)}/events", body)
            // 404: the box no longer has it (deleted meanwhile); nothing more to say about it.
            if (status in 200..299 || status == 404 || status == 422) book.told(p) else return
        }
    }

    private fun ring(id: String, at: Long): PendingIntent = PendingIntent.getBroadcast(
        context,
        0,
        Intent(context, RingReceiver::class.java)
            .setAction(RingReceiver.ACTION)
            .setIdentifier("ring:$id")
            .putExtra(RingReceiver.EXTRA_ID, id)
            .putExtra(RingReceiver.EXTRA_AT, at),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun prefs() = store.getSharedPreferences("alarms", Context.MODE_PRIVATE)

    companion object {
        const val SIGNAL = "alarms_changed"
        const val STOPPED = "stopped"
        const val SNOOZED = "snoozed"
        const val MISSED = "missed"
        private const val KEY = "book"
        private const val ARMED = "armed"
        private val LATE = Duration.ofMinutes(10)

        @Volatile private var one: Alarms? = null

        fun of(context: Context): Alarms =
            one ?: synchronized(this) { one ?: Alarms(context.applicationContext).also { one = it } }
    }
}
