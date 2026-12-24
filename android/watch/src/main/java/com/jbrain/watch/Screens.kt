package com.jbrain.watch

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.wear.compose.foundation.rotary.RotaryScrollableDefaults
import androidx.wear.compose.foundation.rotary.rotaryScrollable
import androidx.wear.compose.material3.Button
import androidx.wear.compose.material3.SwitchButton
import androidx.wear.compose.material3.Text

/** The colours of the app's own design system (frontend/src/styles/tokens.css, dark), as mock D uses them. */
object Tokens {
    val TEXT = Color(0xFFE6E7E9)
    val TEXT_2 = Color(0xFF9A9DA3)
    val TEXT_3 = Color(0xFF5C5F66)
    val SURFACE_2 = Color(0xFF1E2024)
    val AMBER_TINT = Color(0x21C9A36A)
    val VIOLET = Color(0xFFA493C9)
    val VIOLET_TINT = Color(0x21A493C9)
    val ROSE_TINT = Color(0x21CF8A8F)
}

/** Mock D's watch: the logo at the top with the state and the road under it, the talk scrolling up
 * beneath, a tap anywhere to end it (or, idle, to begin one). */
@Composable
fun TalkScreen(
    ui: TalkUi,
    update: SelfUpdate.Shown,
    mode: WatchSettings.Mode,
    onTap: () -> Unit,
    onAddNetwork: () -> Unit,
    onMode: (WatchSettings.Mode) -> Unit,
    onSettings: () -> Unit,
    onUpdate: () -> Unit,
) {
    val list = rememberLazyListState(initialFirstVisibleItemIndex = maxOf(ui.lines.size - 1, 0))
    val crown = remember { FocusRequester() }
    LaunchedEffect(Unit) { crown.requestFocus() }
    // A new line follows the talk down, unless the owner has scrolled back to read an older one.
    LaunchedEffect(ui.added) {
        val last = list.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0
        if (ui.lines.isNotEmpty() && last >= ui.lines.size - 3) list.animateScrollToItem(ui.lines.size - 1)
    }
    Box(
        Modifier
            .fillMaxSize()
            .background(Color.Black)
            .clickable(remember { MutableInteractionSource() }, indication = null, onClick = onTap),
    ) {
        Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
            Spacer(Modifier.height(14.dp))
            Logo(ui.phase, Modifier.size(if (ui.phase == TalkUi.Phase.IDLE) 56.dp else 40.dp))
            val road = ui.road?.label ?: if (ui.phase == TalkUi.Phase.OFFLINE) "No Wi-Fi · phone not near" else null
            Text(
                // In auto listen a resting mic is opened by a tap, the same as the switch below says.
                listOfNotNull(if (ui.phase == TalkUi.Phase.IDLE && mode == WatchSettings.Mode.LISTEN) "Tap to listen" else ui.label, road).joinToString(" · "),
                color = Tokens.TEXT_3,
                fontSize = 10.sp,
                maxLines = 1,
                modifier = Modifier.padding(horizontal = 36.dp),
            )
            // The listening switch, on the screen itself: pause the always-on mic for tap to talk, or back.
            val listening = mode == WatchSettings.Mode.LISTEN
            Text(
                if (listening) "Auto listen on · tap to pause" else "Tap to talk · turn on auto",
                color = LogoMotion.STEEL,
                fontSize = 10.sp,
                maxLines = 1,
                modifier = Modifier
                    .padding(top = 2.dp)
                    .background(Tokens.SURFACE_2, RoundedCornerShape(50))
                    .clickable { onMode(if (listening) WatchSettings.Mode.TAP else WatchSettings.Mode.LISTEN) }
                    .padding(horizontal = 8.dp, vertical = 3.dp),
            )
            LazyColumn(
                state = list,
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .rotaryScrollable(RotaryScrollableDefaults.behavior(scrollableState = list), focusRequester = crown)
                    .padding(horizontal = 30.dp)
                    .fadeTop(),
                verticalArrangement = Arrangement.spacedBy(6.dp, Alignment.Bottom),
            ) {
                itemsIndexed(ui.lines) { _, line -> Caption(line) }
                if (ui.addNetwork) {
                    item {
                        Button(onClick = onAddNetwork, modifier = Modifier.fillMaxWidth()) { Text("Add network", fontSize = 12.sp) }
                    }
                }
                // Only between talks: an install closes the app.
                val offer = SelfUpdate.line(update)?.takeIf { ui.phase == TalkUi.Phase.IDLE }
                if (offer != null) {
                    item {
                        val (text, taps) = offer
                        if (taps) {
                            Button(onClick = onUpdate, modifier = Modifier.fillMaxWidth()) { Text(text, fontSize = 12.sp) }
                        } else {
                            Text(text, color = Tokens.TEXT_2, fontSize = 12.sp, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
                        }
                    }
                }
                if (ui.phase == TalkUi.Phase.IDLE) {
                    item {
                        Text(
                            "Settings",
                            color = Tokens.TEXT_3,
                            fontSize = 11.sp,
                            textAlign = TextAlign.Center,
                            modifier = Modifier.fillMaxWidth().clickable(onClick = onSettings).padding(6.dp),
                        )
                    }
                }
                item { Spacer(Modifier.height(8.dp)) }
            }
            Meter(if (ui.phase == TalkUi.Phase.LISTENING) ui.level else 0f)
            Spacer(Modifier.height(14.dp))
        }
    }
}

