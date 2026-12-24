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
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.SemanticsNodeInteraction
import androidx.compose.ui.test.longClick
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performRotaryScrollInput
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.requestFocus
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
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
@OptIn(ExperimentalTestApi::class)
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
        seen: Int = 0,
        onTap: () -> Unit = {},
        onModeButton: () -> Unit = {},
        onHold: () -> Unit = {},
        onRelease: () -> Unit = {},
    ) = WatchTheme {
        TalkScreen(ui, SelfUpdate.Shown.None, ListenChoice(setting, paused), seen, onTap, onHold, onRelease, onModeButton, {}, {}, {}, {})
    }

    // The talks are one for the whole app: a test leaves them as it found them.
    @After
    fun rest() = Talks.set { TalkUi() }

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

    // The owner, 2026-12-24: "it needs to change color as soon as it hears me talking".
    @Test
    fun `a voice at the open mic is said and shown at once`() {
        compose.setContent { Talk(TalkUi(TalkUi.Phase.LISTENING, level = 0.6f, hearing = true), WatchSettings.Mode.LISTEN) }
        compose.onNodeWithText("Hearing you").assertExists()
        compose.onNodeWithText("Stop when you're done").assertExists()
        shoot("talk-hearing")
    }

    @Test
    fun `in tap to talk the open mic says a second tap sends, and the tap is the brain's`() {
        var taps = 0
        compose.setContent { Talk(TalkUi(TalkUi.Phase.LISTENING, hearing = true), onTap = { taps++ }) }
        compose.onNodeWithText("Tap again to send").assertExists()
        compose.onNodeWithContentDescription("Hearing you").performClick()
        assertEquals(1, taps)
        shoot("talk-hearing-tap")
    }

    @Test
    fun `a hold on the brain is told from a tap, and lifting the finger is told too`() {
        val seen = mutableListOf<String>()
        compose.setContent {
            Talk(TalkUi(), onTap = { seen += "tap" }, onHold = { seen += "hold" }, onRelease = { seen += "release" })
        }
        compose.onNodeWithContentDescription("Tap to talk").performTouchInput { longClick(durationMillis = 1_500) }
        compose.waitForIdle()
        assertEquals(listOf("hold", "release"), seen)
    }

    @Test
    fun `what was said is transcribed, then shown as it was heard`() {
        Talks.set { TalkUi(TalkUi.Phase.THINKING) }
        compose.setContent {
            val ui by Talks.ui.collectAsState()
            Talk(ui)
        }
        compose.onNodeWithText("Transcribing").assertExists()
        compose.onNodeWithText("Sending what you said").assertExists()
        shoot("talk-transcribing")
        Talks.set { it.copy(heard = "What should I know about today?", doing = "Searching") }
        compose.onNodeWithText("Thinking").assertExists()
        compose.onNodeWithText("\u201CWhat should I know about today?\u201D").assertExists()
        shoot("talk-thinking")
    }

    /** Where a node is on the page, clipped or not. */
    private fun SemanticsNodeInteraction.y() = fetchSemanticsNode().positionInRoot.y

    private fun SemanticsNodeInteraction.turn(by: Float, times: Int = 1) {
        repeat(times) { performRotaryScrollInput { rotateToScrollVertically(by) } }
        compose.waitForIdle()
    }

    // The owner, 2026-12-24: the crown "sometimes doesn't scroll back up" after a reply.
    @Test
    fun `the crown reads a long answer down to its end, on to History, and all the way back up`() {
        val lines = asked + TalkUi.Line(TalkUi.Kind.JERV, "$long $long $long")
        compose.setContent { Talk(TalkUi(TalkUi.Phase.IDLE, lines = lines, added = lines.size, heard = "x")) }
        val answer = compose.onNodeWithText(long, substring = true)
        val history = compose.onNodeWithText("History")
        val top = answer.y()
        val below = history.y()
        val crown = compose.onNodeWithTag("talk-page").requestFocus()
        crown.turn(150f, times = 2)
        // The answer moves first, the page not at all.
        assertTrue(answer.y() < top)
        assertEquals(below, history.y())
        // From the middle of the answer, a turn back goes back.
        val middle = answer.y()
        crown.turn(-100f)
        assertTrue(answer.y() > middle)
        // Past its end the page goes on, to History.
        crown.turn(150f, times = 40)
        assertTrue(history.y() < below)
        // And back: the page to its top, then the answer to its own.
        crown.turn(-150f, times = 60)
        assertEquals(below, history.y())
        assertEquals(top, answer.y())
    }

    @Test
    fun `an answer about a screen long is read to its last line and back`() {
        val lines = asked + TalkUi.Line(TalkUi.Kind.JERV, long)
        compose.setContent { Talk(TalkUi(TalkUi.Phase.IDLE, lines = lines, added = lines.size, heard = "x")) }
        val answer = compose.onNodeWithText(long)
        val history = compose.onNodeWithText("History")
        val top = answer.y()
        val below = history.y()
        val crown = compose.onNodeWithTag("talk-page").requestFocus()
        crown.turn(150f, times = 20)
        assertTrue(answer.y() < top)
        assertTrue(history.y() < below)
        crown.turn(-150f, times = 30)
        assertEquals(below to top, history.y() to answer.y())
    }

    @Test
    fun `an answer that fits leaves the crown to the page, there and back`() {
        val lines = asked + TalkUi.Line(TalkUi.Kind.JERV, "Half past four.")
        compose.setContent { Talk(TalkUi(TalkUi.Phase.IDLE, lines = lines, added = lines.size, heard = "x")) }
        val history = compose.onNodeWithText("History")
        val below = history.y()
        val crown = compose.onNodeWithTag("talk-page").requestFocus()
        crown.turn(150f, times = 3)
        assertTrue(history.y() < below)
        crown.turn(-150f, times = 6)
        assertEquals(below, history.y())
    }

    @Test
    fun `a new answer arriving while the old one is scrolled down starts at its top`() {
        val first = asked + TalkUi.Line(TalkUi.Kind.JERV, "$long $long")
        Talks.set { TalkUi(TalkUi.Phase.IDLE, lines = first, added = first.size, heard = "x") }
        compose.setContent {
            val ui by Talks.ui.collectAsState()
            Talk(ui)
        }
        val crown = compose.onNodeWithTag("talk-page").requestFocus()
        crown.turn(150f, times = 3)
        Talks.add(TalkUi.Kind.YOU, "And tomorrow?")
        Talks.add(TalkUi.Kind.JERV, "Tomorrow: $long $long")
        compose.waitForIdle()
        val answer = compose.onNodeWithText("Tomorrow:", substring = true)
        val top = answer.y()
        // At its top already: a turn back moves nothing, a turn on reads it.
        crown.turn(-150f)
        assertEquals(top, answer.y())
        crown.turn(150f)
        assertTrue(answer.y() < top)
    }

    @Test
    fun `paused offers one question by the brain, and auto listen again by the button`() {
        compose.setContent { Talk(TalkUi(), WatchSettings.Mode.LISTEN, paused = true) }
        compose.onNodeWithContentDescription("Paused").assertHasClickAction()
        compose.onNodeWithText("Tap for one question").assertExists()
        compose.onNodeWithText("Resume").assertHasClickAction()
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
    fun `auto listen opening the mic again leaves the answer up to be read`() {
        Talks.set { TalkUi(TalkUi.Phase.SPEAKING, lines = asked + TalkUi.Line(TalkUi.Kind.JERV, long), added = 3) }
        compose.setContent {
            val ui by Talks.ui.collectAsState()
            Talk(ui, WatchSettings.Mode.LISTEN)
        }
        Talks.set { it.copy(phase = TalkUi.Phase.LISTENING) }
        compose.onNodeWithText(long).assertExists()
        compose.onNodeWithText("Listening").assertExists()
        compose.onNodeWithText("Pause").assertExists()
        shoot("talk-answered-listening")
        // The next thing said clears it for the brain.
        Talks.set { it.copy(phase = TalkUi.Phase.THINKING, heard = null) }
        compose.onNodeWithText(long).assertDoesNotExist()
        compose.onNodeWithText("Transcribing").assertExists()
        Talks.add(TalkUi.Kind.YOU, "And tomorrow?")
        Talks.set { it.copy(heard = "And tomorrow?") }
        compose.onNodeWithText("\u201CAnd tomorrow?\u201D").assertExists()
    }

    @Test
    @Config(qualifiers = "w192dp-h192dp-round-xhdpi")
    fun `on the smallest face the words stay clear of the edge button`() {
        compose.setContent { Talk(TalkUi(), WatchSettings.Mode.LISTEN, paused = true) }
        val words = compose.onNodeWithText("Tap for one question").fetchSemanticsNode().boundsInRoot
        val button = compose.onNodeWithText("Resume").fetchSemanticsNode().boundsInRoot
        assertTrue("words end at ${words.bottom}, the button begins at ${button.top}", words.bottom <= button.top)
        shoot("talk-paused-small")
    }

    @Test
    fun `opening the app shows the brain, not the last talk's answer`() {
        val kept = TalkUi(lines = asked + TalkUi.Line(TalkUi.Kind.JERV, long), added = 3)
        compose.setContent { Talk(kept, seen = kept.added) }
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
                    mic = WatchSettings.Mic.MEDIUM,
                    road = Talking.Road.HOME,
                    onVoice = { got += "voice $it" },
                    onMode = { got += "mode $it" },
                    onVolume = { got += "up $it" },
                    onMic = { got += "mic $it" },
                    onBack = {},
                )
            }
        }
        compose.onNodeWithText("Spoken replies").performClick()
        compose.onNodeWithText("Auto listen").performClick()
        compose.onNodeWithContentDescription("Louder").performClick()
        compose.onNodeWithContentDescription("Quieter").performClick()
        compose.onNodeWithText("4 of 15").assertExists()
        compose.onNodeWithTag("settings").performScrollToNode(hasContentDescription("Mic higher"))
        compose.onNodeWithText("Medium").assertExists()
        compose.onNodeWithContentDescription("Mic higher").performClick()
        compose.onNodeWithContentDescription("Mic lower").performClick()
        assertEquals(listOf("voice false", "mode LISTEN", "up true", "up false", "mic true", "mic false"), got)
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
