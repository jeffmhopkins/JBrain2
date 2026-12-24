package com.jbrain.app.watch

import com.jbrain.app.watch.AddWatch.Fix

/** The raw watch steps ([WatchWork] does them), apart from Android so [WatchBridge] is
 * JVM-unit-tested against a fake. */
interface WatchSteps {
    sealed interface Outcome<out T> {
        data class Ok<T>(val value: T) : Outcome<T>

        /** [detail] is the watch's own words, for the fixes that show them. */
        data class Failed(val fix: Fix, val detail: String = "") : Outcome<Nothing>
    }

    /** How far an install has come: getting the build from the box, then putting it on the watch. */
    fun interface Progress {
        fun at(putting: Boolean, percent: Int)
    }

    fun look()
    fun stop()
    fun hasLocalNetwork(): Boolean
    fun wireless(typed: WatchLink.Endpoint?, pinned: String?): Outcome<String?>
    fun connect(typed: WatchLink.Endpoint?, pinned: String?): WatchLink.Endpoint?
    fun notFound(typed: WatchLink.Endpoint?, pinned: String?): Fix
    fun pair(code: String, typed: WatchLink.Endpoint?): Outcome<String>
    fun install(at: WatchLink.Endpoint, adding: Boolean, progress: Progress): Outcome<Boolean>
    fun handOver(at: WatchLink.Endpoint, qr: String): Outcome<Unit>
}