@Composable
private fun Caption(line: TalkUi.Line) {
    when (line.kind) {
        TalkUi.Kind.YOU -> Text(line.text, color = Tokens.TEXT_2, fontSize = 13.sp, textAlign = TextAlign.End, modifier = Modifier.fillMaxWidth())
        TalkUi.Kind.JERV -> Text(line.text, color = Tokens.TEXT, fontSize = 13.sp, modifier = Modifier.fillMaxWidth())
        TalkUi.Kind.DIVIDER -> Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
            Box(Modifier.weight(1f).height(1.dp).background(Tokens.TEXT_3.copy(alpha = 0.4f)))
            Text(line.text, color = Tokens.TEXT_3, fontSize = 10.sp, modifier = Modifier.padding(horizontal = 6.dp))
            Box(Modifier.weight(1f).height(1.dp).background(Tokens.TEXT_3.copy(alpha = 0.4f)))
        }
        TalkUi.Kind.NOTE -> Text(line.text, color = Tokens.TEXT_2, fontSize = 12.sp, modifier = Modifier.fillMaxWidth())
        TalkUi.Kind.REMINDER -> Chip(line.text, LogoMotion.AMBER, Tokens.AMBER_TINT)
        TalkUi.Kind.HANDOFF -> Chip(line.text, Tokens.VIOLET, Tokens.VIOLET_TINT)
    }
}

@Composable
private fun Chip(text: String, color: Color, tint: Color) {
    Text(
        text,
        color = color,
        fontSize = 11.sp,
        maxLines = 2,
        modifier = Modifier
            .background(tint, RoundedCornerShape(50))
            .padding(horizontal = 9.dp, vertical = 3.dp),
    )
}

/** Nine bars under the captions that move with the voice while it listens. */
@Composable
private fun Meter(level: Float) {
    Row(horizontalArrangement = Arrangement.spacedBy(3.dp), verticalAlignment = Alignment.Bottom, modifier = Modifier.height(14.dp)) {
        repeat(9) { i ->
            val shape = 1f - kotlin.math.abs(i - 4) / 6f
            Box(
                Modifier
                    .width(3.dp)
                    .height((3 + 11 * level * shape).dp)
                    .background(LogoMotion.STEEL.copy(alpha = if (level > 0f) 1f else 0.4f), RoundedCornerShape(2.dp)),
            )
        }
    }
}

/** The captions fade out at the top, as they scroll off under the logo. */
private fun Modifier.fadeTop() = graphicsLayer(compositingStrategy = CompositingStrategy.Offscreen).drawWithContent {
    drawContent()
    drawRect(Brush.verticalGradient(0f to Color.Transparent, 0.3f to Color.Black), blendMode = BlendMode.DstIn)
}

/** The watch's own settings: the voice, and how a talk listens. */
@Composable
fun SettingsScreen(voice: Boolean, mode: WatchSettings.Mode, onVoice: (Boolean) -> Unit, onMode: (WatchSettings.Mode) -> Unit, onDone: () -> Unit) {
    val list = rememberLazyListState()
    val crown = remember { FocusRequester() }
    LaunchedEffect(Unit) { crown.requestFocus() }
    LazyColumn(
        state = list,
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black)
            .rotaryScrollable(RotaryScrollableDefaults.behavior(scrollableState = list), focusRequester = crown)
            .padding(horizontal = 20.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(6.dp, Alignment.CenterVertically),
    ) {
        item { Spacer(Modifier.height(20.dp)) }
        item { Text("Settings", color = Tokens.TEXT, fontSize = 15.sp) }
        item {
            SwitchButton(checked = voice, onCheckedChange = onVoice, modifier = Modifier.fillMaxWidth(), label = { Text("Spoken replies") })
        }
        item {
            SwitchButton(
                checked = mode == WatchSettings.Mode.LISTEN,
                onCheckedChange = { onMode(if (it) WatchSettings.Mode.LISTEN else WatchSettings.Mode.TAP) },
                modifier = Modifier.fillMaxWidth(),
                label = { Text("Keep listening") },
                secondaryLabel = { Text(if (mode == WatchSettings.Mode.LISTEN) "After each reply" else "Tap for each question") },
            )
        }
        item { Button(onClick = onDone) { Text("Done") } }
        item { Spacer(Modifier.height(20.dp)) }
    }
}

/** A screen of the pairing: the logo, a title, a line, and one button at most. */
@Composable
fun Message(title: String, body: String, button: String? = null, problem: Boolean = false, onButton: () -> Unit = {}) {
    LazyColumn(
        Modifier
            .fillMaxSize()
            .background(Color.Black)
            .padding(horizontal = 24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(6.dp, Alignment.CenterVertically),
    ) {
        item { Logo(if (problem) TalkUi.Phase.OFFLINE else TalkUi.Phase.IDLE, Modifier.size(40.dp)) }
        item { Text(title, color = Tokens.TEXT, fontSize = 15.sp, textAlign = TextAlign.Center) }
        item {
            Text(
                body,
                color = if (problem) LogoMotion.ROSE else Tokens.TEXT_2,
                fontSize = 12.sp,
                textAlign = TextAlign.Center,
                modifier = if (problem) Modifier.background(Tokens.ROSE_TINT, RoundedCornerShape(12.dp)).padding(8.dp) else Modifier,
            )
        }
        if (button != null) item { Button(onClick = onButton) { Text(button) } }
    }
}

/** The six words to compare with Settings → Devices, as a phone shows them after its scan. */
@Composable
fun Words(words: List<String>, onDone: () -> Unit) {
    Message(
        title = "Check the words",
        body = "Settings → Devices on the box shows six words. They should be these:\n\n" +
            words.chunked(3).joinToString("\n") { it.joinToString(" · ") },
        button = "They match",
        onButton = onDone,
    )
}
