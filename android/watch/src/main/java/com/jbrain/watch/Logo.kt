package com.jbrain.watch

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import kotlin.math.PI
import kotlin.math.cos

/** The JBrain logo (`frontend/public/favicon.svg` without its tile), drawn so each part can move as
 * mock D has it: listening, the branch tips glow in turn and the core breathes; thinking, an amber
 * spark runs out along each branch; speaking, green, the long branch pulsing with the words;
 * offline, rose and dim. The same shape is `res/drawable/jbrain_logo.xml` for the icon, the
 * complication and the tile. [tint] is for a ground the state's own colour would not show on: the
 * solid disc while listening, the grey of a pause. */
@Composable
fun Logo(phase: TalkUi.Phase, modifier: Modifier = Modifier, tint: Color? = null) {
    val period = when (phase) {
        TalkUi.Phase.LISTENING -> 1300
        TalkUi.Phase.THINKING -> 1200
        TalkUi.Phase.SPEAKING -> 450
        else -> 1000
    }
    val t by rememberInfiniteTransition(label = "logo").animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(period, easing = LinearEasing)),
        label = "t",
    )
    val color = tint ?: LogoMotion.color(phase)
    Canvas(modifier) {
        val unit = size.minDimension / 64f
        fun at(x: Float, y: Float) = Offset(x * unit, y * unit)
        val overall = LogoMotion.overall(phase)
        LogoShape.branches.forEachIndexed { i, branch ->
            val a = overall * LogoMotion.branch(phase, i, t)
            for ((from, to) in branch) {
                drawLine(color.copy(alpha = a), at(from.first, from.second), at(to.first, to.second), 3.4f * unit, StrokeCap.Round)
            }
        }
        drawCircle(color.copy(alpha = overall), 8f * unit * LogoMotion.core(phase, t), at(32f, 32f))
        LogoShape.tips.forEach { (x, y, r, group) ->
            drawCircle(color.copy(alpha = overall * LogoMotion.tip(phase, group, t)), r * unit, at(x, y))
        }
    }
}

/** The logo's lines and dots, in the favicon's 64-unit box. */
object LogoShape {
    private fun p(x: Int, y: Int) = x.toFloat() to y.toFloat()

    /** Four branches, the last the long one ("the axon") that pulses while jerv speaks. */
    val branches: List<List<Pair<Pair<Float, Float>, Pair<Float, Float>>>> = listOf(
        listOf(p(29, 27) to p(22, 15), p(22, 15) to p(17, 9), p(22, 15) to p(26, 8)),
        listOf(p(25, 31) to p(13, 25), p(13, 25) to p(7, 21), p(13, 25) to p(9, 29)),
        listOf(p(27, 38) to p(16, 46), p(16, 46) to p(10, 50), p(16, 46) to p(15, 54)),
        listOf(p(40, 32) to p(54, 32), p(54, 32) to p(59, 27), p(54, 32) to p(59, 37)),
    )

    data class Tip(val x: Float, val y: Float, val r: Float, val branch: Int)

    val tips = listOf(
        Tip(17f, 9f, 2.4f, 0), Tip(26f, 8f, 2.4f, 0),
        Tip(7f, 21f, 2.4f, 1), Tip(9f, 29f, 2.4f, 1),
        Tip(10f, 50f, 2.4f, 2), Tip(15f, 54f, 2.4f, 2),
        Tip(59f, 27f, 2.7f, 3), Tip(59f, 37f, 2.7f, 3),
    )
}

/** How bright each part is at [t] through the state's cycle: mock D's CSS keyframes, as numbers. */
object LogoMotion {
    val STEEL = Color(0xFF7FA7C9)
    val AMBER = Color(0xFFC9A36A)
    val GREEN = Color(0xFF8FBC9A)
    val ROSE = Color(0xFFCF8A8F)

    fun color(phase: TalkUi.Phase) = when (phase) {
        TalkUi.Phase.THINKING -> AMBER
        TalkUi.Phase.SPEAKING -> GREEN
        TalkUi.Phase.OFFLINE -> ROSE
        else -> STEEL
    }

    fun overall(phase: TalkUi.Phase) = when (phase) {
        TalkUi.Phase.IDLE -> 0.85f
        TalkUi.Phase.OFFLINE -> 0.7f
        else -> 1f
    }

    /** Thinking: each branch lit in turn, a quarter of the cycle apart. */
    fun branch(phase: TalkUi.Phase, index: Int, t: Float): Float = when (phase) {
        TalkUi.Phase.THINKING -> spark(frac(t - index * 0.25f))
        TalkUi.Phase.SPEAKING -> if (index == 3) pulse(t) else 1f
        else -> 1f
    }

    fun tip(phase: TalkUi.Phase, branch: Int, t: Float): Float = when (phase) {
        TalkUi.Phase.LISTENING -> 0.35f + 0.65f * wave(frac(t - branch * 0.115f))
        TalkUi.Phase.THINKING -> spark(frac(t - branch * 0.25f))
        TalkUi.Phase.SPEAKING -> if (branch == 3) pulse(t) else 1f
        TalkUi.Phase.OFFLINE -> 0.3f
        TalkUi.Phase.IDLE -> 1f
    }

    /** Listening, the core breathes up to 12% larger. */
    fun core(phase: TalkUi.Phase, t: Float): Float = if (phase == TalkUi.Phase.LISTENING) 1f + 0.12f * wave(t) else 1f

    /** 0 at the ends of the cycle, 1 halfway. */
    private fun wave(t: Float) = (0.5 - 0.5 * cos(2 * PI * t)).toFloat()

    /** From 1 down to 0.35 and back, as the long branch does with the words. */
    private fun pulse(t: Float) = 1f - 0.65f * wave(t)

    /** The CSS spark: dim, up to full at 15%, back down by 40%. */
    private fun spark(t: Float) = when {
        t < 0.15f -> 0.25f + 0.75f * t / 0.15f
        t < 0.4f -> 1f - 0.75f * (t - 0.15f) / 0.25f
        else -> 0.25f
    }

    private fun frac(x: Float) = x - kotlin.math.floor(x)
}
