package com.jbrain.watch

import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.wear.compose.foundation.rotary.RotaryScrollableDefaults
import androidx.wear.compose.foundation.rotary.rotaryScrollable
import androidx.wear.compose.material3.Button
import androidx.wear.compose.material3.ButtonDefaults
import androidx.wear.compose.material3.ColorScheme
import androidx.wear.compose.material3.EdgeButton
import androidx.wear.compose.material3.EdgeButtonSize
import androidx.wear.compose.material3.MaterialTheme
import androidx.wear.compose.material3.SwipeToDismissBox
import androidx.wear.compose.material3.SwitchButton
import androidx.wear.compose.material3.Text
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.rememberScrollableState
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import kotlinx.coroutines.delay

/** The colours of the app's own design system (frontend/src/styles/tokens.css, dark). */
object Tokens {
    val TEXT = Color(0xFFE6E7E9)
    val TEXT_2 = Color(0xFF9A9DA3)
    val TEXT_3 = Color(0xFF5C5F66)
    val INK = Color(0xFF0E0F11)
    val SURFACE = Color(0xFF17181B)
    val SURFACE_2 = Color(0xFF1E2024)
    val BORDER = Color(0xFF26282C)

    /** Steel over black for a filled control (the tint, opaque), and a lighter steel to write on it. */
    val STEEL_DEEP = Color(0xFF1F2A33)
    val STEEL_LIGHT = Color(0xFFA9C6DF)
    val AMBER_TINT = Color(0x21C9A36A)
    val VIOLET = Color(0xFFA493C9)
    val VIOLET_TINT = Color(0x21A493C9)
    val ROSE_TINT = Color(0x21CF8A8F)
}

/** The app's colours as the Wear components' own, so a switch or an edge button is steel blue too. */
@Composable
fun WatchTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = ColorScheme(
            primary = LogoMotion.STEEL,
            onPrimary = Tokens.INK,
            primaryContainer = Tokens.STEEL_DEEP,
            onPrimaryContainer = Tokens.TEXT,
            surfaceContainer = Tokens.SURFACE_2,
            onSurface = Tokens.TEXT,
            onSurfaceVariant = Tokens.TEXT_2,
            background = Color.Black,
        ),
        content = content,
    )
}

/** The talk (docs/mocks/watch-app, E): the brain is the screen and the button. Under it the state in
 * words; along the bottom edge the one button that turns auto listen on, pauses it or takes it up
 * again. An answer shrinks the brain and fills the screen. History and Settings are a scroll down. */
