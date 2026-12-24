package com.jbrain.app.watch

import com.flyfishxu.kadb.Kadb

/** The phone's half of pairing a watch, for Add a watch (docs/plans/WATCH_APP_PLAN.md wave 3): over
 * a connected wireless-debugging link, the QR's contents go to the watch app's private files and the
 * app opens on its Join screen. [AddWatchActivity]'s Send the code calls it. */
object WatchHandOver {
    /** [address] is the box's own IPv4 address at home, as this phone has it: the watch joins there,
     * since by name it may go over IPv6, which the box sees only as its container's gateway and so
     * refuses a handed-over code from (owner, 2026-12-24). Not in the QR, which the box signs whole. */
    fun handOver(watch: Kadb, qrText: String, address: String?) {
        // First, so the watch never opens on a code without it; written empty when unknown, so an
        // older hand-over's address never rides along with this code.
        write(watch, WatchLink.HAND_OVER_ADDRESS, address.orEmpty())
        write(watch, WatchLink.HAND_OVER, qrText)
        watch.shell(WatchLink.OPEN_WATCH_APP)
    }

    private fun write(watch: Kadb, command: String, text: String) {
        // On the command's input, so the one-time code is never in the watch's process list. Shell
        // v2, not `exec:`: `content write` copies its input until end of file, and only v2 can say
        // "end of input" and then hear the exit. Over `exec:` the stream had to close to end the
        // input, which took the command down before it had started reading, so the watch opened
        // with no code (owner, 2026-12-24).
        val answer = watch.openShell(command).use { line ->
            line.write(text.toByteArray())
            line.closeStdin()
            line.readAll()
        }
        if (answer.exitCode != 0 || answer.errorOutput.isNotBlank()) {
            throw Refused(why(answer.errorOutput.ifBlank { answer.output }, answer.exitCode))
        }
    }

    /** `content` prints "Error while accessing provider" and then the exception; the exception's line
     * says why, and fits on the screen. */
    fun why(said: String, exit: Int): String {
        val lines = said.lineSequence().map { it.trim() }.filter { it.isNotEmpty() }.toList()
        return (lines.firstOrNull { "Exception" in it } ?: lines.firstOrNull() ?: "exit $exit").take(200)
    }

    /** The watch would not take the code: `content write`'s own words. */
    class Refused(message: String) : Exception(message)
}
