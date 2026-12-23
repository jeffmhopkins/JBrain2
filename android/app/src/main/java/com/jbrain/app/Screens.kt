package com.jbrain.app

import android.content.Context
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.camera.view.PreviewView

/** The app's own few screens, camera first (docs/mocks/android-pairing/, version A): a sheet at the
 * bottom that says one thing, with the camera or nothing above it. */
class Screens(private val context: Context) {
    class Action(val label: Int, val quiet: Boolean = false, val run: () -> Unit)

    /** The camera fills the top; [sheet] below it says what to do or what went wrong. */
    fun scan(camera: PreviewView, title: Int, body: Int, vararg actions: Action): View =
        column().apply {
            addView(
                FrameLayout(context).apply {
                    addView(camera, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
                    addView(frame(), FrameLayout.LayoutParams(dp(240), dp(240), Gravity.CENTER))
                },
                LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f),
            )
            addView(sheet(title, body, actions.toList()))
        }

    /** Says something else on a screen that is up, so the camera on it isn't disturbed. */
    fun say(screen: View, title: Int, body: Int) {
        screen.findViewWithTag<TextView>(TITLE).setText(title)
        screen.findViewWithTag<TextView>(BODY).setText(body)
    }

    /** The phone's own words, for the owner to compare with Settings. */
    fun words(words: List<String>, startOver: () -> Unit): View =
        column(Gravity.BOTTOM).apply {
            addView(
                sheet(R.string.words_title, R.string.words_body, emptyList()).apply {
                    words.forEach { word ->
                        addView(
                            text(word, 22f, R.color.green).apply {
                                typeface = Typeface.MONOSPACE
                                background = shape(R.color.surface_2, 10, R.color.border)
                                setPadding(dp(16), dp(9), dp(16), dp(9))
                            },
                            below(8),
                        )
                    }
                    addView(text(context.getString(R.string.words_wait), 14f, R.color.text_2), below(16))
                    addView(button(Action(R.string.words_cancel, quiet = true, run = startOver)), below(12))
                },
            )
        }

    fun message(title: Int, body: Int, vararg actions: Action): View =
        column(Gravity.BOTTOM).apply { addView(sheet(title, body, actions.toList())) }

    /** [message] with a line to type a web address in, handed to [go] by its button or the keyboard's. */
    fun address(title: Int, body: Int, known: String, label: Int, go: (String) -> Unit, vararg more: Action): View {
        val field = EditText(context).apply {
            setText(known)
            hint = context.getString(R.string.address_hint)
            contentDescription = context.getString(R.string.address_label)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            imeOptions = EditorInfo.IME_ACTION_GO
            textSize = 16f
            setTextColor(context.getColor(R.color.text))
            setHintTextColor(context.getColor(R.color.text_2))
            background = shape(R.color.surface_2, 10, R.color.border)
            setPadding(dp(14), dp(12), dp(14), dp(12))
            setOnEditorActionListener { _, action, _ ->
                (action == EditorInfo.IME_ACTION_GO).also { if (it) go(text.toString()) }
            }
        }
        return column(Gravity.BOTTOM).apply {
            addView(
                sheet(title, body, emptyList()).apply {
                    addView(field, below(14))
                    addView(button(Action(label) { go(field.text.toString()) }), below(12))
                    more.forEach { addView(button(it), below(12)) }
                },
            )
        }
    }

    private fun sheet(title: Int, body: Int, actions: List<Action>): LinearLayout =
        column().apply {
            background = shape(R.color.surface, 20, R.color.border)
            setPadding(dp(20), dp(20), dp(20), dp(20))
            addView(
                text(context.getString(title), 20f, R.color.text).apply {
                    tag = TITLE
                    typeface = Typeface.DEFAULT_BOLD
                    isAccessibilityHeading = true
                    accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
                },
            )
            addView(text(context.getString(body), 15f, R.color.text_2).apply { tag = BODY }, below(6))
            actions.forEach { addView(button(it), below(12)) }
        }

    private fun button(action: Action): Button =
        Button(context).apply {
            setText(action.label)
            isAllCaps = false
            textSize = 16f
            stateListAnimator = null
            setTextColor(context.getColor(if (action.quiet) R.color.text_2 else R.color.steel))
            background = shape(if (action.quiet) R.color.surface_2 else R.color.steel_tint, 12)
            minHeight = dp(48)
            setOnClickListener { action.run() }
        }

    private fun frame() = View(context).apply {
        background = GradientDrawable().apply {
            cornerRadius = dp(22).toFloat()
            setStroke(dp(3), 0xD9FFFFFF.toInt())
        }
    }

    private fun text(value: String, size: Float, color: Int) = TextView(context).apply {
        text = value
        textSize = size
        setTextColor(context.getColor(color))
    }

    private fun shape(fill: Int, radius: Int, line: Int? = null) = GradientDrawable().apply {
        setColor(context.getColor(fill))
        cornerRadius = dp(radius).toFloat()
        if (line != null) setStroke(dp(1), context.getColor(line))
    }

    private fun column(at: Int = Gravity.TOP) = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        gravity = at
    }

    private fun below(space: Int) = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(space) }

    private fun dp(value: Int) = (value * context.resources.displayMetrics.density).toInt()

    private companion object {
        const val TITLE = "title"
        const val BODY = "body"
    }
}
