package com.jbrain.app.watch

/** What the phone says to the watch over Wear OS's wireless debugging (docs/plans/WATCH_APP_PLAN.md,
 * wave 0): where it is, the code it shows, and the few commands that install the watch test build
 * and read back what it found. Pure, so it is JVM-unit-tested; [WatchSetupActivity] does the talking. */
object WatchLink {
    /** The watch test build the phone carries in its assets (android/watch-spike). */
    const val PACKAGE = "com.jbrain.watchspike"
    const val ASSET = "watch/watch-spike.apk"

    /** Wireless debugging's two services: one to pair once, one to connect after. */
    const val PAIRING_SERVICE = "_adb-tls-pairing._tcp"
    const val CONNECT_SERVICE = "_adb-tls-connect._tcp"

    data class Endpoint(val host: String, val port: Int) {
        override fun toString() = if (':' in host) "[$host]:$port" else "$host:$port"
    }

    /** `192.168.1.20:37155` or `[fe80::1]:5555`, as the watch prints it; null for anything else. */
    fun parse(text: String): Endpoint? {
        val t = text.trim()
        val (host, port) = if (t.startsWith("[")) {
            val end = t.indexOf("]:").takeIf { it > 0 } ?: return null
            t.substring(1, end) to t.substring(end + 2)
        } else {
            val at = t.lastIndexOf(':').takeIf { it > 0 && t.indexOf(':') == it } ?: return null
            t.substring(0, at) to t.substring(at + 1)
        }
        val p = port.toIntOrNull()?.takeIf { it in 1..65535 } ?: return null
        if (host.isBlank() || host.any { it.isWhitespace() || it == '/' }) return null
        return Endpoint(host, p)
    }

    /** The six digits the watch shows under Pair new device. */
    fun validCode(code: String) = code.trim().matches(Regex("\\d{6}"))

    /** The one right the watch app needs to install its own builds; Wear OS hides the switch. */
    const val GRANT_INSTALL = "appops set $PACKAGE REQUEST_INSTALL_PACKAGES allow"
    const val OPEN = "am start -n $PACKAGE/.MainActivity"

    /** A debug build lets the shell read its files, which is how the answers come back. */
    const val READ_RESULTS = "run-as $PACKAGE cat files/results.txt"

    /** The watch app (android/watch), which pairs itself with a code the phone hands it. */
    const val WATCH_PACKAGE = "com.jbrain.watch"

    /** Hands the watch app the pairing QR's contents (`qr_text` from `/enroll/show`): run as an
     * `exec:` service with the contents on its standard input, never on the command line, they land
     * in a file only the watch app can read (its `HandoverDrop`). For Add a watch (wave 3). */
    const val HAND_OVER = "content write --uri content://$WATCH_PACKAGE.handover/qr"
    const val OPEN_WATCH_APP = "am start -n $WATCH_PACKAGE/.MainActivity"

    // The watch side is not authenticated on connect, so whatever answers is held to the watch's own cap.
    private const val MAX_VALUE = 200

    /** The results file's `key=value` lines; anything else is dropped. */
    fun results(text: String): Map<String, String> =
        text.lineSequence().mapNotNull { line ->
            line.indexOf('=').takeIf { it > 0 }?.let { line.substring(0, it).trim() to line.substring(it + 1).trim().take(MAX_VALUE) }
        }.filter { (k, _) -> k.matches(Regex("[a-z_]{1,32}")) }.toMap()
}