@Composable
fun TalkScreen(
    ui: TalkUi,
    update: SelfUpdate.Shown,
    choice: ListenChoice,
    seen: Int,
    onTap: () -> Unit,
    onHold: () -> Unit,
    onRelease: () -> Unit,
    onModeButton: () -> Unit,
    onAddNetwork: () -> Unit,
    onHistory: () -> Unit,
    onSettings: () -> Unit,
    onUpdate: () -> Unit,
) {
    val page = rememberScrollState()
    val crown = remember { FocusRequester() }
    LaunchedEffect(Unit) { crown.requestFocus() }
    val haptics = LocalHapticFeedback.current
    val listening = ui.phase == TalkUi.Phase.LISTENING
    // A buzz as the mic opens and as it closes, for a wrist that is not being looked at. Not for the
    // state the screen opened in.
    val opened = remember { mutableStateOf(true) }
    LaunchedEffect(listening) {
        if (opened.value) opened.value = false else haptics.performHapticFeedback(HapticFeedbackType.LongPress)
    }
    val paused = choice.paused
    val reply = Face.reply(ui.lines, ui.added - seen)
    val compact = Face.showsReply(ui.phase, reply, choice.auto, ui.miss, transcribing = ui.heard == null)
    val answer = rememberScrollState()
    // A new answer is read from its top: it comes whole, ahead of the voice.
    LaunchedEffect(reply.firstOrNull()) { answer.scrollTo(0) }
    // One thing for the crown to turn, which hands each turn to the answer or the page by its
    // direction (Face.crownTurnsAnswer). Picking one of the two up front left a read answer stuck at
    // its end: the crown was the page's by then, and the page was already at its top.
    val isCompact = rememberUpdatedState(compact)
    val turned = rememberScrollableState { delta ->
        val toAnswer = Face.crownTurnsAnswer(
            down = delta > 0,
            compact = isCompact.value,
            pageAtTop = page.value == 0,
            answerHasMore = answer.canScrollForward,
            answerAtTop = answer.value == 0,
        )
        (if (toAnswer) answer else page).dispatchRawDelta(delta)
    }
    BoxWithConstraints(Modifier.fillMaxSize().background(Color.Black)) {
        val side = minOf(maxWidth, maxHeight)
        val face = maxHeight
        Column(
            Modifier
                .fillMaxSize()
                .testTag("talk-page")
                .rotaryScrollable(RotaryScrollableDefaults.behavior(scrollableState = turned), focusRequester = crown)
                .verticalScroll(page),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Box(Modifier.fillMaxWidth().height(face)) {
                val auto = choice.auto
                // Room for the reply while it is spoken; the button is back once it is said.
                val button = ui.phase != TalkUi.Phase.SPEAKING
                Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
                    // As large as leaves the time, the two lines of words and the edge button their room.
                    val large = minOf(side * 0.45f, face - EDGE_BUTTON - WORDS)
                    val size by animateDpAsState(if (compact) side * 0.25f else large, label = "brain")
                    if (compact) {
                        Spacer(Modifier.height(side * 0.06f))
                    } else {
                        Spacer(Modifier.height(side * 0.03f))
                        Clock()
                    }
                    val label = Face.label(ui.phase, paused, ui.miss, ui.hearing, transcribing = ui.heard == null, wrapping = ui.wrapping)
                    val look = Face.look(ui.phase, paused, ui.miss, ui.hearing, ui.wrapping)
                    Brain(look, ui.phase, ui.level, size, label, Face.tapDoes(ui.phase, auto), onTap, onHold, onRelease)
                    Text(
                        label,
                        color = look.label,
                        fontSize = if (compact) 13.sp else 17.sp,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1,
                    )
                    if (compact) {
                        Reply(reply, answer, Modifier.weight(1f).padding(horizontal = side * 0.14f))
                        Spacer(Modifier.height(side * (if (button) 0.3f else 0.08f)))
                    } else {
                        Face.sub(ui, auto, paused)?.let {
                            Text(
                                it,
                                color = Tokens.TEXT_2,
                                fontSize = 12.sp,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.padding(horizontal = side * 0.13f),
                            )
                        }
                    }
                }
                if (button) {
                    EdgeButton(
                        onClick = onModeButton,
                        modifier = Modifier.align(Alignment.BottomCenter),
                        buttonSize = EdgeButtonSize.Small,
                        colors = if (auto) {
                            ButtonDefaults.buttonColors(containerColor = Tokens.STEEL_DEEP, contentColor = Tokens.STEEL_LIGHT)
                        } else {
                            ButtonDefaults.buttonColors(containerColor = Tokens.SURFACE_2, contentColor = Tokens.TEXT)
                        },
                    ) { Text(Face.modeButton(choice.setting, paused), fontSize = 14.sp, fontWeight = FontWeight.SemiBold) }
                }
            }
            Column(
                Modifier.fillMaxWidth().padding(horizontal = side * 0.1f),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Spacer(Modifier.height(12.dp))
                Button(onClick = onHistory, modifier = Modifier.fillMaxWidth(), colors = ButtonDefaults.filledTonalButtonColors()) {
                    Text("History", fontSize = 15.sp)
                }
                Button(onClick = onSettings, modifier = Modifier.fillMaxWidth(), colors = ButtonDefaults.filledTonalButtonColors()) {
                    Text("Settings", fontSize = 15.sp)
                }
                if (ui.addNetwork) {
                    Button(onClick = onAddNetwork, modifier = Modifier.fillMaxWidth()) { Text("Add network", fontSize = 15.sp) }
                }
                // Only between talks: an install closes the app.
                SelfUpdate.line(update)?.takeIf { ui.phase == TalkUi.Phase.IDLE }?.let { (text, taps) ->
                    if (taps) {
                        Button(onClick = onUpdate, modifier = Modifier.fillMaxWidth()) { Text(text, fontSize = 15.sp) }
                    } else {
                        Text(text, color = Tokens.TEXT_2, fontSize = 12.sp, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
                    }
                }
                Spacer(Modifier.height(side * 0.3f))
            }
        }
    }
}

