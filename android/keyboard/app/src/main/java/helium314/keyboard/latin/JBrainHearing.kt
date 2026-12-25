// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle

/** Where voice typing's words are heard, the box or the phone itself, which the JBrain app keeps
 * (its `dictate/HearingChoice.kt`, answering only this keyboard's signer). Asked afresh each time:
 * the JBrain app's setup screen changes it too. */
object JBrainHearing {
    // A settings row, not a stored preference: the choice is the JBrain app's.
    const val KEY = "jbrain_hearing"
    private val CHOICE: Uri = Uri.parse("content://com.jbrain.app.hearing")

    class State(
        val ready: Boolean,
        val onPhone: Boolean,
        val broken: Boolean,
        val size: Long,
        val kept: Long?,
        val last: Pair<Long, Long>?,
    )

    fun get(context: Context) = call(context, "get")
    fun choose(context: Context, onPhone: Boolean) = call(context, "choose", if (onPhone) "phone" else "box")
    /** The JBrain app's keyboard setup screen, where the model is downloaded: a long download
     * needs that app in the foreground to keep running. False without the app. */
    fun openSetup(context: Context): Boolean = runCatching {
        // From the settings screen's own task, so Back returns to it.
        context.startActivity(Intent().setClassName("com.jbrain.app", "com.jbrain.app.dictate.KeyboardActivity"))
    }.recoverCatching {
        // Not granted the setup screen's permission (the JBrain app installed after this keyboard):
        // the app itself, whose Device settings open the same screen.
        context.startActivity(context.packageManager.getLaunchIntentForPackage("com.jbrain.app")!!)
    }.isSuccess

    /** Null without the JBrain app (or one that refuses): the box hears, as it always has. */
    private fun call(context: Context, method: String, arg: String? = null): State? = runCatching {
        context.contentResolver.call(CHOICE, method, arg, null)?.let(::state)
    }.getOrNull()

    private fun state(b: Bundle) = State(
        ready = b.getBoolean("ready"),
        onPhone = b.getBoolean("on_phone"),
        broken = b.getBoolean("broken"),
        size = b.getLong("size"),
        kept = b.getLong("kept", -1).takeIf { it >= 0 },
        last = if (b.containsKey("said_ms")) b.getLong("said_ms") to b.getLong("took_ms") else null,
    )
}
