package com.jbrain.app

import java.io.IOException
import java.net.InetAddress
import java.net.Socket
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/** The road to the box, chosen for each connection: straight there on the home network whenever the
 * box is on it, and otherwise through the [away] tunnel. Whichever it is, the caller's own TLS ends at
 * the box.
 *
 * [lan] is the network the box could be on, or null when the phone is on mobile data alone. The box
 * is looked for once on each network, and connections wait for that only a moment. When it turns up
 * after some of them went through the tunnel, [found] is told, to bring them home. */
class BoxPath(
    private val home: HomePath,
    private val away: () -> (() -> Socket)?,
    private val lan: () -> Lan?,
    private val proves: (Socket) -> Boolean,
    private val found: () -> Unit = {},
    private val headStartMs: Long = HEAD_START_MS,
    private val againMs: Long = AGAIN_MS,
    private val now: () -> Long = { System.nanoTime() / 1_000_000 },
) {
    private class Search(val began: Long, val waitMs: Long) {
        val at = CompletableFuture<InetAddress?>()
    }

    private val workers: ExecutorService =
        Executors.newCachedThreadPool { Thread(it, "box-path").apply { isDaemon = true } }
    private var search: Search? = null
    private var tunneled = false

    /** The phone is on another network, or the box has said where it is: look again. */
    @Synchronized
    fun reset() {
        search = null
    }

    fun dial(): Socket {
        val tunnel = away() ?: return home.dial(lan() ?: Lan.DEFAULT)
        val near = lan() ?: return tunnel()
        val looking = look(near)
        // Asked again under the lock, which a search ends under: whoever goes through the tunnel is
        // either told where the box is or counted among those to bring home.
        val at = wait(looking, looking.began + looking.waitMs - now())
            ?: synchronized(this) { looking.at.getNow(null).also { if (it == null) tunneled = true } }
        if (at != null) {
            try {
                return home.dial(near, at)
            } catch (_: IOException) {
                // It was there and has gone: look anew next time.
                forget(looking)
                synchronized(this) { tunneled = true }
            }
        }
        return try {
            tunnel()
        } catch (e: IOException) {
            // No internet, say. The box may still be slow to find, or unable to prove itself to a
            // phone whose own TLS is too old, though not to its WebView.
            try {
                home.dial(near)
            } catch (_: IOException) {
                throw e
            }
        }
    }

    private fun wait(looking: Search, ms: Long): InetAddress? = try {
        looking.at.get(ms.coerceAtLeast(0), TimeUnit.MILLISECONDS)
    } catch (_: TimeoutException) {
        null
    }

    @Synchronized
    private fun forget(old: Search) {
        if (search === old) search = null
    }

    /** The search on this network, begun now if there is none or the last one came to nothing a while
     * ago. That second kind keeps nobody waiting: the box wasn't here before. */
    @Synchronized
    private fun look(near: Lan): Search {
        val last = search
        val stale = last != null && last.at.isDone && last.at.get() == null && now() - last.began > againMs
        if (last != null && !stale) return last
        return Search(now(), if (last == null) headStartMs else 0).also { new ->
            search = new
            workers.execute {
                val at = runCatching { home.search(near, workers, proves) }.getOrNull()
                val bringHome = synchronized(this) {
                    new.at.complete(at)
                    (at != null && search === new && tunneled).also { if (it) tunneled = false }
                }
                if (bringHome) found()
            }
        }
    }

    private companion object {
        /** Longer than the box takes to answer at home, shorter than a person notices away. */
        const val HEAD_START_MS = 1_200L
        const val AGAIN_MS = 60_000L
    }
}