private val Face.Look.label: Color
    get() = when (this) {
        Face.Look.IDLE, Face.Look.LISTENING -> LogoMotion.STEEL
        Face.Look.HEARING -> LogoMotion.GREEN
        Face.Look.WRAPPING -> LogoMotion.AMBER
        Face.Look.THINKING -> LogoMotion.AMBER
        Face.Look.SPEAKING -> LogoMotion.GREEN
        Face.Look.PAUSED -> Tokens.TEXT
        Face.Look.OFFLINE, Face.Look.FAILED -> LogoMotion.ROSE
    }

/** The brain, the button a talk is started and stopped with. Listening it is a solid disc inside a
 * ring that grows with the voice, steel while it waits and green the moment a voice is at the mic;
 * paused it is grey under a pause badge; offline its ring is broken. A tap and a hold are told apart
 * here: the hold is felt as it begins, and [onRelease] is the finger lifted after one. */
@Composable
private fun Brain(
    look: Face.Look,
    phase: TalkUi.Phase,
    level: Float,
    size: Dp,
    label: String,
    tapDoes: String,
    onTap: () -> Unit,
    onHold: () -> Unit,
    onRelease: () -> Unit,
) {
    val line = look.label.takeUnless { look == Face.Look.PAUSED } ?: Tokens.TEXT_3
    val open = look == Face.Look.LISTENING || look == Face.Look.HEARING || look == Face.Look.WRAPPING
    val disc by animateColorAsState(if (open) look.label else LogoMotion.STEEL, tween(HEARD_MS), label = "disc")
    val tap = rememberUpdatedState(onTap)
    val hold = rememberUpdatedState(onHold)
    val release = rememberUpdatedState(onRelease)
    val haptics = LocalHapticFeedback.current
    val fill = when (look) {
        Face.Look.LISTENING, Face.Look.HEARING, Face.Look.WRAPPING -> disc
        Face.Look.PAUSED -> Tokens.SURFACE
        else -> line.copy(alpha = 0.14f)
    }
    val tint = when (look) {
        Face.Look.LISTENING, Face.Look.HEARING, Face.Look.WRAPPING -> Tokens.INK
        Face.Look.PAUSED -> Tokens.TEXT_2
        Face.Look.FAILED -> LogoMotion.ROSE
        else -> null
    }
    val voice by animateFloatAsState(if (open) level.coerceIn(0f, 1f) else 0f, label = "voice")
    Box(Modifier.size(size)) {
        Box(
            Modifier
                .fillMaxSize()
                .drawBehind {
                    if (open) {
                        drawCircle(disc.copy(alpha = 0.3f), radius = this.size.minDimension / 2f * (1.06f + 0.2f * voice))
                    }
                }
                .clip(CircleShape)
                .background(fill)
                .drawWithContent {
                    drawContent()
                    val width = 2.dp.toPx()
                    val dashes = if (look == Face.Look.OFFLINE) PathEffect.dashPathEffect(floatArrayOf(4.dp.toPx(), 4.dp.toPx())) else null
                    drawCircle(if (open) disc else line, radius = this.size.minDimension / 2f - width / 2f, style = Stroke(width, pathEffect = dashes))
                }
                .pointerInput(Unit) {
                    var held = false
                    detectTapGestures(
                        onPress = {
                            held = false
                            tryAwaitRelease()
                            if (held) release.value()
                        },
                        onLongPress = {
                            held = true
                            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                            hold.value()
                        },
                        onTap = { tap.value() },
                    )
                }
                .semantics {
                    contentDescription = label
                    role = Role.Button
                    onClick(tapDoes) {
                        tap.value()
                        true
                    }
                },
            contentAlignment = Alignment.Center,
        ) {
            Logo(phase, Modifier.fillMaxSize(0.72f), tint)
        }
        if (look == Face.Look.PAUSED) {
            Row(
                Modifier.align(Alignment.BottomEnd).size(size * 0.28f).background(Tokens.TEXT, CircleShape),
                horizontalArrangement = Arrangement.spacedBy(size * 0.04f, Alignment.CenterHorizontally),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                repeat(2) { Box(Modifier.size(size * 0.04f, size * 0.12f).background(Tokens.INK, RoundedCornerShape(1.dp))) }
            }
        }
    }
}

