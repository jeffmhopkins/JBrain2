package com.jbrain.app.watch

import android.content.Context
import com.google.android.gms.tasks.Tasks
import com.google.android.gms.wearable.Wearable
import com.jbrain.app.BuildConfig
import com.jbrain.boxlink.PairTalk
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** Tells the watch app a new build is in, so it fetches its own from the box at once. The box
 * publishes both apps together, and the phone updates itself first: before this, the watch kept
 * the old build until its own daily look, and Jeff had to update it by hand. Sent at a new
 * version's first start, and again every few hours until a watch took it. */
object WatchNudge {
    private const val PREFS = "watch_nudge"
    private const val SENT_VERSION = "version"
    private const val SENT_AT = "at"
    private const val SEND_S = 15L

    /** A watch away from the phone when the build came is told when it is back, not much later. */
    const val AGAIN_MS = 6 * 60 * 60_000L

    fun due(sentVersion: Int, sentAtMs: Long, version: Int, nowMs: Long): Boolean =
        sentVersion != version || nowMs - sentAtMs !in 0 until AGAIN_MS

    fun onStart(context: Context) {
        val app = context.applicationContext
        val prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val now = System.currentTimeMillis()
        if (!due(prefs.getInt(SENT_VERSION, 0), prefs.getLong(SENT_AT, 0), BuildConfig.VERSION_CODE, now)) return
        thread(name = "watch-nudge") {
            runCatching {
                val nodes = Tasks.await(Wearable.getNodeClient(app).connectedNodes, SEND_S, TimeUnit.SECONDS)
                var told = false
                for (node in nodes) {
                    runCatching {
                        Tasks.await(Wearable.getMessageClient(app).sendMessage(node.id, PairTalk.UPDATE, ByteArray(0)), SEND_S, TimeUnit.SECONDS)
                        told = true
                    }
                }
                if (told) prefs.edit().putInt(SENT_VERSION, BuildConfig.VERSION_CODE).putLong(SENT_AT, now).apply()
            }
        }
    }
}
