package com.jbrain.boxlink

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/** The numbers an app is tuned by, as the box last sent them (backend `jbrain.device_tuning`;
 * docs/plans/ANDROID_APP_PLAN.md design change 10), so changing one is a server change rather than a
 * new build. Every read names the app's own value and the bounds it accepts: a name the box didn't
 * send, a value of the wrong kind or one out of bounds gives the app's own, so the box can only tune
 * an app within limits the app itself set. Pure, so it is JVM-unit-tested. */
class Tuning(private val values: JSONObject = JSONObject()) {
    fun long(name: String, own: Long, min: Long, max: Long): Long {
        val v = values.opt(name) as? Number ?: return own
        val d = v.toDouble()
        return if (d.isFinite() && d >= min && d <= max && d == Math.floor(d)) d.toLong() else own
    }

    fun int(name: String, own: Int, min: Int, max: Int): Int = long(name, own.toLong(), min.toLong(), max.toLong()).toInt()

    fun double(name: String, own: Double, min: Double, max: Double): Double {
        val v = (values.opt(name) as? Number)?.toDouble() ?: return own
        return if (v.isFinite() && v >= min && v <= max) v else own
    }

    /** A list of words, lower case; [own] unless the box sent [1, max] words of at most 60 letters. */
    fun words(name: String, own: Set<String>, max: Int = 100): Set<String> {
        val list = values.opt(name) as? JSONArray ?: return own
        if (list.length() !in 1..max) return own
        val out = (0 until list.length()).map { list.opt(it) as? String ?: return own }
        if (out.any { it.isBlank() || it.length > 60 }) return own
        return out.map { it.trim().lowercase() }.toSet()
    }

    companion object {
        /** The box's answer: its `values`, or null for anything that does not read. */
        fun parse(status: Int, body: String): Tuning? {
            if (status != 200) return null
            return runCatching { Tuning(JSONObject(body).getJSONObject("values")) }.getOrNull()
        }
    }
}

/** The last [Tuning] the box sent, kept across restarts, and asked again at most every [EVERY_MS].
 * Until the box first answers, every read gives the app's own value. */
class TuningStore(context: Context, private val path: String) {
    private val prefs = context.applicationContext.getSharedPreferences("tuning", Context.MODE_PRIVATE)

    @Volatile var current: Tuning = load()
        private set

    private fun load(): Tuning =
        prefs.getString(BODY, null)?.let { Tuning.parse(200, it) } ?: Tuning()

    /** Asks the box with [call] (method, path to status, body) when due; a failure keeps what it had. */
    fun refreshIfDue(nowMs: Long, call: (String, String) -> Pair<Int, String>) {
        if (!due(prefs.getLong(AT, 0), nowMs)) return
        val (status, body) = runCatching { call("GET", path) }.getOrNull() ?: return
        val got = Tuning.parse(status, body) ?: return
        prefs.edit().putString(BODY, body).putLong(AT, nowMs).apply()
        current = got
    }

    companion object {
        const val EVERY_MS = 60 * 60_000L
        private const val BODY = "body"
        private const val AT = "at"

        /** A clock set back counts as due. */
        fun due(lastMs: Long, nowMs: Long) = nowMs - lastMs !in 0 until EVERY_MS
    }
}
