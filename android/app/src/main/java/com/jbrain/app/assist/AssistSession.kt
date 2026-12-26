package com.jbrain.app.assist

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.service.voice.VoiceInteractionSession
import android.view.Window
import java.lang.ref.WeakReference

/** One hold of the power button (or the corner swipe): takes the screen Android hands over and
 * opens [AssistActivity], which is the app's own WebView and so can reach the box. The session's
 * own window draws nothing.
 *
 * The Pixel's power button opens the session with only its source flag (`assist.show` flags 4 on
 * the owner's Pixel 10 Pro), and Android strips the screen flags from a show the assistant asks
 * for while it is not in the foreground ("VIS self trigger not allowed"). So with no screen
 * offered, the sheet opens first, still see-through, and once it is in the foreground the session
 * asks again ([askForScreen]); the page waits for that answer before it draws anything that the
 * picture would catch. The owner's switch still decides: off, Android answers with no picture.
 * Android strips it on the owner's Pixel all the same, so with the app's own accessibility
 * switch on ([AssistScreen]) the hold takes the screen itself, whatever Android's switch says. */
/** No scrim or colour behind the system bars: a window over another app that draws none. */
@Suppress("DEPRECATION")
internal fun clearBars(window: Window) {
    window.isNavigationBarContrastEnforced = false
    window.isStatusBarContrastEnforced = false
    window.navigationBarColor = Color.TRANSPARENT
    window.statusBarColor = Color.TRANSPARENT
}

class AssistSession(context: Context) : VoiceInteractionSession(context) {
    private val main = Handler(Looper.getMainLooper())
    private var waiting = false
    // This hold asked again from the foreground; the next show is that ask's answer.
    private var asking = false
    // This hold's sheet is open (it may have closed since; it is never opened twice).
    private var sheetOpen = false
    // Which hold an ask belongs to: a second hold mid-ask must not take the first's answer.
    private var holdNo = 0
    private val giveUp = Runnable {
        AssistShot.miss("late")
        if (!sheetOpen) startSheet()
        finishHold()
    }
    private val trail get() = com.jbrain.app.Trail.of(context)

