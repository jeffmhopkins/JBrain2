// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.animation.ValueAnimator
import android.annotation.SuppressLint
import android.content.Context
import android.graphics.drawable.GradientDrawable
import android.text.TextUtils
import android.util.TypedValue
import android.view.View
import android.view.Gravity
import android.view.ViewGroup
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.ExtractedTextRequest
import androidx.core.graphics.ColorUtils
import helium314.keyboard.event.HapticEvent
import helium314.keyboard.keyboard.internal.keyboard_parser.floris.KeyCode
import helium314.keyboard.latin.common.ColorType
import helium314.keyboard.latin.utils.ToolbarKey
import helium314.keyboard.latin.common.Constants
import helium314.keyboard.latin.settings.Settings
import helium314.keyboard.latin.utils.prefs
import kotlin.math.roundToInt

/** The strip above the keys, when no word is being suggested: settings, the AI presets as icons
 * (a long press names one), the owner's own button, Undo and the mic. While listening every
 * button stays, and the mic lights up with a ring that grows with the voice; while a rewrite is
 * out, the tapped button lights and pulses until the text comes back. Laid over
 * HeliBoard's suggestion strip, which still shows while a word is typed (its pinned mic key opens
 * the same listening). */
@SuppressLint("ViewConstructor")
class JBrainBar(context: Context, private val ime: LatinIME, private val voice: JBrainVoice) : FrameLayout(context) {
    private val colors = Settings.getValues().mColors
    private val ink = colors.get(ColorType.KEY_TEXT)
    private val chipColor = colors.get(ColorType.FUNCTIONAL_KEY_BACKGROUND)
    // The bar is built afresh when the accent changes (the setting reloads the theme).
    private val accent = JBrainAi.accent(context.prefs())
    private val transcribing = JBrainAi.transcribing(accent)
    private var suggesting = false
    private var predicting = false
    private var peeking = false
    private var stripShown = true

    private val tools = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
    private val chips = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
    // A note too long for the bar scrolls across it rather than being cut off (owner, 2026-12-28:
    // "I can't read it all").
    private val toolNote = label().apply {
        ellipsize = TextUtils.TruncateAt.MARQUEE
        // Across once, then it goes on its own; a tap runs it across again from the start. (A
        // toast is no use here: from a keyboard on Android 13 it doesn't show, and it sits under it.)
        marqueeRepeatLimit = 1
        isSingleLine = true
        setOnClickListener {
            val words = text
            text = null
            text = words
            voice.noteAgain()
        }
    }
    // Something just copied, offered as one icon beside Clean up rather than a pill across the
    // whole strip, which hid the bar (owner, 2026-12-28). A tap pastes it, a long press drops it.
    private var pasteNow: (() -> Unit)? = null
    private var pasteDrop: (() -> Unit)? = null
    private val paste = icon(R.drawable.sym_keyboard_paste, R.string.jbrain_paste) {
        AudioAndHapticFeedbackManager.getInstance().performHapticFeedback(this, HapticEvent.KEY_PRESS)
        pasteNow?.invoke()
        offerPaste(null, null)
    }.apply {
        tooltipText = null
        visibility = GONE
        setOnLongClickListener {
            AudioAndHapticFeedbackManager.getInstance().performHapticFeedback(this, HapticEvent.KEY_PRESS)
            pasteDrop?.invoke()
            offerPaste(null, null)
            true
        }
    }
    private val undo = icon(R.drawable.ic_undo_rounded, R.string.jbrain_undo, plain = true) { voice.undo() }
    private val presets = mutableMapOf<String, View>()
    private var busy: View? = null
    // A breath rather than a spinner: the icon stays readable, so it is plain which one is working.
    private val pulse = ValueAnimator.ofFloat(1f, 0.45f).apply {
        duration = 600
        repeatMode = ValueAnimator.REVERSE
        repeatCount = ValueAnimator.INFINITE
        addUpdateListener { busy?.alpha = it.animatedValue as Float }
    }
    // ---- The mic connecting: a quarter of its ring going round ----

