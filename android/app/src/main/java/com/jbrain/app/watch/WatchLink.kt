package com.jbrain.app.watch

/** What the phone says to the watch over Wear OS's wireless debugging (docs/plans/WATCH_APP_PLAN.md
 * W3): where it is, the code it shows, and the few commands that install the watch app, grant it its
 * own updates and hand it the pairing code. Pure, so it is JVM-unit-tested; [AddWatchActivity] does
 * the talking. */
object WatchLink {
    /** The watch app (android/watch), as the box signs it. */
    /** The watch app shares the phone app's id so the two can talk over the watch's Bluetooth link
     * (`watch/AutoPair.kt`); its code keeps the `com.jbrain.watch` namespace. */
    const val PACKAGE = "com.jbrain.app"

    /** The watch app's id before it took the phone's (2026-12-24): taken off the watch once the new
     * one is on, so two JBrain apps are never left side by side. */
    const val OLD_PACKAGE = "com.jbrain.watch"
    const val REMOVE_OLD = "pm uninstall $OLD_PACKAGE"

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

    /** Where to connect, of the wireless-debugging connect services seen on the Wi-Fi ([found], by
     * host). Any device can advertise one and accept any key, and the pairing code goes where this
     * points, so: the address the owner typed, else the host the six-digit pairing just proved is the
     * watch ([paired]); never a service merely seen. Kadb 2.1.1 trusts every TLS peer and keeps the
     * connection's certificate to itself, so the host is all there is to pin. */
    fun connectTo(typed: Endpoint?, paired: String?, found: Map<String, Endpoint>): Endpoint? =
        typed ?: paired?.let { found[it] }

    /** The six digits the watch shows under Pair new device. */
    fun validCode(code: String) = code.trim().matches(Regex("\\d{6}"))

    /** The one right the watch app needs to install its own builds; Wear OS hides the switch. */
    const val GRANT_INSTALL = "appops set $PACKAGE REQUEST_INSTALL_PACKAGES allow"
    const val ASK_INSTALL = "appops get $PACKAGE REQUEST_INSTALL_PACKAGES"

    /** `appops get`'s answer: `REQUEST_INSTALL_PACKAGES: allow` once granted. */
    fun granted(answer: String) =
        answer.lineSequence().any { it.trim().startsWith("REQUEST_INSTALL_PACKAGES:") && it.substringAfter(':').trim().startsWith("allow") }

    const val ASK_VERSION = "dumpsys package $PACKAGE"

    /** The installed app's file size: with the version, how the install step tells the box's own build
     * (same version, same size) from one signed elsewhere, which is never skipped. */
    const val ASK_SIZE = "stat -c %s \"$(pm path $PACKAGE | head -n 1 | cut -d: -f2)\""

    fun size(answer: String): Long? = answer.trim().toLongOrNull()

    /** The installed version, from `dumpsys package`; null when it is not installed. */
    fun version(answer: String): Int? =
        Regex("versionCode=(\\d+)").find(answer)?.groupValues?.get(1)?.toIntOrNull()

    /** The watch has it, signed by another key (a hand-made build): only an uninstall lets ours in. */
    fun otherSigner(message: String?) =
        message != null && ("INSTALL_FAILED_UPDATE_INCOMPATIBLE" in message || "signatures do not match" in message)

    /** Hands the watch app the pairing QR's contents (`qr_text` from `/enroll/show`): run over
     * shell v2 with the contents on its standard input, never on the command line, they land
     * in a file only the watch app can read (its `HandoverDrop`). */
    const val HAND_OVER = "content write --uri content://com.jbrain.watch.handover/qr"
    const val HAND_OVER_ADDRESS = "content write --uri content://com.jbrain.watch.handover/address"
    /** A watch added again keeps its old pairing through an install over itself; wiped first, it
     * joins with the new code instead of opening on the old box key's talk screen. It also takes the
     * Keystore key, so the old pairing is spent on the watch as well as replaced on the box. */
    const val CLEAR = "pm clear $PACKAGE"

    /** Wear OS says `watch` among its characteristics: asked before anything that wipes or removes
     * an app, so a device that merely answered on the Wi-Fi is never treated as the watch. */
    const val ASK_KIND = "getprop ro.build.characteristics"

    fun isWatch(answer: String) = answer.trim().split(',').any { it.trim() == "watch" }

    const val OPEN_WATCH_APP = "am start -n $PACKAGE/com.jbrain.watch.MainActivity"
}
