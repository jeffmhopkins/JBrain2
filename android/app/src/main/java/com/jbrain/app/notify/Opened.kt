package com.jbrain.app.notify

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import com.jbrain.app.MainActivity
import com.jbrain.app.alarms.RingActivity
import com.jbrain.app.alarms.RingService

/** Where every tap of the app's own lands: a notification, the status bar's next alarm. Not
 * exported, so only this app's PendingIntents reach it; it hands the target to [MainActivity]
 * in memory, where another app's intent can't put one (MainActivity is the launcher, exported). */
class Opened : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val target = intent?.takeIf { it.action == Channels.ACTION_OPEN }?.getStringExtra(Channels.EXTRA_OPEN)
        if (RingService.current != null && target == Tapped.ALARMS) {
            // Ringing with its note blocked: the status bar's alarm is the way to the ring screen.
            startActivity(Intent(this, RingActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } else {
            Tapped.hold(target)
            startActivity(
                Intent(this, MainActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            )
        }
        finish()
    }
}