    private val arc = JBrainSpinner(accent.fill, accent.ring, dp(3f).toFloat())
    private val arcAsk = JBrainSpinner(accent.fill, accent.ring, dp(3f).toFloat())
    private val spinner = ValueAnimator.ofFloat(0f, 360f).apply {
        duration = 900
        repeatCount = ValueAnimator.INFINITE
        interpolator = android.view.animation.LinearInterpolator()
        addUpdateListener {
            val at = it.animatedValue as Float
            arc.turn(at)
            arcAsk.turn(at)
        }
    }

    // A buzz on start and stop, as a key gives: the owner's eyes are often off the screen while
    // talking. It follows the keyboard's own vibration setting.
    private val mic = round(R.drawable.sym_keyboard_voice_rounded, R.string.jbrain_mic) {
        AudioAndHapticFeedbackManager.getInstance().performHapticFeedback(this, HapticEvent.KEY_PRESS)
        voice.toggle()
    }

    // ---- Ask: a panel above the keys while open, as tall as it needs ----

    // Owner 2026-12-26, beside Gboard's Writing Tools: squeezed into the bar's one row, the box and
    // the recent asks were "really hard to see". The panel grows the strip above the keys instead.
    private var asking = false
    private var stripHeight = 0
    // A floating keyboard's own top, moved up while the panel is open so it grows upward.
    private var floatingTop = -1
    private val askPanel = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        // No padding at the right or the bottom: the last row is the bar's own, so its mic sits
        // where the bar's does.
        setPadding(dp(8f), dp(4f), 0, 0)
    }
    // The panel's last row, as tall as the bar and ending in the mic, which stays in the bar's spot
    // with Ask open, for the thumb that finds it there (owner, 2026-12-27).
    private val askBottom = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
    private val askAbout = TextView(context).apply {
        setTextColor(ColorUtils.setAlphaComponent(ink, 0xB3))
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
        maxLines = 1
        ellipsize = TextUtils.TruncateAt.END
    }
    private val recent = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
    private val recentScroll = HorizontalScrollView(context).apply {
        isHorizontalScrollBarEnabled = false
        addView(recent)
    }
    private val askMic = round(R.drawable.sym_keyboard_voice_rounded, R.string.jbrain_mic) {
        AudioAndHapticFeedbackManager.getInstance().performHapticFeedback(this, HapticEvent.KEY_PRESS)
        voice.toggle()
    }
    private val field = JBrainAskField(context, ime) { said -> if (asking) ask(said) }.apply {
        setTextColor(ink)
        setHintTextColor(ColorUtils.setAlphaComponent(ink, 0x99))
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 17f)
        setPadding(dp(18f), dp(12f), dp(18f), dp(12f))
        minHeight = dp(56f)
        hint = context.getString(R.string.jbrain_ask_hint)
        background = chipBackground(radius = 26f).apply { setStroke(dp(1f), ColorUtils.setAlphaComponent(ink, 0x33)) }
        // Landscape leaves little room above the keys for a tall box.
        if (resources.configuration.orientation == android.content.res.Configuration.ORIENTATION_LANDSCAPE) maxLines = 2
        addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
            // A line more or fewer as the ask wraps: the strip follows, after the text has laid out.
            override fun afterTextChanged(s: android.text.Editable?) {
                if (asking) post { if (asking) fit() }
            }
        })
    }

    init {
        colors.setBackground(this, ColorType.STRIP_BACKGROUND)
        JBrainUnseen.keep(this) // the Ask box's instruction is the owner's, not the autofill service's
        isClickable = true // nothing under it is tapped through it

        tools.addView(round(R.drawable.sym_keyboard_settings_rounded, R.string.jbrain_settings) {
            ime.onCodeInput(KeyCode.SETTINGS, Constants.NOT_A_COORDINATE, Constants.NOT_A_COORDINATE, false)
        })
        // Clean up sits just left of the mic, outside the buttons that scroll, under the thumb that
        // works the mic (owner, 2026-12-27).
        val pinned = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
        pinned.addView(paste)
        preset(JBrainVoice.CLEAN_UP, R.drawable.jbrain_ic_clean, R.string.jbrain_clean_up, pinned).apply {
            // Held on or off by a long press, in place of its name's tooltip: on, it runs on its
            // own each time dictation stops, and wears the accent's ring while it does.
            tooltipText = null
            setOnLongClickListener {
                AudioAndHapticFeedbackManager.getInstance().performHapticFeedback(this, HapticEvent.KEY_PRESS)
                voice.toggleAutoClean()
                true
            }
        }
        preset("shorten", R.drawable.jbrain_ic_shorten, R.string.jbrain_shorten)
        preset("formal", R.drawable.jbrain_ic_formal, R.string.jbrain_formal)
        // Read once: a change to them reloads the keyboard, which builds a new bar.
        JBrainAi.buttons(context.prefs()).forEachIndexed { i, mine -> own(i, mine) }
        // Ask: an instruction typed or said each time, for the highlighted text (or all of it).
        chip(context.getString(R.string.jbrain_ask)) { openAsk() }.also {
            it.contentDescription = context.getString(R.string.jbrain_ask_description)
            presets[ASK] = it
            chips.addView(it)
        }
        chips.addView(undo)
        val middle = FrameLayout(context)
        middle.addView(HorizontalScrollView(context).apply {
            isHorizontalScrollBarEnabled = false
            addView(chips)
        }, LayoutParams(MATCH_PARENT, MATCH_PARENT))
        middle.addView(toolNote, LayoutParams(MATCH_PARENT, MATCH_PARENT))
        tools.addView(middle, LinearLayout.LayoutParams(0, MATCH_PARENT, 1f))
        tools.addView(pinned)
        tools.addView(mic)

        addView(tools, LayoutParams(MATCH_PARENT, MATCH_PARENT))
        buildAskPanel()
        voice.asking = ::closeAsk
        voice.changed = ::draw
        draw()
    }

    /** The suggestion strip has words to offer (a word is being typed, or the cursor put on one):
     * it shows instead, the mic on or not (owner, 2026-12-27). Next-word guesses after a space
     * show instead too, as Gboard's do (owner, 2026-12-29), unless [predictionsGiveWay]. */
    fun suggesting(words: Boolean, predictions: Boolean = false) {
        suggesting = words
        predicting = predictions
        // A look at the bar over the words lasts until the next letter is typed, or the strip empties.
        if (words || !predictions) peeking = false
        draw()
    }

    /** The clipboard's suggestion, as the paste icon; null takes it down. */
    fun offerPaste(now: (() -> Unit)?, drop: (() -> Unit)?) {
        pasteNow = now
        pasteDrop = drop
        paste.visibility = if (now != null) VISIBLE else GONE
    }

    /** The strip's Clean up key, beside the mic while the words show: the bar's own Clean up, the
     * bar brought up over the words so its button's pulse shows it working, until a letter is typed. */
    fun cleanUp() {
        peek()
        voice.rewrite(JBrainVoice.CLEAN_UP)
    }

    /** Its long press, as on the bar's: Clean up held on, run each time dictation stops. The bar
     * comes up, as only its button wears the ring that says so. */
    fun toggleAutoClean() {
        voice.toggleAutoClean()
        peek()
    }

    /** The strip's bar key: the bar over the words or guesses, until the next letter is typed. */
    fun peek() {
        peeking = true
        draw()
    }

    /** Whether the next-word guesses are what shows, the bar under them. */
    fun predictionsShowing() = stripShown && !asking && predicting && !predictionsGiveWay()

    /** The bar keeps its place over the guesses in an empty box (Gboard's toolbar does), while
     * the mic is on or the box still hearing, and while it has a note to read. */
    private fun predictionsGiveWay() = peeking || voice.state != JBrainVoice.State.OFF || voice.transcribing > 0 ||
        voice.connecting || voice.note != null || ime.mInputLogic.mConnection.expectedSelectionStart <= 0

    /** The suggestion strip itself is up (not the emoji or clipboard strips in its place). */
    fun stripShown(now: Boolean) {
        // The emoji or clipboard view in its place would type, unseen, into the box.
        if (!now) closeAsk()
        stripShown = now
        draw()
    }

    fun draw() {
        val live = voice.state != JBrainVoice.State.OFF
        // Suggestions take its place, mic on or not, except while the Ask box is typed in: they would hide it.
        visibility = if (stripShown && (asking || peeking || (!suggesting && !predictionsShowing()))) VISIBLE else GONE
        val note = voice.note
        if (toolNote.text?.toString() != note) toolNote.text = note
        toolNote.visibility = if (note != null) VISIBLE else GONE
        // A marquee only runs on a selected view.
        toolNote.isSelected = note != null
        chips.visibility = if (note != null) INVISIBLE else VISIBLE
        undo.alpha = if (voice.canUndo()) 1f else 0.4f
        working(presets[voice.rewriting])
        ringClean()
        val look = if (voice.transcribing > 0) transcribing else accent
        if (voice.connecting) {
            spin(mic)
            spin(askMic)
        } else {
            spinner.cancel()
            lit(mic, look.takeIf { live || voice.transcribing > 0 }, if (voice.state == JBrainVoice.State.LISTENING) voice.level else 0f)
            lit(askMic, look.takeIf { live || voice.transcribing > 0 }, if (voice.state == JBrainVoice.State.LISTENING) voice.level else 0f)
        }
        stripMic()?.let { strip ->
            val on = look.takeIf { live || voice.transcribing > 0 || voice.connecting }
            if (on != null) {
                if (stripLit !== strip) {
                    stripLit = strip
                    stripPlain = strip.background
                }
                lit(strip, on, if (voice.state == JBrainVoice.State.LISTENING) voice.level else 0f)
            } else if (stripLit === strip) {
                // Its own pressed look back, and no filter over the tint the strip gave its icon.
                strip.background = stripPlain
                strip.clearColorFilter()
                stripLit = null
                stripPlain = null
            }
        }
    }

    private var stripLit: ImageButton? = null
    private var stripPlain: android.graphics.drawable.Drawable? = null

    /** The strip's own pinned mic, there in this bar's place while suggestions or a copied clip
     * show: it wears the bar mic's look, so the mic's state reads whatever the strip holds (owner,
     * 2026-12-27: "it also doesn't indicate the dictation is turned on"). */
    private fun stripMic(): ImageButton? =
        (parent as? ViewGroup)?.findViewById<ViewGroup>(R.id.pinned_keys)?.findViewWithTag<View>(ToolbarKey.VOICE) as? ImageButton

    private fun spin(button: ImageButton) {
        val ring = if (button === mic) arc else arcAsk
        if (button.background !== ring) button.background = ring
        button.setColorFilter(accent.icon)
        // Only once up, as the pulse: a bar never shown would never be told to stop.
        if (isAttachedToWindow && !spinner.isStarted) spinner.start()
    }

    // ---- Ask ----

    private fun buildAskPanel() {
        val head = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
        val titles = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(4f), 0, dp(8f), 0)
        }
        titles.addView(TextView(context).apply {
            text = context.getString(R.string.jbrain_ask_title)
            setTextColor(ink)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 20f)
            typeface = android.graphics.Typeface.DEFAULT_BOLD
        })
        titles.addView(askAbout)
        head.addView(titles, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        // Over Send, as wide, pointing down: it lowers the panel back to the bar (owner, 2026-12-27).
        head.addView(round(R.drawable.ic_arrow_left_rounded, R.string.jbrain_ask_close) { closeAsk() }.apply {
            background = chipBackground(radius = 20f)
            rotation = -90f
            layoutParams = LinearLayout.LayoutParams(dp(48f), dp(48f)).apply { marginStart = dp(4f) }
        })
        head.minimumHeight = dp(52f) // grows past it at a large font size rather than clip the line under the title
        askPanel.addView(head, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { marginEnd = dp(8f) })

        val box = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
        box.addView(field, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        box.addView(round(R.drawable.sym_keyboard_send_rounded, R.string.jbrain_ask_send) {
            field.onEditorAction(EditorInfo.IME_ACTION_SEND)
        }.apply {
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(accent.fill)
                setStroke(dp(1f), ColorUtils.setAlphaComponent(ink, 0x33)) // a pale accent on a light strip
            }
            setColorFilter(accent.icon)
            layoutParams = LinearLayout.LayoutParams(dp(48f), dp(48f)).apply { marginStart = dp(4f) }
        })
        askPanel.addView(box, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(6f); marginEnd = dp(8f) })
        askBottom.addView(recentScroll, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        askBottom.addView(askMic) // the bar's mic's own size and margins (round())
        askPanel.addView(askBottom, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(4f) })
        askPanel.visibility = GONE
        addView(askPanel, LayoutParams(MATCH_PARENT, WRAP_CONTENT))
    }

    /** A recent ask, on its own row and in full up to [RECENT_CHARS]: a tap sends it again. */
    private fun recentChip(said: String) = TextView(context).apply {
        text = said.take(RECENT_CHARS).let { if (it.length < said.length) "$it…" else it }
        contentDescription = said
        setTextColor(ink)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
        gravity = Gravity.CENTER
        maxLines = 1
        setPadding(dp(16f), 0, dp(16f), 0)
        background = GradientDrawable().apply {
            cornerRadius = dp(20f).toFloat()
            setColor(chipColor)
            setStroke(dp(1f), ColorUtils.setAlphaComponent(ink, 0x55))
        }
        layoutParams = LinearLayout.LayoutParams(WRAP_CONTENT, dp(40f)).apply { marginEnd = dp(8f) }
        setOnClickListener { ask(said) }
    }

    /** The strip above the keys at its own height, or as tall as the panel needs. Android is told
     * the new top of the keyboard from the strip's height (KeyboardSwitcher.updateInsets), so the
     * app above moves up for the panel. */
    private fun tall(on: Boolean) {
        val strip = parent as? View ?: return
        if (on) {
            if (strip.layoutParams.height > 0) stripHeight = strip.layoutParams.height
            askBottom.layoutParams = askBottom.layoutParams.apply { height = if (stripHeight > 0) stripHeight else WRAP_CONTENT }
            return fit()
        }
        strip.layoutParams = strip.layoutParams.apply { height = stripHeight }
        layoutParams = layoutParams?.apply { height = MATCH_PARENT }
        floating()?.let { (root, lp) ->
            if (floatingTop >= 0) root.layoutParams = lp.apply { topMargin = floatingTop }
        }
        floatingTop = -1
    }

    // A height in pixels, measured, not WRAP_CONTENT: the suggestion strip under the panel would
    // wrap to the whole window and push the keys off it.
    private fun fit() {
        val strip = parent as? View ?: return
        val width = strip.width.takeIf { it > 0 } ?: resources.displayMetrics.widthPixels
        askPanel.measure(MeasureSpec.makeMeasureSpec(width, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED))
        val high = maxOf(stripHeight, askPanel.measuredHeight)
        if (strip.layoutParams.height == high) return
        strip.layoutParams = strip.layoutParams.apply { height = high }
        layoutParams = layoutParams?.apply { height = high }
        // A floating keyboard is placed by its top: grown downward it could leave the screen.
        floating()?.let { (root, lp) ->
            if (floatingTop < 0) floatingTop = lp.topMargin
            root.layoutParams = lp.apply { topMargin = maxOf(0, floatingTop - (high - stripHeight)) }
        }
    }

    private fun floating(): Pair<View, MarginLayoutParams>? {
        if (!Settings.getValues().mIsFloatingKeyboard) return null
        // Placed by FloatingKeyboardUtils.setFloating on the InputView, the strip's frame's parent.
        val root = generateSequence(parent) { it.parent }.firstOrNull { it is InputView } as? View ?: return null
        val lp = root.layoutParams as? MarginLayoutParams ?: return null
        return root to lp
    }

    private fun openAsk() {
        if (voice.rewriting != null || asking || voice.refusesHere()) return
        val app = ime.jbrainAppConnection() ?: return
        val selected = app.getSelectedText(0)?.toString().orEmpty()
        val lines = selected.trimEnd('\n').count { it == '\n' } + 1
        val empty = selected.isEmpty() && app.getExtractedText(ExtractedTextRequest(), 0)?.text?.isBlank() == true
        askAbout.text = when {
            empty -> context.getString(R.string.jbrain_ask_about_empty)
            selected.isEmpty() -> context.getString(R.string.jbrain_ask_about_all)
            lines > 1 -> context.getString(R.string.jbrain_ask_about_lines, lines)
            else -> context.getString(R.string.jbrain_ask_about_selection)
        }
        field.text.clear()
        recent.removeAllViews()
        JBrainAskRecent.all(context.prefs()).forEach { recent.addView(recentChip(it)) }
        recentScroll.visibility = if (recent.childCount > 0) VISIBLE else INVISIBLE
        // A phrase still coming would land in the box, not where it was said.
        voice.crossing()
        asking = true
        tools.visibility = GONE
        askPanel.visibility = VISIBLE
        tall(true)
        field.requestFocus()
        ime.jbrainAskInto(field.connection(), 0, 0)
        draw()
    }

    private fun closeAsk() {
        if (!asking) return
        asking = false
        voice.crossing()
        ime.jbrainAskInto(null, 0, 0)
        askPanel.visibility = GONE
        tools.visibility = VISIBLE
        tall(false)
        draw()
    }

    private fun ask(said: String) {
        if (said.isEmpty()) return
        closeAsk()
        JBrainAskRecent.add(context.prefs(), said)
        // As the owner's own buttons go: the box follows the instruction on the highlighted text,
        // and puts it back only if that text is still there as it was.
        voice.rewrite(CUSTOM, said, ASK, writes = true)
    }

    private fun preset(key: String, icon: Int, name: Int, into: LinearLayout = chips): View {
        val button = icon(icon, name) { voice.rewrite(key) }
        presets[key] = button
        into.addView(button)
        return button
    }

    /** One of the owner's own buttons, by its initials; a long press opens it to change, copy or
     * start a new one (JBrainButtonActivity), so it has no tooltip of its own. */
    private fun own(i: Int, mine: JBrainAi.Button) {
        val key = "$CUSTOM:$i"
        val button = chip(initials(mine.name)) { voice.rewrite(CUSTOM, mine.instruction, key) }
        button.contentDescription = mine.name
        button.setOnLongClickListener {
            // Opening it takes the keyboard from this field, which would drop words still coming and
            // a rewrite still out: it waits for them.
            if (voice.transcribing > 0 || voice.rewriting != null) return@setOnLongClickListener false
            JBrainButtonActivity.open(context, i)
            true
        }
        presets[key] = button
        chips.addView(button)
    }

    // Clean up's look while held on, kept so the meter's redraws don't build a new one each time.
    private var cleanLook: android.graphics.drawable.Drawable? = null
    private var cleanOn = false

    private fun ringClean() {
        val clean = presets[JBrainVoice.CLEAN_UP] ?: return
        if (clean == busy) return
        val on = JBrainAi.autoClean(context.prefs())
        if (on == cleanOn && clean.background === cleanLook) return
        cleanOn = on
        cleanLook = chipBackground(ring = accent.fill.takeIf { on })
        clean.background = cleanLook
    }

    /** Lights [now] (the button whose rewrite is out) and puts the one before it back. */
    private fun working(now: View?) {
        if (now == busy) return
        busy?.let { done ->
            done.alpha = 1f
            done.background = chipBackground()
            (done as? ImageButton)?.setColorFilter(ink)
            (done as? TextView)?.setTextColor(ink)
        }
        busy = now
        if (now == null) return pulse.cancel()
        now.background = chipBackground(accent.fill)
        (now as? ImageButton)?.setColorFilter(accent.icon)
        (now as? TextView)?.setTextColor(accent.icon)
        // Only once up: a bar replaced before it ever showed would never be told to stop.
        if (isAttachedToWindow) pulse.start()
    }

    // A bar taken down mid-rewrite must not leave the pulse running; the next one picks it up again.
    override fun onDetachedFromWindow() {
        super.onDetachedFromWindow()
        working(null)
        spinner.cancel()
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        working(null) // drawn again from the voice's state, so a rewrite already out pulses now
        draw()
    }

    /** The mic lit while it listens, its ring growing with the voice: thin in silence, wide when
     * talking, so the three (off, listening, hearing) read apart at a glance. While what was said
     * is still at the box being heard it takes [transcribing]'s color, as the watch turns amber. */
    private fun lit(button: ImageButton, look: JBrainAi.Accent?, level: Float) {
        val ring = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor(look?.fill ?: 0)
            // Up to most of the margin round the icon, so the ring visibly breathes with the voice.
            if (look != null) setStroke(dp(1f + 7f * level), look.ring)
        }
        button.background = ring
        button.setColorFilter(look?.icon ?: ink)
    }

    private fun label() = TextView(context).apply {
        setTextColor(ink)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
        gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(8f), 0, dp(8f), 0)
        maxLines = 1
        ellipsize = TextUtils.TruncateAt.END
    }

    private fun chipBackground(fill: Int = chipColor, radius: Float = 7f, ring: Int? = null) = GradientDrawable().apply {
        cornerRadius = dp(radius).toFloat() // 7: the keys' own corner
        setColor(fill)
        if (ring != null) setStroke(dp(2f), ring)
    }

    private fun chip(words: String, tapped: () -> Unit) = TextView(context).apply {
        text = words
        setTextColor(ink)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
        typeface = android.graphics.Typeface.DEFAULT_BOLD
        gravity = Gravity.CENTER
        minWidth = dp(44f)
        setPadding(dp(8f), 0, dp(8f), 0)
        background = chipBackground()
        layoutParams = LinearLayout.LayoutParams(WRAP_CONTENT, dp(34f)).apply { marginStart = dp(4f); marginEnd = dp(2f) }
        setOnClickListener { tapped() }
    }

    /** An AI button as an icon; a long press names it (Android's tooltip, which leaves the bar
     * as it is). */
    private fun icon(icon: Int, name: Int, plain: Boolean = false, tapped: () -> Unit) = ImageButton(context).apply {
        setImageResource(icon)
        contentDescription = context.getString(name)
        setColorFilter(ink)
        background = if (plain) null else chipBackground()
        scaleType = android.widget.ImageView.ScaleType.CENTER
        layoutParams = LinearLayout.LayoutParams(dp(44f), dp(34f)).apply { marginStart = dp(4f); marginEnd = dp(2f) }
        setOnClickListener { tapped() }
        tooltipText = context.getString(name)
    }

    private fun round(icon: Int, description: Int, tapped: () -> Unit) = ImageButton(context).apply {
        setImageResource(icon)
        contentDescription = context.getString(description)
        setColorFilter(ink)
        background = null
        scaleType = android.widget.ImageView.ScaleType.CENTER_INSIDE
        setPadding(dp(8f), dp(8f), dp(8f), dp(8f))
        layoutParams = LinearLayout.LayoutParams(dp(40f), dp(40f)).apply { marginStart = dp(2f); marginEnd = dp(2f) }
        setOnClickListener { tapped() }
    }

    private fun dp(n: Float) = (n * resources.displayMetrics.density).roundToInt()

    private companion object {
        const val CUSTOM = "custom"
        const val ASK = "ask"
        const val RECENT_CHARS = 40

        /** A short name as it is; a longer one as its first two letters ("Spanish": "SP"), counted
         * as the eye counts them, so a flag or an emoji is never cut in half. */
        fun initials(name: String): String {
            val shown = java.text.BreakIterator.getCharacterInstance().apply { setText(name) }
            val ends = generateSequence(shown.first()) { shown.next().takeIf { it != java.text.BreakIterator.DONE } }.toList()
            val count = ends.size - 1
            return if (count <= 3) name else name.substring(0, ends[2]).uppercase()
        }
    }
}