/** The time, which a talk screen left open would otherwise hide. */
@Composable
private fun Clock() {
    // The owner's own 12 or 24 hours, as the watch face has it.
    val pattern = if (android.text.format.DateFormat.is24HourFormat(LocalContext.current)) "H:mm" else "h:mm"
    val time by produceState(now(pattern), pattern) {
        while (true) {
            delay(CLOCK_TICK_MS)
            value = now(pattern)
        }
    }
    Text(time, color = Tokens.TEXT_2, fontSize = 12.sp, maxLines = 1)
}

private const val CLOCK_TICK_MS = 5_000L

/** Quick enough to read as an answer to the first sound, slow enough not to flicker. */
private const val HEARD_MS = 90

/** The edge button's height with its margin, and the time, label and line under it with theirs. */
private val EDGE_BUTTON = 60.dp
private val WORDS = 64.dp

private fun now(pattern: String): String = java.time.LocalTime.now().format(java.time.format.DateTimeFormatter.ofPattern(pattern))

/** The answer under the small brain: all of it at once, as it came, never revealed word by word. */
@Composable
private fun Reply(lines: List<TalkUi.Line>, scroll: ScrollState, modifier: Modifier) {
    Column(
        modifier.verticalScroll(scroll),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        lines.forEach { line ->
            when (line.kind) {
                TalkUi.Kind.REMINDER -> Chip(line.text, LogoMotion.AMBER, Tokens.AMBER_TINT)
                TalkUi.Kind.HANDOFF -> Chip(line.text, Tokens.VIOLET, Tokens.VIOLET_TINT)
                TalkUi.Kind.NOTE -> Text(line.text, color = Tokens.TEXT_2, fontSize = 14.sp, textAlign = TextAlign.Center)
                else -> Text(line.text, color = Tokens.TEXT, fontSize = 15.sp, lineHeight = 19.sp, textAlign = TextAlign.Center)
            }
        }
    }
}

/** Every talk kept on the watch, newest at the bottom, scrolled by finger or crown. A swipe from the
 * left edge goes back to the talk. */
