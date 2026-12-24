package com.jbrain.watch

import com.jbrain.boxlink.OWNER_HOST
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONObject

/** The watch's own updates (docs/plans/WATCH_APP_PLAN.md W3): each Ops → Update has the box sign a
 * new watch build, which the watch asks for at most once a day when its screen opens, and every few
 * hours on the charger ([UpdateJob]). With the right to install its own builds (granted over wireless
 * debugging by Add a watch) it streams the build into Android's installer, marked as needing nobody's
 * say, so the charger's check installs it by itself (owner, 2026-12-24: no updating the apps by hand)
 * and a tap on the screen's offer needs no second one; without it, it says to update from the phone, whose
 * Update the watch installs it over wireless debugging. Pure but for [WatchUpdater], so it is
 * JVM-unit-tested. */
object SelfUpdate {
    const val OFFERED = "/api/owner-devices/app/watch"
    const val APK = "/api/owner-devices/app/jbrain-watch.apk"

    /** [OFFERED] with the version this watch runs, which the box shows in Ops → Updates. */
    fun offeredPath(installed: Int) = "$OFFERED?have=$installed"

    /** Once a day is plenty: Ops → Update is the owner's, and rare. */
    const val EVERY_MS = 24 * 60 * 60_000L

    /** A watch build, for a watch, is never this large: a box that says so is not believed. */
    const val MAX_BYTES = 100L * 1024 * 1024

    /** [held]: the owner's Hold app updates on the box, which stops [quietly] but not a tap. */
    data class Offered(val version: Int, val size: Long, val held: Boolean = false)

    /** A clock set back counts as due, or the watch would wait for its old time to come round again. */
    fun due(lastMs: Long, nowMs: Long) = nowMs - lastMs !in 0 until EVERY_MS

    /** The box's answer to [OFFERED]: null for no build ("null") and for anything that does not read. */
    fun offered(status: Int, body: String): Offered? {
        if (status != 200) return null
        return runCatching {
            val o = JSONObject(body)
            Offered(o.getInt("version"), o.getLong("size"), o.optBoolean("held", false)).takeIf { it.version > 0 && it.size in 1..MAX_BYTES }
        }.getOrNull()
    }

    /** A check that need not be made again for a day: the box answered, with nothing new. */
    fun settled(status: Int, next: Shown) = status == 200 && next == Shown.None

    /** What the watch can do about the build on offer. */
    fun next(offered: Offered?, installed: Int, canInstall: Boolean): Shown = when {
        offered == null || offered.version <= installed -> Shown.None
        canInstall -> Shown.Ready(offered)
        else -> Shown.FromPhone(offered.version)
    }

    /** Whether the charger's check ([UpdateJob]) installs [next] by itself: never mid-talk, since
     * the install ends the app, and never while the owner holds updates. */
    fun quietly(next: Shown, talking: Boolean): Boolean = next is Shown.Ready && !next.offered.held && !talking

    fun request(): ByteArray =
        "GET $APK HTTP/1.1\r\nHost: $OWNER_HOST\r\nAccept: application/vnd.android.package-archive\r\nConnection: close\r\n\r\n".toByteArray()

    sealed interface Shown {
        data object None : Shown
        data class Ready(val offered: Offered) : Shown
        data class FromPhone(val version: Int) : Shown
        data object Getting : Shown
        data object Failed : Shown
    }

    private val state = MutableStateFlow<Shown>(Shown.None)
    val shown: StateFlow<Shown> = state

    fun show(next: Shown) {
        state.value = next
    }

    /** What the talk screen says of it, if anything, and whether a tap on it installs. */
    fun line(s: Shown): Pair<String, Boolean>? = when (s) {
        Shown.None -> null
        is Shown.Ready -> "Update ready · tap to install" to true
        is Shown.FromPhone -> "New version on your box. Update it from the phone: Settings → Devices → Update the watch." to false
        Shown.Getting -> "Getting the update…" to false
        Shown.Failed -> "The update didn't install. Tap to try again." to true
    }
}
