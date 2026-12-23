package com.jbrain.app.watch

import com.flyfishxu.kadb.Kadb

/** The phone's half of pairing a watch, for Add a watch (docs/plans/WATCH_APP_PLAN.md wave 3): over
 * a connected wireless-debugging link, the QR's contents go to the watch app's private files and the
 * app opens on its Join screen. Not yet called: the walkthrough that will call it is wave 3. */
object WatchHandOver {
    fun handOver(watch: Kadb, qrText: String) {
        // On the stream's input, so the one-time code is never in the watch's process list.
        watch.open("exec:${WatchLink.HAND_OVER}").use { line ->
            line.sink.write(qrText.toByteArray())
            line.sink.flush()
        }
        watch.shell(WatchLink.OPEN_WATCH_APP)
    }
}
