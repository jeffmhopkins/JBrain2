package com.jbrain.app.assist

import android.accessibilityservice.AccessibilityService
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.provider.Settings
import android.view.Display
import android.view.accessibility.AccessibilityEvent
import java.lang.ref.WeakReference

/** The screen for the power button's hold, taken by the app itself. Android strips the screen
 * flags from every show the assistant asks for (flags 0 on the owner's Pixel 10 Pro, builds 251
 * and 274, from the session and from the service), so the hold can't get it as an assistant.
 * The owner turns this on once under Settings → Accessibility. It reads no events and no window
 * content ([R.xml.assist_screen]); it only takes the screen when a hold asks, and the picture
 * goes where an assistant's would ([AssistShot]). */
class AssistScreen : AccessibilityService() {
    override fun onServiceConnected() {
        super.onServiceConnected()
        running = WeakReference(this)
    }

    override fun onUnbind(intent: Intent?): Boolean {
        if (running?.get() === this) running = null
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        if (running?.get() === this) running = null
        super.onDestroy()
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) = Unit

    override fun onInterrupt() = Unit

    private fun take(done: (Bitmap?, String?) -> Unit) {
        takeScreenshot(
            Display.DEFAULT_DISPLAY,
            mainExecutor,
            object : TakeScreenshotCallback {
                override fun onSuccess(result: ScreenshotResult) {
                    val buffer = result.hardwareBuffer
                    val bitmap = Bitmap.wrapHardwareBuffer(buffer, result.colorSpace)
                    try {
                        done(bitmap, if (bitmap == null) "late" else null)
                    } finally {
                        buffer.close()
                    }
                }

                // Only a secure window means the app blocks it; a second hold too soon after the
                // last (Android allows about one a second) or anything else just didn't come.
                override fun onFailure(errorCode: Int) =
                    done(null, if (errorCode == ERROR_TAKE_SCREENSHOT_SECURE_WINDOW) "none" else "late")
            },
        )
    }

    companion object {
        @Volatile private var running: WeakReference<AssistScreen>? = null

        /** Whether the owner has turned the switch on (and Android has the service up). */
        val on get() = running?.get() != null

        /** Takes the screen if the switch is on; [done] runs on the main thread with the picture,
         * or null and why not (`none`, `late`). False when the switch is off. */
        fun take(done: (Bitmap?, String?) -> Unit): Boolean {
            val screen = running?.get() ?: return false
            screen.take(done)
            return true
        }

        /** Opens the switch's own page where Android has one, else the Accessibility list. */
        fun openSetup(context: Context) {
            val mine = ComponentName(context, AssistScreen::class.java).flattenToString()
            // Not among this SDK's constants, but Pixel's Settings answers it with the switch's own page.
            val details = Intent("android.settings.ACCESSIBILITY_DETAILS_SETTINGS")
                .putExtra(Intent.EXTRA_COMPONENT_NAME, mine)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            try {
                context.startActivity(details)
            } catch (_: RuntimeException) {
                context.startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            }
        }
    }
}
