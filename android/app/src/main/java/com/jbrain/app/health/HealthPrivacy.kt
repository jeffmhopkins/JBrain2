package com.jbrain.app.health

import android.app.Activity
import android.os.Bundle
import android.widget.ScrollView
import android.widget.TextView
import com.jbrain.app.R

/** What Health Connect shows when the owner asks why the app wants calories burned, and from its
 * app permissions page: Android lists no health permission for an app without this screen. */
class HealthPrivacy : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = (24 * resources.displayMetrics.density).toInt()
        val text = TextView(this).apply {
            setText(R.string.health_privacy_text)
            textSize = 16f
            setPadding(pad, pad, pad, pad)
        }
        setTitle(R.string.health_privacy_title)
        setContentView(ScrollView(this).apply { addView(text) })
    }
}