@Composable
fun HistoryScreen(lines: List<TalkUi.Line>, onBack: () -> Unit) {
    val list = rememberLazyListState(initialFirstVisibleItemIndex = maxOf(lines.size - 1, 0))
    val crown = remember { FocusRequester() }
    LaunchedEffect(Unit) { crown.requestFocus() }
    SwipeToDismissBox(onDismissed = onBack) { behind ->
        if (behind) {
            Box(Modifier.fillMaxSize().background(Color.Black))
            return@SwipeToDismissBox
        }
        LazyColumn(
            state = list,
            modifier = Modifier
                .fillMaxSize()
                .background(Color.Black)
                .rotaryScrollable(RotaryScrollableDefaults.behavior(scrollableState = list), focusRequester = crown)
                .padding(horizontal = 24.dp),
            contentPadding = PaddingValues(top = 44.dp, bottom = 64.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (lines.isEmpty()) {
                item { Text("Nothing said yet.", color = Tokens.TEXT_2, fontSize = 14.sp, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth()) }
            }
            itemsIndexed(lines) { _, line -> Caption(line) }
        }
    }
}

@Composable
private fun Caption(line: TalkUi.Line) {
    when (line.kind) {
        TalkUi.Kind.YOU -> Text(
            line.text,
            color = Tokens.TEXT,
            fontSize = 12.sp,
            modifier = Modifier
                .padding(start = 18.dp)
                .fillMaxWidth()
                .background(Tokens.SURFACE_2, RoundedCornerShape(12.dp))
                .padding(horizontal = 9.dp, vertical = 6.dp),
        )
        TalkUi.Kind.JERV -> Text(line.text, color = Tokens.TEXT, fontSize = 14.sp, lineHeight = 18.sp, modifier = Modifier.fillMaxWidth())
        TalkUi.Kind.DIVIDER -> Text(line.text, color = Tokens.TEXT_2, fontSize = 11.sp, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp))
        TalkUi.Kind.NOTE -> Text(line.text, color = Tokens.TEXT_2, fontSize = 13.sp, modifier = Modifier.fillMaxWidth())
        TalkUi.Kind.REMINDER -> Chip(line.text, LogoMotion.AMBER, Tokens.AMBER_TINT)
        TalkUi.Kind.HANDOFF -> Chip(line.text, Tokens.VIOLET, Tokens.VIOLET_TINT)
    }
}

@Composable
private fun Chip(text: String, color: Color, tint: Color) {
    Text(
        text,
        color = color,
        fontSize = 12.sp,
        maxLines = 2,
        modifier = Modifier
            .background(tint, RoundedCornerShape(50))
            .padding(horizontal = 9.dp, vertical = 3.dp),
    )
}

/** The watch's own settings: the voice and how loud it is, and how a talk listens. A swipe from the
 * left edge goes back to the talk. */
@Composable
fun SettingsScreen(
    voice: Boolean,
    mode: WatchSettings.Mode,
    volume: Int,
    volumeMax: Int,
    mic: WatchSettings.Mic,
    road: Talking.Road?,
    onVoice: (Boolean) -> Unit,
    onMode: (WatchSettings.Mode) -> Unit,
    onVolume: (up: Boolean) -> Unit,
    onMic: (up: Boolean) -> Unit,
    onBack: () -> Unit,
) {
    val list = rememberLazyListState()
    val crown = remember { FocusRequester() }
    LaunchedEffect(Unit) { crown.requestFocus() }
    SwipeToDismissBox(onDismissed = onBack) { behind ->
        if (behind) {
            Box(Modifier.fillMaxSize().background(Color.Black))
            return@SwipeToDismissBox
        }
        LazyColumn(
            state = list,
            modifier = Modifier
                .fillMaxSize()
                .testTag("settings")
                .background(Color.Black)
                .rotaryScrollable(RotaryScrollableDefaults.behavior(scrollableState = list), focusRequester = crown)
                .padding(horizontal = 16.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            contentPadding = PaddingValues(top = 28.dp, bottom = 64.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            item { Text("Settings", color = Tokens.TEXT, fontSize = 15.sp, fontWeight = FontWeight.SemiBold) }
            item {
                SwitchButton(
                    checked = voice,
                    onCheckedChange = onVoice,
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("Spoken replies") },
                    secondaryLabel = { Text(if (voice) "Dave talks" else "Text only") },
                )
            }
            item {
                SwitchButton(
                    checked = mode == WatchSettings.Mode.LISTEN,
                    onCheckedChange = { onMode(if (it) WatchSettings.Mode.LISTEN else WatchSettings.Mode.TAP) },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("Auto listen") },
                    secondaryLabel = { Text(if (mode == WatchSettings.Mode.LISTEN) "Keeps listening" else "Tap for each one") },
                )
            }
            item {
                Row(
                    Modifier.fillMaxWidth().background(Tokens.SURFACE_2, RoundedCornerShape(50)).padding(4.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Step("−", "Quieter") { onVolume(false) }
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("Volume", color = Tokens.TEXT, fontSize = 13.sp)
                        Text("$volume of $volumeMax", color = Tokens.TEXT_2, fontSize = 12.sp)
                    }
                    Step("+", "Louder") { onVolume(true) }
                }
            }
            // How far off the owner is heard, stepped like the volume: his to turn up from the wrist.
            item {
                Row(
                    Modifier.fillMaxWidth().background(Tokens.SURFACE_2, RoundedCornerShape(50)).padding(4.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Step("−", "Mic lower") { onMic(false) }
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("Mic", color = Tokens.TEXT, fontSize = 13.sp)
                        Text(mic.label, color = Tokens.TEXT_2, fontSize = 12.sp)
                    }
                    Step("+", "Mic higher") { onMic(true) }
                }
            }
            if (road != null) {
                item { Text("Last talk: ${road.label}", color = Tokens.TEXT_2, fontSize = 12.sp, modifier = Modifier.padding(top = 4.dp)) }
            }
        }
    }
}

