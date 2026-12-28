package com.jbrain.app.watch

/** Add a watch (docs/plans/WATCH_APP_PLAN.md W3, mock D in docs/mocks/watch-app/d-logo.html): one
 * step per screen, each checked where the phone can see it done, a plain fix when it fails, and
 * kept so the owner can leave and come back where it stopped. Also the way to update the watch over
 * wireless debugging when the watch may not install its own builds. Pure, so the whole walk is
 * JVM-unit-tested; [AddWatchActivity] does what each step asks and reports back here. */
object AddWatch {
    enum class Step { DEVELOPER, WIRELESS, PAIR, INSTALL, JOIN, WORDS, HELLO }

    enum class Mode(val steps: List<Step>) {
        ADD(Step.entries),
        // Pairing is once, so an update usually goes straight from wireless debugging to installing;
        // the pairing step is there for a watch that has forgotten this phone.
        UPDATE(listOf(Step.WIRELESS, Step.PAIR, Step.INSTALL)),
    }

    /** Why a step did not pass, each with its own plain fix on the screen. */
    enum class Fix {
        NOT_ON_WIFI, NO_LOCAL_NETWORK, WATCH_NOT_FOUND,
        BAD_CODE, PAIRING_NOT_FOUND, PAIR_FAILED,
        NOT_PAIRED, WATCH_UNREACHABLE, NO_BUILD, BOX_UNREACHABLE, INSTALL_FAILED, OTHER_SIGNER, OLD_APP,
        PHONE_WAITING, NO_CODE, NOT_JOINED, HANDOVER_REFUSED,
        NOT_WAITING, CONFIRM_FAILED,
        NOT_HEARD,
    }

    data class Walk(
        val mode: Mode = Mode.ADD,
        val at: Int = 0,
        val done: Boolean = false,
        val fix: Fix? = null,
        /** The step's own work is under way: its button waits. */
        val busy: Boolean = false,
        /** Opened again part of the way through. */
        val welcomeBack: Boolean = false,
        /** The watch that joined, from Device settings → Phones & watch's list. */
        val watchId: String? = null,
        /** Whether the watch holds the right to install its own builds, once it has been tried. */
        val selfUpdate: Boolean? = null,
        /** The watch's address on the Wi-Fi, as the pairing proved it ([WatchLink.connectTo]). */
        val host: String? = null,
    ) {
        val step: Step get() = mode.steps[at]
        val count: Int get() = mode.steps.size

        /** The step's own work is starting. */
        fun working() = copy(busy = true, fix = null)

        /** Joining is about to wipe the watch app for the new code: the watch it last joined is gone
         * from then, whether or not this join ends well. */
        fun wiped() = copy(watchId = null)

        /** The step passed: on to the next, or done after the last. */
        fun passed() = if (at + 1 >= count) copy(done = true, busy = false, fix = null, welcomeBack = false)
        else copy(at = at + 1, busy = false, fix = null, welcomeBack = false)

        fun failed(fix: Fix) = copy(busy = false, fix = fix, welcomeBack = false)

        /** Back one step; nothing done is undone, it is only shown again. */
        fun back() = when {
            done -> copy(done = false, at = count - 1, fix = null, welcomeBack = false)
            at > 0 -> copy(at = at - 1, busy = false, fix = null, welcomeBack = false)
            else -> this
        }

        /** The six digits paired this phone with the watch at [host]. */
        fun paired(host: String) = copy(host = host).passed()

        /** Wireless debugging found the watch, still knowing this phone: no pairing needed. */
        fun alreadyPaired(host: String): Walk {
            val install = mode.steps.indexOf(Step.INSTALL)
            return copy(at = install, busy = false, fix = null, welcomeBack = false, host = host)
        }

        /** The pairing code went out again: a new watch is to be found and its words checked. */
        fun joined(id: String) = copy(watchId = id).passed()

        fun installed(canUpdateItself: Boolean) = copy(selfUpdate = canUpdateItself).passed()

        /** The words to compare and the hello need the watch that joined; without it, join again. */
        fun checked(): Walk = when {
            !done && step in setOf(Step.WORDS, Step.HELLO) && watchId == null -> copy(at = mode.steps.indexOf(Step.JOIN))
            else -> this
        }

        /** An update that put the app on a watch this phone has no record of pairing with the box.
         * The record is the phone's own and can be lost (app data cleared), so the done screen only
         * offers [toPair], whose hand-over wipes the watch app, and says so. */
        val unpaired: Boolean get() = mode == Mode.UPDATE && done && watchId == null

        /** On from an update to the pairing code, the install already done: Wi-Fi, pairing and the
         * watch's address carry over. */
        fun toPair() = Walk(Mode.ADD, at = Mode.ADD.steps.indexOf(Step.JOIN), selfUpdate = selfUpdate, host = host)

        /** Update the watch, from wherever this walk is. */
        fun toUpdate() = Walk(Mode.UPDATE, selfUpdate = selfUpdate, watchId = watchId, host = host)

        /** A new watch, from the top. The address this phone paired with stays: wireless debugging's
         * pairing outlives the walk, and without the address the watch can't be asked whether it still
         * knows this phone, so it would be paired again for nothing (owner, 2026-12-24). Another watch
         * is only waited for a few seconds longer. */
        fun startOver() = Walk(host = host)

        /** The mock's bar of steps: done, this one, or still to come. */
        fun bar(): List<Bar> = List(count) { i ->
            when {
                done || i < at -> Bar.DONE
                i == at -> Bar.NOW
                else -> Bar.TO_DO
            }
        }
    }

