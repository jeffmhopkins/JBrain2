package com.jbrain.app.notify

import java.io.Closeable
import java.io.IOException

/** The phone's signed-in session with the box: minted from its certificate at
 * `POST /api/owner-devices/session`, kept in memory, minted again when the box says it lapsed.
 * Held by the app, so each new notification stream starts from the session the last one had. */
class BoxSession(
    private val link: BoxSend,
    /** The app's trail; each sign-in's answer goes in it. */
    private val log: (event: String, fields: Map<String, Any?>) -> Unit = { _, _ -> },
) {
    /** The box will not let this phone in: unconfirmed, removed, or no owner yet. */
    class Refused(val status: Int) : IOException("refused: $status")

    @Volatile private var cookie: String? = null

    fun cookie(held: (Closeable) -> Unit = {}): String = cookie ?: signIn(held)

    /** Unpaired: the next pairing signs in afresh. */
    fun clear() {
        cookie = null
    }

    /** The box said 401: the next [cookie] signs in again. */
    fun lapsed(seen: String) {
        if (cookie == seen) cookie = null
    }

    /** One small JSON call, signing in again once if the session had lapsed. */
    fun call(method: String, path: String, json: String? = null, readTimeoutMs: Int = BoxLink.READ_MS): Pair<Int, String> {
        repeat(2) {
            val session = cookie()
            val headers = buildMap {
                put("Cookie", session)
                put("Accept", "application/json")
                if (json != null) put("Content-Type", "application/json")
                if (json == null && method != "GET") put("Content-Length", "0")
            }
            link.send(method, path, headers, json?.toByteArray(), readTimeoutMs).use { answer ->
                if (answer.status == 401) {
                    lapsed(session)
                    return@repeat
                }
                return answer.status to answer.body.readNBytes(MAX_ANSWER).decodeToString()
            }
        }
        throw IOException("session refused twice")
    }

    /** A small binary upload (a dictated phrase), signing in again once if the session had lapsed. */
    fun post(path: String, contentType: String, body: ByteArray, readTimeoutMs: Int = BoxLink.READ_MS): Pair<Int, String> {
        repeat(2) {
            val session = cookie()
            val headers = mapOf("Cookie" to session, "Accept" to "application/json", "Content-Type" to contentType)
            link.send("POST", path, headers, body, readTimeoutMs).use { answer ->
                if (answer.status == 401) {
                    lapsed(session)
                    return@repeat
                }
                return answer.status to answer.body.readNBytes(MAX_ANSWER).decodeToString()
            }
        }
        throw IOException("session refused twice")
    }

    /** An upload sent as it is made (a phrase while it is still being said), on the session held
     * now. No second try: a lapsed session (401) is for the caller, who still has the whole body. */
    fun upload(link: BoxLink, path: String, contentType: String, readTimeoutMs: Int, held: (Closeable) -> Unit = {}): Pair<String, BoxLink.Upload> {
        val session = cookie(held)
        val headers = mapOf("Cookie" to session, "Accept" to "application/json", "Content-Type" to contentType)
        return session to link.upload(path, headers, readTimeoutMs, held)
    }

    /** A GET whose answer is read as it comes (the app's own update, megabytes long), signing in
     * again once if the session had lapsed. The caller closes it. */
    fun open(path: String, accept: String, readTimeoutMs: Int = BoxLink.READ_MS): BoxLink.Response {
        repeat(2) {
            val session = cookie()
            val answer = link.send("GET", path, mapOf("Cookie" to session, "Accept" to accept), readTimeoutMs = readTimeoutMs)
            if (answer.status != 401) return answer
            answer.close()
            lapsed(session)
        }
        throw IOException("session refused twice")
    }

    private fun signIn(held: (Closeable) -> Unit): String {
        link.send("POST", PATH, mapOf("Content-Length" to "0"), held = held).use { answer ->
            runCatching { log("session.mint", mapOf("status" to answer.status)) }
            if (answer.status in REFUSALS) throw Refused(answer.status)
            if (answer.status != 204) throw IOException("session answered ${answer.status}")
            val pairs = answer.header("set-cookie").map { it.substringBefore(';').trim() }.filter { '=' in it }
            if (pairs.isEmpty()) throw IOException("no session")
            return pairs.joinToString("; ").also { cookie = it }
        }
    }

    companion object {
        const val PATH = "/api/owner-devices/session"

        /** What the box says to a phone it won't let in; anything else is worth trying again. */
        val REFUSALS = setOf(401, 403, 409)
        private const val MAX_ANSWER = 512 * 1024
    }
}