@Composable
private fun Step(sign: String, says: String, onClick: () -> Unit) {
    Box(
        Modifier
            .size(48.dp)
            .clip(CircleShape)
            .background(Tokens.BORDER)
            .clickable(onClickLabel = says, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = says },
        contentAlignment = Alignment.Center,
    ) { Text(sign, color = Tokens.TEXT, fontSize = 22.sp) }
}

/** A screen of the pairing: the brain, a title, a line, and at most one button, along the bottom edge. */
@Composable
fun Message(title: String, body: String, button: String? = null, problem: Boolean = false, onButton: () -> Unit = {}) {
    val scroll = rememberScrollState()
    val crown = remember { FocusRequester() }
    LaunchedEffect(Unit) { crown.requestFocus() }
    val color = if (problem) LogoMotion.ROSE else LogoMotion.STEEL
    Box(Modifier.fillMaxSize().background(Color.Black)) {
        Column(
            Modifier
                .fillMaxSize()
                .rotaryScrollable(RotaryScrollableDefaults.behavior(scrollableState = scroll), focusRequester = crown)
                .verticalScroll(scroll)
                .padding(horizontal = 26.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Spacer(Modifier.height(18.dp))
            Box(Modifier.size(64.dp).background(color.copy(alpha = 0.14f), CircleShape), contentAlignment = Alignment.Center) {
                Logo(if (problem) TalkUi.Phase.OFFLINE else TalkUi.Phase.IDLE, Modifier.fillMaxSize(0.72f))
            }
            Text(title, color = Tokens.TEXT, fontSize = 17.sp, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center)
            if (body.isNotEmpty()) {
                Text(body, color = if (problem) LogoMotion.ROSE else Tokens.TEXT_2, fontSize = 13.sp, textAlign = TextAlign.Center)
            }
            // Past the button, so a long line can be scrolled clear of it.
            Spacer(Modifier.height(if (button != null) 64.dp else 24.dp))
        }
        if (button != null) {
            EdgeButton(onClick = onButton, modifier = Modifier.align(Alignment.BottomCenter), buttonSize = EdgeButtonSize.Small) {
                Text(button, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
            }
        }
    }
}

/** The six words to compare with Device settings → Phones & watch, as a phone shows them after its scan. */
@Composable
fun Words(words: List<String>, onDone: () -> Unit) {
    Message(
        title = "Check the words",
        body = "Device settings → Phones & watch shows six words. They should be these:\n\n" +
            words.chunked(3).joinToString("\n") { it.joinToString(" · ") },
        button = "They match",
        onButton = onDone,
    )
}