    enum class Bar { DONE, NOW, TO_DO }

    /** What survives the app being closed: where the walk stopped and what it learned. Not a busy or
     * failed step, which is shown afresh. A record from a later or broken build starts a new walk. */
    fun save(walk: Walk): Map<String, String> = buildMap {
        put("mode", walk.mode.name)
        put("at", walk.at.toString())
        put("done", walk.done.toString())
        walk.watchId?.let { put("watch", it) }
        walk.selfUpdate?.let { put("self_update", it.toString()) }
        walk.host?.let { put("host", it) }
    }

    fun restore(saved: Map<String, String>): Walk {
        val mode = saved["mode"]?.let { name -> Mode.entries.firstOrNull { it.name == name } } ?: return Walk()
        val at = saved["at"]?.toIntOrNull()?.takeIf { it in mode.steps.indices } ?: return Walk()
        val done = saved["done"] == "true"
        val walk = Walk(
            mode = mode,
            at = at,
            done = done,
            watchId = saved["watch"]?.takeIf { WATCH_ID.matches(it) },
            selfUpdate = saved["self_update"]?.toBooleanStrictOrNull(),
            host = saved["host"]?.takeIf { HOST.matches(it) },
            welcomeBack = at > 0 && !done,
        )
        return walk.checked()
    }

    /** What the PWA's watch buttons open (Add a watch in Device settings, Update the watch in Ops). Update the watch always updates. Add a watch picks up
     * an add walk where it stopped, but never an update's or a finished one's, and keeps the watch it
     * last joined, so a later update does not take an enrolled watch for an unpaired one: reopening the last update's done screen
     * left a watch with the app and no pairing, and no way on but Add another (owner, 2026-12-24). */
    fun opened(saved: Walk, update: Boolean): Walk = when {
        update -> saved.toUpdate()
        // A finished walk too: the button says Add a watch, so it adds, not shows the last done screen.
        saved.mode == Mode.UPDATE || saved.done -> Walk(selfUpdate = saved.selfUpdate, host = saved.host, watchId = saved.watchId)
        else -> saved
    }

    /** The box's device ids are UUIDs; anything else in the record is not one. */
    private val WATCH_ID = Regex("[0-9a-fA-F-]{1,64}")

    /** An address as mDNS or the owner gives one: v4, v6 or a name. */
    private val HOST = Regex("[0-9A-Za-z.:%-]{1,253}")

    /** The watch has a build other than the one just put on it. */
    class WrongVersion(message: String) : Exception(message)

    /** Why the install did not pass, from what it threw. Only a link that failed is the watch out
     * of reach; the installer's own refusals (`INSTALL_FAILED_…`) come over a working one. */
    fun installFix(e: Throwable): Fix {
        val message = e.message.orEmpty()
        return when {
            WatchLink.otherSigner(message) -> Fix.OTHER_SIGNER
            // Left only when removing the old two-app build first did not take.
            "INSTALL_FAILED_CONFLICTING_PROVIDER" in message -> Fix.OLD_APP
            e is WrongVersion || "INSTALL_FAILED_" in message -> Fix.INSTALL_FAILED
            message.contains("auth", ignoreCase = true) -> Fix.NOT_PAIRED
            e is java.io.IOException -> Fix.WATCH_UNREACHABLE
            else -> Fix.INSTALL_FAILED
        }
    }

    /** How long Say hello keeps asking the box before it says the watch was not heard: the box
     * stamps a device's last word at most once a minute, so a watch that talked just before the
     * confirm shows as heard only at its next stamp, up to a minute on. */
    const val HELLO_MS = 90_000L
    const val HELLO_POLL_MS = 3_000L

    /** Asks [heard] until it says yes, the owner leaves the step ([asked] false), or [forMs] pass;
     * it always asks once, so a watch already heard passes at once. */
    fun waitForHello(
        forMs: Long,
        everyMs: Long,
        now: () -> Long,
        sleep: (Long) -> Unit,
        asked: () -> Boolean,
        heard: () -> Boolean,
    ): Boolean {
        val until = now() + forMs
        while (true) {
            if (heard()) return true
            if (!asked() || now() >= until) return false
            sleep(everyMs)
        }
    }

    /** Mock D's welcome back: "Steps 1–3 are still done." */
    fun welcome(at: Int): String = when (at) {
        0 -> ""
        1 -> "Welcome back. Step 1 is still done."
        else -> "Welcome back. Steps 1–$at are still done."
    }
}
