package com.jbrain.app.alarms

import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import android.app.KeyguardManager
import android.content.Intent
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.UserManager
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.view.ViewCompat
import com.jbrain.app.MainActivity
import com.jbrain.app.R
import com.jbrain.app.notify.Tapped
import java.text.DateFormat
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** The ring screen, over the lock screen (docs/mocks/phone-alarms/ring-b-slide, the owner's
 * pick): the time large and set left, the label, jerv's Open chat when jerv set it, a
 * full-width Snooze, and Stop as a slide, so a pocket or a sleepy tap can't end it. */
class RingActivity : ComponentActivity() {
    private val main = Handler(Looper.getMainLooper())
    private lateinit var status: TextView
    private lateinit var big: TextView
    private var shown: RingService.Ringing? = null
    private val tick = object : Runnable {
        override fun run() = update().also { main.postDelayed(this, 1_000) }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        val ringing = RingService.current ?: return finish()
        shown = ringing
        setContentView(screen(ringing))
        // Back would leave it ringing behind the lock screen; only Snooze or the slide end it.
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() = Unit
        })
    }

    override fun onResume() {
        super.onResume()
        main.post(tick)
    }

    override fun onPause() {
        main.removeCallbacks(tick)
        super.onPause()
    }


    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        follow()
    }

    /** One screen for every ring in turn: the next one queued arrives here, not as a new one. */
    private fun follow() {
        val now = RingService.current ?: return finish()
        if (now != shown) {
            shown = now
            setContentView(screen(now))
        }
    }

    private fun update() {
        follow()
        val ringing = shown ?: return
        val alarm = Alarms.of(this).book.get(ringing.id)
        val gone = (System.currentTimeMillis() - ringing.since) / 1000
        // A timer counts from when it ended, which a late ring (the phone was off) is past.
        val over = maxOf(0L, (System.currentTimeMillis() - ringing.at) / 1000)
        if (alarm?.timer == true) big.text = "+%d:%02d".format(over / 60, over % 60)
        status.text = getString(R.string.ringing_status, "%d:%02d".format(gone / 60, gone % 60), RingService.RING_FOR.toMinutes())
    }

    private fun screen(ringing: RingService.Ringing): View {
        val alarm = Alarms.of(this).book.get(ringing.id)
        val timer = alarm?.timer == true
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(getColor(R.color.bg))
            setPadding(dp(28), dp(72), dp(28), dp(28))
        }
        val kind = if (timer) getString(R.string.timer_for, (alarm?.durationS ?: 0) / 60) else getString(R.string.alarm)
        root.addView(text(kind, 15f, R.color.text_2))
        big = text("", 96f, if (timer) R.color.amber else R.color.text).apply {
            typeface = if (timer) Typeface.MONOSPACE else Typeface.create("sans-serif-light", Typeface.NORMAL)
            includeFontPadding = false
        }
        if (!timer) {
            val at = Date(ringing.at)
            big.text = DateFormat.getTimeInstance(DateFormat.SHORT).format(at)
        }
        root.addView(big, below(8))
        val day = if (timer) getString(R.string.times_up) else SimpleDateFormat("EEEE, MMMM d", Locale.getDefault()).format(Date(ringing.at))
        root.addView(text(day, 16f, R.color.text_2), below(4))
        root.addView(text(alarm?.label?.ifEmpty { null } ?: getString(if (timer) R.string.timer else R.string.alarm), 30f, R.color.text), below(12))
        // Before the first unlock after a restart the app itself can't open: no chat to offer.
        val unlocked = getSystemService(UserManager::class.java).isUserUnlocked
        alarm?.sessionId?.takeIf { unlocked }?.let { session ->
            root.addView(
                text(getString(R.string.open_chat), 15f, R.color.steel).apply {
                    background = shape(R.color.steel_tint, 20)
                    setPadding(dp(14), dp(9), dp(14), dp(9))
                    setOnClickListener { openChat(session) }
                },
                LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { topMargin = dp(16) },
            )
        }
        root.addView(View(this), LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        root.addView(
            text(getString(R.string.snooze_for, alarm?.snoozeMin ?: 10), 18f, R.color.text).apply {
                gravity = Gravity.CENTER
                background = shape(R.color.surface_2, 16)
                setPadding(0, dp(20), 0, dp(20))
                setOnClickListener {
                    RingService.send(this@RingActivity, RingService.SNOOZE)
                    finish()
                }
            },
            below(0),
        )
        root.addView(slide(), LinearLayout.LayoutParams(MATCH_PARENT, dp(72)).apply { topMargin = dp(16) })
        status = text("", 13f, R.color.text_2).apply { gravity = Gravity.CENTER }
        root.addView(status, below(16))
        return root
    }

    /** The knob must travel nearly the whole track; let go short of it and it slides back. */
    private fun slide(): View {
        val track = FrameLayout(this).apply { background = shape(R.color.surface_2, 36) }
        track.addView(
            text(getString(R.string.slide_to_stop), 18f, R.color.steel).apply { gravity = Gravity.CENTER },
            FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT),
        )
        val knob = text("→", 24f, R.color.bg).apply {
            gravity = Gravity.CENTER
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(getColor(R.color.steel))
            }
            contentDescription = getString(R.string.slide_to_stop)
        }
        // TalkBack can't drag: give it Stop as an action of its own.
        ViewCompat.addAccessibilityAction(knob, getString(R.string.stop)) { _, _ ->
            RingService.send(this, RingService.STOP)
            finish()
            true
        }
        track.addView(knob, FrameLayout.LayoutParams(dp(64), dp(64), Gravity.CENTER_VERTICAL).apply { leftMargin = dp(4) })
        var grab = 0f
        knob.setOnTouchListener { v, e ->
            val room = (track.width - v.width - dp(8)).toFloat()
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> grab = e.rawX - v.translationX
                MotionEvent.ACTION_MOVE -> v.translationX = (e.rawX - grab).coerceIn(0f, room)
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    if (room > 0 && v.translationX >= room * DONE) {
                        RingService.send(this, RingService.STOP)
                        finish()
                    } else {
                        v.animate().translationX(0f).setDuration(200).start()
                    }
                }
            }
            true
        }
        return track
    }

    private fun openChat(session: String) {
        RingService.send(this, RingService.STOP)
        Tapped.hold("chat:$session")
        // The chat is behind the lock: open it once the owner unlocks, not before.
        getSystemService(KeyguardManager::class.java).requestDismissKeyguard(
            this,
            object : KeyguardManager.KeyguardDismissCallback() {
                override fun onDismissSucceeded() {
                    startActivity(Intent(this@RingActivity, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    finish()
                }

                override fun onDismissCancelled() = finish()

                override fun onDismissError() = finish()
            },
        )
    }

    private fun text(value: String, size: Float, color: Int) = TextView(this).apply {
        text = value
        textSize = size
        setTextColor(getColor(color))
    }

    private fun shape(fill: Int, radius: Int) = GradientDrawable().apply {
        setColor(getColor(fill))
        cornerRadius = dp(radius).toFloat()
    }

    private fun below(space: Int) = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(space) }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    private companion object {
        const val DONE = 0.9f
    }
}
