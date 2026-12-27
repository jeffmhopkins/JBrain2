// SPDX-License-Identifier: GPL-3.0-only
package helium314.keyboard.latin

import android.graphics.Canvas
import android.graphics.ColorFilter
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.RectF
import android.graphics.drawable.Drawable

/** The mic's background while it connects: its lit circle with a quarter of the ring going round,
 * so a tap that hasn't reached the mic yet is plainly still trying. */
class JBrainSpinner(fill: Int, ring: Int, private val width: Float) : Drawable() {
    private val disc = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = fill }
    private val arc = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ring
        style = Paint.Style.STROKE
        strokeWidth = width
        strokeCap = Paint.Cap.ROUND
    }
    private val box = RectF()
    private var angle = 0f

    fun turn(to: Float) {
        angle = to
        invalidateSelf()
    }

    override fun draw(canvas: Canvas) {
        val b = bounds
        val r = minOf(b.width(), b.height()) / 2f
        canvas.drawCircle(b.exactCenterX(), b.exactCenterY(), r, disc)
        val inset = width / 2
        box.set(b.exactCenterX() - r + inset, b.exactCenterY() - r + inset, b.exactCenterX() + r - inset, b.exactCenterY() + r - inset)
        canvas.drawArc(box, angle - 90f, 90f, false, arc)
    }

    override fun setAlpha(alpha: Int) {
        disc.alpha = alpha
        arc.alpha = alpha
    }

    override fun setColorFilter(colorFilter: ColorFilter?) {
        disc.colorFilter = colorFilter
        arc.colorFilter = colorFilter
    }

    @Deprecated("Deprecated in Java")
    override fun getOpacity() = PixelFormat.TRANSLUCENT
}
