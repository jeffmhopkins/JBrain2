package com.jbrain.app.assist

import android.app.Activity
import android.content.Intent
import android.os.Bundle

/** "Ask JBrain" in other apps' text-selection menus (Android's PROCESS_TEXT): hands the selected
 * text to the power button's sheet as a quote, and opens the sheet over the app. Draws nothing
 * itself. Nothing is sent until the owner asks. */
class AskText : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val text = intent.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT)
        val open = AssistQuote.onPicked
        if (!text.isNullOrBlank() && open != null) {
            // Picked in the open sheet itself: its conversation stays, and the quote joins it.
            AssistQuote.pick(text, from())
            open()
        } else if (!text.isNullOrBlank()) {
            // A new sheet, so neither the last hold's screenshot nor its quote come along.
            AssistShot.clear()
            AssistQuote.pick(text, from())
            startActivity(
                Intent(this, AssistActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK),
            )
        }
        finish()
        @Suppress("DEPRECATION")
        overridePendingTransition(0, 0)
    }

    // The app the text came from, by its own name ("Chrome"), for the quote's "from" line.
    private fun from(): String {
        val pkg = referrer?.takeIf { it.scheme == "android-app" }?.host ?: callingPackage ?: return ""
        return try {
            packageManager.getApplicationLabel(packageManager.getApplicationInfo(pkg, 0)).toString()
        } catch (_: Exception) {
            ""
        }
    }
}
