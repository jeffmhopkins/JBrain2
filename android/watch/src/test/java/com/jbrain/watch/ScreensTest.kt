package com.jbrain.watch

import android.graphics.Bitmap
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.assertHasClickAction
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.File

/** The redesigned screens (docs/mocks/watch-app, E), laid out by Android's own code on a round
 * Pixel Watch's screen. Set `shots` to a folder to look at them. */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [37], qualifiers = "w225dp-h225dp-round-xhdpi")
class ScreensTest {
    @get:Rule val compose = createComposeRule()

    private fun shoot(name: String) {
        val folder = System.getenv("shots") ?: return
        val bitmap = compose.onRoot().captureToImage().asAndroidBitmap()
        File(folder).mkdirs()
        File(folder, "$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private val asked = listOf(
        TalkUi.Line(TalkUi.Kind.DIVIDER, "Thu 11:42 AM"),
        TalkUi.Line(TalkUi.Kind.YOU, "What should I know about today?"),
    )

    private val long = "It's Christmas Eve and clear outside, about forty degrees. You have nothing on the calendar until dinner " +
        "at six. The oven reminder is set for noon, the porch camera saw a delivery at ten, and the box finished its update overnight."

    @Composable
    private fun Talk(
        ui: TalkUi,
        setting: WatchSettings.Mode = WatchSettings.Mode.TAP,
        paused: Boolean = false,
        onTap: () -> Unit = {},
        onModeButton: () -> Unit = {},
    ) = WatchTheme {
        TalkScreen(ui, SelfUpdate.Shown.None, setting, paused, onTap, onModeButton, {}, {}, {}, {})
    }

    @Test
    fun `at rest the brain is the button, and the edge button turns auto listen on`() {
        var taps = 0
        var modes = 0
        compose.setContent { Talk(TalkUi(), onTap = { taps++ }, onModeButton = { modes++ }) }
        compose.onNodeWithContentDescription("Tap to talk").assertHasClickAction().performClick()
        compose.onNodeWithText("Auto listen").performClick()
        assertEquals(1 to 1, taps to modes)
        shoot("talk-idle")
    }

    @Test
    fun `listening says so, and in auto listen the edge button pauses it`() {
        compose.setContent { Talk(TalkUi(TalkUi.Phase.LISTENING, level = 0.6f), WatchSettings.Mode.LISTEN) }
        compose.onNodeWithText("Listening").assertExists()
        compose.onNodeWithText("Go ahead").assertExists()
        compose.onNodeWithText("Pause").assertHasClickAction()
        shoot("talk-listening")
    }

    @Test
    fun `thinking shows what was asked`() {
        compose.setContent { Talk(TalkUi(TalkUi.Phase.THINKING, lines = asked)) }
        compose.onNodeWithText("Thinking").assertExists()
        compose.onNodeWithText("What should I know about today?").assertExists()
        shoot("talk-thinking")
    }

    @Test
    fun `paused offers one question by the brain, and auto listen again by the button`() {
        compose.setContent { Talk(TalkUi(), WatchSettings.Mode.LISTEN, paused = true) }
        compose.onNodeWithContentDescription("Paused").assertHasClickAction()
        compose.onNodeWithText("Tap for one question").assertExists()
        compose.onNodeWithText("Resume auto").assertHasClickAction()
        shoot("talk-paused")
    }

    @Test
    fun `offline says why`() {
        compose.setContent { Talk(TalkUi(TalkUi.Phase.OFFLINE)) }
        compose.onNodeWithText("Offline").assertExists()
        compose.onNodeWithText("No Wi-Fi, phone not near").assertExists()
        shoot("talk-offline")
    }

    @Test
    fun `a question the box never answered is said in place of the reply`() {
        val note = TalkUi.Line(TalkUi.Kind.NOTE, "I can't reach the box right now.")
        Talks.set { TalkUi(TalkUi.Phase.THINKING, lines = asked) }
        compose.setContent {
            val ui by Talks.ui.collectAsState()
            Talk(ui)
        }
        Talks.add(note.kind, note.text)
        Talks.set { it.copy(phase = TalkUi.Phase.IDLE, miss = TalkUi.Miss.NO_ANSWER) }
        compose.onNodeWithText("No answer").assertExists()
        compose.onNodeWithText("Tap to try again").assertExists()
        compose.onNodeWithText(note.text).assertDoesNotExist()
        shoot("talk-no-answer")
    }

    // The owner, 2026-12-24: the reply is shown at full speed as it comes in, never word by word.
    @Test
    fun `an answer is on the screen whole the moment it comes, with nothing revealed over time`() {
        compose.mainClock.autoAdvance = false
        Talks.set { TalkUi(TalkUi.Phase.THINKING, lines = asked) }
        compose.setContent {
            val ui by Talks.ui.collectAsState()
            Talk(ui)
        }
        compose.mainClock.advanceTimeByFrame()
        Talks.add(TalkUi.Kind.JERV, long)
        Talks.set { it.copy(phase = TalkUi.Phase.SPEAKING) }
        compose.mainClock.advanceTimeByFrame()
        compose.onNodeWithText(long).assertExists()
        compose.onNodeWithText("Speaking").assertExists()
        // The reply has the room: the mode button is back once it has been said.
        compose.onNodeWithText("Auto listen").assertDoesNotExist()
        compose.mainClock.advanceTimeBy(1_000)
        shoot("talk-speaking")
        Talks.set { it.copy(phase = TalkUi.Phase.IDLE) }
        compose.mainClock.advanceTimeBy(1_000)
        compose.onNodeWithText(long).assertExists()
        compose.onNodeWithText("Auto listen").assertExists()
        shoot("talk-answered")
    }

    @Test
    fun `opening the app shows the brain, not the last talk's answer`() {
        compose.setContent { Talk(TalkUi(lines = asked + TalkUi.Line(TalkUi.Kind.JERV, long))) }
        compose.onNodeWithText(long).assertDoesNotExist()
        compose.onNodeWithText("Tap to talk").assertExists()
    }

    @Test
    fun `history shows every talk kept`() {
        val lines = asked + TalkUi.Line(TalkUi.Kind.JERV, "It's Christmas Eve.") + TalkUi.Line(TalkUi.Kind.YOU, "Thanks.")
        compose.setContent { WatchTheme { HistoryScreen(lines) {} } }
        compose.onNodeWithText("It's Christmas Eve.").assertExists()
        compose.onNodeWithText("Thanks.").assertExists()
        shoot("history")
    }

    @Test
    fun `settings turn the voice and auto listen on and off, and the volume up and down`() {
        val got = mutableListOf<String>()
        compose.setContent {
            WatchTheme {
                SettingsScreen(
                    voice = true,
                    mode = WatchSettings.Mode.TAP,
                    volume = 4,
                    volumeMax = 15,
                    road = Talking.Road.HOME,
                    onVoice = { got += "voice $it" },
                    onMode = { got += "mode $it" },
                    onVolume = { got += "up $it" },
                    onBack = {},
                )
            }
        }
        compose.onNodeWithText("Spoken replies").performClick()
        compose.onNodeWithText("Auto listen").performClick()
        compose.onNodeWithContentDescription("Louder").performClick()
        compose.onNodeWithContentDescription("Quieter").performClick()
        compose.onNodeWithText("4 of 15").assertExists()
        assertEquals(listOf("voice false", "mode LISTEN", "up true", "up false"), got)
        shoot("settings")
    }

    @Test
    fun `a pairing screen has its one button along the bottom edge`() {
        var again = 0
        compose.setContent { WatchTheme { Message("Not paired yet", "The phone did not answer.", "Try again", problem = true) { again++ } } }
        compose.onNodeWithText("Try again").performClick()
        assertEquals(1, again)
        shoot("pairing-failed")
    }
}
