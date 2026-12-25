// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.view.View
import kotlin.math.max

/** The voice as it comes in, for [JBrainBar] while listening: the last couple of seconds of
 * loudness as bars, newest at the right, so the owner can see the mic is hearing them and how well. */
class JBrainWave(context: Context, color: Int) : View(context) {
    private val levels = FloatArray(BARS)
    private var newest = 0
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        this.color = color
        strokeCap = Paint.Cap.ROUND
    }

    fun add(level: Float) {
        newest = (newest + 1) % BARS
        levels[newest] = level
        invalidate()
    }

    fun clear() {
        levels.fill(0f)
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        val step = width / BARS.toFloat()
        paint.strokeWidth = step * 0.55f
        val mid = height / 2f
        val most = height * 0.42f
        for (i in 0 until BARS) {
            val level = levels[(newest + 1 + i) % BARS]
            // Never flat: a still line reads as a broken mic, a small one as a quiet room.
            val half = max(paint.strokeWidth / 2, most * level)
            val x = step * (i + 0.5f)
            canvas.drawLine(x, mid - half, x, mid + half, paint)
        }
    }

    private companion object {
        const val BARS = 36
    }
}
