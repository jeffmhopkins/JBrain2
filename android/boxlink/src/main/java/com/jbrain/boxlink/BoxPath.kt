package com.jbrain.boxlink

import java.io.IOException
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
 * is looked for once on each network, and connections wait for that only a moment. Those that went
 * through the tunnel are ended once the box is found at home, each when it has gone quiet, for
 * whoever holds them to dial again. */
class BoxPath(
    private val home: HomePath,
    private val away: () -> (() -> Pipe)?,
    private val lan: () -> Lan?,
    private val proof: (Socket) -> Proof,
    private val headStartMs: Long = HEAD_START_MS,
    private val againMs: Long = AGAIN_MS,
    private val quietMs: Long = QUIET_MS,
    private val now: () -> Long = { System.nanoTime() / 1_000_000 },
) {
    private class Search(val began: Long, val waitMs: Long, val last: Boolean = false) {
        val done = CompletableFuture<HomePath.Found?>()
        val found: HomePath.Found? get() = done.getNow(null)
    }

    private val workers: ExecutorService =
        Executors.newCachedThreadPool { Thread(it, "box-path").apply { isDaemon = true } }
    private var search: Search? = null
    private val pipes = mutableSetOf<Pipe>()
    private var movingHome = false

    /** The box's public address turned this phone away, the last time it was asked. */
    @Volatile var refused = false
        private set

    /** The phone is on another network, or the box has said where it is: look again. */
    @Synchronized
    fun reset() {
        search = null
        refused = false
        // What is open dials nothing by itself, so nothing else would begin the search for it.
        if (pipes.any { it.open }) lan()?.let(::look)
    }

    /** Which road [socket], one this dialed, took: for the app's trail. */
    @Synchronized
    fun road(socket: Socket): String = if (pipes.any { it.socket === socket }) "tunnel" else "home"

    /** [page] is for the WebView, which may reach a box that the phone's own TLS is too old for: it
     * alone tries a machine that only might be the box. */
    fun dial(page: Boolean = false): Socket {
        val tunnel = away() ?: return home.dial(lan() ?: Lan.DEFAULT)
        val near = lan() ?: return through(tunnel)
        val looking = look(near)
        wait(looking, looking.began + looking.waitMs - now())?.takeIf { it.sure || page }?.let { found ->
            try {
                return home.dial(near, found.at)
            } catch (_: IOException) {
                // It was there and has gone: look anew next time.
                synchronized(this) { if (search === looking) search = null }
            }
        }
        return try {
            through(tunnel)
        } catch (e: IOException) {
            // No internet, say. The box may still be slow to find.
            try {
                home.dial(near)
            } catch (_: IOException) {
                throw e
            }
        }
    }

    private fun through(tunnel: () -> Pipe): Socket {
        val pipe = try {
            tunnel()
        } catch (e: Tunnel.Refused) {
            refused = true
            throw e
        }
        refused = false
        synchronized(this) {
            pipes.removeAll { !it.open }
            pipes += pipe
        }
        // The box may have turned up while this was being dialed.
        moveHome()
        return pipe.socket
    }

    private fun wait(looking: Search, ms: Long): HomePath.Found? = try {
        looking.done.get(ms.coerceAtLeast(0), TimeUnit.MILLISECONDS)
    } catch (_: TimeoutException) {
        null
    }

    /** The far end of [box] hung up on the page's handshake. If it had never quite proved itself, it
     * is a stranger, and stays one for as long as the phone is on this network. */
    @Synchronized
    fun hungUp(box: Socket) {
        val found = search?.found ?: return
        if (!found.sure && found.at == box.inetAddress) {
            search = Search(now(), 0, last = true).also { it.done.complete(null) }
        }
    }

    /** The search on this network, begun now if there is none or the last one came to nothing a while
     * ago. That second kind keeps nobody waiting: the box wasn't here before. */
    @Synchronized
    private fun look(near: Lan): Search {
        val before = search
        val stale = before != null && !before.last && before.done.isDone && before.found == null &&
            now() - before.began > againMs
        if (before != null && !stale) return before
        return Search(now(), if (before == null) headStartMs else 0).also { new ->
            search = new
            workers.execute {
                new.done.complete(runCatching { home.search(near, workers, proof) }.getOrNull())
                moveHome()
            }
        }
    }

    /** Ends each open pipe once it is quiet, for as long as the box is known to be at home. A page that
     * keeps asking is never quiet for long, so after a while a shorter pause will do; an upload has
     * none. Waiting on a slow answer looks quiet too, and that answer is lost, this once. */
    private fun moveHome() {
        synchronized(this) {
            if (movingHome || search?.found?.sure != true || pipes.isEmpty()) return
            movingHome = true
        }
        workers.execute {
            val began = System.nanoTime()
            while (true) {
                val left = synchronized(this) {
                    pipes.removeAll { !it.open }
                    pipes.toList().takeIf { it.isNotEmpty() && search?.found?.sure == true }
                        .also { if (it == null) movingHome = false }
                } ?: break
                val late = (System.nanoTime() - began) / 1_000_000 > 5 * quietMs
                val pause = if (late) quietMs / 6 else quietMs
                left.filter { it.quietMs() > pause }.forEach(Pipe::close)
                Thread.sleep(quietMs / 24)
            }
        }
    }

    private companion object {
        /** Longer than the box takes to answer at home, shorter than a person notices away. */
        const val HEAD_START_MS = 1_200L
        const val AGAIN_MS = 60_000L

        /** Under the time between the box's own keepalives on a stream, or none would ever move. */
        const val QUIET_MS = 6_000L
    }
}