    // The session's own window draws nothing, but Android still laid its navigation-bar contrast
    // scrim, a half-dark band, over the bottom of the screen for the ~80 ms the session is up:
    // the flicker below the omnibox (owner's recording, 2026-12-26, on every opening).
    override fun onCreate() {
        super.onCreate()
        window.window?.let(::clearBars)
    }

    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        val again = args?.containsKey(AGAIN) == true
        val offered = showFlags and SHOW_WITH_SCREENSHOT != 0
        trail.note("assist.show", "screenshot" to offered, "flags" to showFlags, "again" to again)
        if (again) {
            // An answer arriving after its hold ended re-shows the session: put it away again.
            if (!waiting) return hide()
            // Another hold's answer, now stale: this hold goes on waiting for its own.
            if (args?.getInt(AGAIN) != holdNo) return
            // Closed meanwhile: the answer brings back nothing the owner dismissed.
            if (!asking || !AssistShot.expecting) {
                finishHold()
                return hide()
            }
            if (!offered) {
                // Stripped again: only the accessibility switch can get the screen on this phone.
                AssistShot.miss("setup")
                return finishHold()
            }
            waiting = true
            main.removeCallbacks(giveUp)
            main.postDelayed(giveUp, WAIT_MS)
            return
        }
        main.removeCallbacks(giveUp)
        AssistShot.clear()
        current = WeakReference(this)
        holdNo++
        asking = false
        sheetOpen = false
        waiting = true
        if (offered) {
            // Android offered the screen with the hold itself: take it, then open the sheet.
            main.postDelayed(giveUp, WAIT_MS)
            return
        }
        // With the owner's accessibility switch on, the app takes the screen itself, before the
        // sheet draws anything over it.
        val mine = holdNo
        if (AssistScreen.take { shot, why -> if (holdNo == mine) screenTaken(shot, why) }) {
            main.postDelayed(giveUp, WAIT_MS)
            return
        }
        AssistShot.expect()
        // Should the sheet never come to the front to ask, it still gets its answer.
        main.postDelayed(giveUp, WAIT_MS * 3)
        startSheet()
    }

    /** From the sheet, once it is in the foreground: ask Android for the screen under it. */
    fun askForScreen() {
        if (!waiting || asking || !AssistShot.expecting) return
        asking = true
        val mine = holdNo
        // Asked 36 ms after the hold on build 251, the screen flags came back stripped (flags 0):
        // Android's foreground check lags the sheet's resume, so give it a moment to count.
        main.postDelayed({
            if (!waiting || !asking || holdNo != mine || !AssistShot.expecting) return@postDelayed
            val args = Bundle().apply { putInt(AGAIN, mine) }
            val flags = SHOW_WITH_ASSIST or SHOW_WITH_SCREENSHOT
            val service = AssistService.running?.get()
            trail.note("assist.ask", "service" to (service != null))
            if (service != null) service.showSession(args, flags) else show(args, flags)
        }, ASK_DELAY_MS)
    }

    override fun onHandleScreenshot(screenshot: Bitmap?) {
        // Only that one came, never what it shows.
        trail.note("assist.shot", "got" to (screenshot != null), "late" to !waiting, "asked" to asking)
        if (!waiting) return
        // A sheet open ahead of its shot hasn't asked yet: this is an earlier hold's answer.
        if (sheetOpen && !asking) return
        // The sheet that asked has closed: the picture would outlive it with nobody to show it.
        if (asking && !AssistShot.expecting) return finishHold()
        // Asked again, Android answers an off switch with no picture rather than no flag.
        if (screenshot != null) AssistShot.hold(screenshot) else AssistShot.miss(if (asking) "off" else "none")
        if (AssistShot.expecting || asking) finishHold() else open()
    }

    private fun screenTaken(shot: Bitmap?, why: String?) {
        trail.note("assist.shot", "got" to (shot != null), "late" to !waiting, "switch" to true, "why" to (why ?: ""))
        if (!waiting) return
        if (shot != null) AssistShot.hold(shot) else AssistShot.miss(why ?: "late")
        open()
    }

    override fun onHide() {
        main.removeCallbacks(giveUp)
        // Hidden before an answer came (the owner tapped away, another hold): the sheet goes on
        // without the screen rather than wait out its own timeout.
        if (waiting && AssistShot.expecting) {
            AssistShot.miss("late")
            AssistShot.settle()
        }
        waiting = false
        asking = false
        super.onHide()
    }

    /** Opens the sheet after a shot that came with the hold. */
    private fun open() {
        if (!waiting) return
        startSheet()
        finishHold()
    }

    private fun startSheet() {
        sheetOpen = true
        trail.shipSoon()
        // A second hold while a sheet is up replaces it rather than stacking another under it.
        startAssistantActivity(
            Intent(context, AssistActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK),
        )
    }

    /** The hold has its answer (or none is coming): the sheet goes on, the session goes. */
    private fun finishHold() {
        if (!waiting && !AssistShot.expecting) return
        val wasAsking = asking
        waiting = false
        asking = false
        main.removeCallbacks(giveUp)
        // The sheet opened ahead of the shot is waiting on it; one opened after has it already.
        if (AssistShot.expecting) {
            if (AssistShot.missed == null && !AssistShot.has()) AssistShot.miss(if (wasAsking) "late" else "setup")
            AssistShot.settle()
        }
        hide()
    }

    override fun onDestroy() {
        if (current?.get() === this) current = null
        super.onDestroy()
    }

    companion object {
        // Usually a few hundred ms; past this the sheet opens without the screen rather than lag.
        const val WAIT_MS = 1_200L

        // From the sheet's resume to its ask: long enough for Android to see the app in front.
        const val ASK_DELAY_MS = 400L

        // Marks the show the session asked for itself.
        private const val AGAIN = "jbrain.assist.again"

        /** The hold being answered, for its sheet to ask through. */
        @Volatile var current: WeakReference<AssistSession>? = null
            private set
    }
}
