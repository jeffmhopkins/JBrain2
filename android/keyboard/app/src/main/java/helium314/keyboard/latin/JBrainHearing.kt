// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.content.Context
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
        val failed: String?,
        val last: Pair<Long, Long>?,
    )

    fun get(context: Context) = call(context, "get")
    fun choose(context: Context, onPhone: Boolean) = call(context, "choose", if (onPhone) "phone" else "box")
    fun download(context: Context) = call(context, "download")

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
        failed = b.getString("failed"),
        last = if (b.containsKey("said_ms")) b.getLong("said_ms") to b.getLong("took_ms") else null,
    )
}
