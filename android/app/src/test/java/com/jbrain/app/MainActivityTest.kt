package com.jbrain.app

import android.Manifest
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import androidx.camera.view.PreviewView
import androidx.core.content.edit
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/** Every screen, laid out by Android's own code. Set `shots` to a folder to look at them. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], qualifiers = "w411dp-h891dp-xhdpi")
class MainActivityTest {
    private val app get() = RuntimeEnvironment.getApplication() as App

    private fun texts(view: View): List<String> = when (view) {
        is TextView -> listOf(view.text.toString())
        is ViewGroup -> (0 until view.childCount).flatMap { texts(view.getChildAt(it)) }
        else -> emptyList()
    }

    private fun shoot(view: View, name: String) {
        val folder = System.getenv("shots") ?: return
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        view.draw(Canvas(bitmap))
        File(folder, "$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun MainActivity.shows(id: Int, name: String) {
        shadowOf(mainLooper).idle()
        val root = findViewById<View>(android.R.id.content)
        shoot(root, name)
        assertTrue("$name: ${texts(root)}", getString(id) in texts(root))
    }

    private fun open(run: (MainActivity) -> Unit) =
        Robolectric.buildActivity(MainActivity::class.java).setup().use { run(it.get()) }

    @Test
    fun `a WebView too old for the app is said`() = open { it.shows(R.string.webview_title, "webview") }

    @Test
    fun `a new phone is asked for the camera, then scans`() {
        app.webViewReady = { true }
        open { it.shows(R.string.camera_title, "camera") }
        shadowOf(app).grantPermissions(Manifest.permission.CAMERA)
        open {
            it.shows(R.string.scan_title, "scan")
            assertTrue("no camera on the screen", camera(it.window.decorView))
        }
    }

    private fun camera(view: View): Boolean = view is PreviewView && view.isAttachedToWindow ||
        view is ViewGroup && (0 until view.childCount).any { camera(view.getChildAt(it)) }

    @Test
    fun `a stranger's code is refused and the camera stays up`() {
        app.webViewReady = { true }
        shadowOf(app).grantPermissions(Manifest.permission.CAMERA)
        open {
            it.scanned("a menu")
            it.shows(R.string.scan_title, "scan")
            // The build's CA is not the one this code names.
            it.scanned(javaClass.getResource("/enrollment.json")!!.readText().let(::JSONObject).getString("qr"))
            it.shows(R.string.wrong_title, "wrong")
            assertTrue("no camera on the screen", camera(it.window.decorView))
        }
    }

    @Test
    fun `a phone just enrolled shows its words, not the same code again`() {
        app.webViewReady = { true }
        shadowOf(app).grantPermissions(Manifest.permission.CAMERA)
        app.getSharedPreferences("pairing", Context.MODE_PRIVATE).edit(commit = true) {
            putString("words", "harbour copper meadow lantern orchid thunder")
        }
        val qr = JSONObject(javaClass.getResource("/enrollment.json")!!.readText()).getString("qr")
        open {
            // The words go up first; the page behind them needs a WebView no JVM has.
            runCatching { it.paired(qr, null) }
            it.scanned(qr)
            it.shows(R.string.words_title, "enrolled")
        }
    }

    @Test
    fun `turning the camera on in settings is noticed on the way back`() {
        app.webViewReady = { true }
        val activity = Robolectric.buildActivity(MainActivity::class.java).setup()
        activity.get().shows(R.string.camera_title, "camera")
        activity.pause()
        shadowOf(app).grantPermissions(Manifest.permission.CAMERA)
        activity.resume()
        activity.get().shows(R.string.scan_title, "scan")
        activity.close()
    }

    @Test
    fun `the words are all on the screen`() = words("words")

    @Test
    @Config(qualifiers = "w360dp-h640dp-night-xhdpi")
    fun `also on a small phone in the dark`() = words("words-dark")

    private fun words(name: String) = open { activity ->
        val words = listOf("harbour", "copper", "meadow", "lantern", "orchid", "thunder")
        activity.setContentView(Screens(activity).words(words) {})
        activity.shows(R.string.words_title, name)
        val root = activity.findViewById<View>(android.R.id.content)
        val shown = texts(root).joinToString(" ")
        assertTrue(shown, words.all { it in shown })
    }

    @Test
    fun `a box out of reach offers another try`() = open { activity ->
        val retry = Screens.Action(R.string.retry) {}
        activity.setContentView(Screens(activity).message(R.string.unreachable_title, R.string.lost_body, retry))
        activity.shows(R.string.unreachable_title, "lost")
    }

    @Test
    fun `a paired phone with no public address asks for it, and a typed one can be corrected`() {
        app.webViewReady = { true }
        shadowOf(app).grantPermissions(Manifest.permission.CAMERA)
        open { activity ->
            app.pairing.confirmed = true
            activity.lost()
            activity.shows(R.string.lost_home, "lost-address")
            activity.goAway("nonsense")
            assertNull(app.pairing.awayUrl)
            // The page it opens next needs a WebView no JVM has.
            runCatching { activity.goAway("box.example") }
            assertEquals("https://box.example", app.pairing.awayUrl)
            activity.lost()
            activity.shows(R.string.lost_typed, "lost-typed")
            assertTrue("box.example" in texts(activity.findViewById(android.R.id.content)))
            // The box's own word settles it.
            app.pairing.awayUrl = "https://box.example"
            activity.lost()
            activity.shows(R.string.lost_body, "lost-known")
        }
    }
}
