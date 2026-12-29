package com.jbrain.app.homewidget

import android.app.Activity
import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Intent
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.util.TypedValue
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.jbrain.app.App
import com.jbrain.app.R

/** Which library widget a JBrain home-screen widget shows: Android opens this when the owner adds
 * one, and again from the widget's long-press menu (*Reconfigure*). The library comes from the box. */
class HomeWidgetPick : Activity() {
    private var widgetId = AppWidgetManager.INVALID_APPWIDGET_ID
    private lateinit var list: LinearLayout
    private lateinit var status: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        widgetId = intent.getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID)
        // Backing out leaves no widget behind.
        setResult(RESULT_CANCELED, Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId))
        // The picker must be exported for the launcher, so another app could open it; only one of
        // this app's own widgets may be set up here.
        val provider = AppWidgetManager.getInstance(this).getAppWidgetInfo(widgetId)?.provider
        if (provider != ComponentName(this, HomeWidget::class.java)) return finish()
        setTitle(R.string.home_widget_pick_title)
        val pad = dp(20)
        list = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(pad, pad, pad, pad) }
        list.addView(text(getString(R.string.home_widget_pick_title), 22f, R.color.text).apply { setPadding(0, 0, 0, dp(6)) })
        list.addView(text(getString(R.string.home_widget_pick_hint), 14f, R.color.text_2).apply { setPadding(0, 0, 0, dp(16)) })
        status = text(getString(R.string.home_widget_loading), 15f, R.color.text_2)
        list.addView(status)
        val scroll = ScrollView(this).apply { addView(list) }
        scroll.setOnApplyWindowInsetsListener { v, insets ->
            val bars = insets.getInsets(android.view.WindowInsets.Type.systemBars())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }
        setContentView(scroll)
        load()
    }

    private fun load() {
        val site = (application as App).ownerSite
        Thread {
            val items = runCatching { site.call("POST", HomeWidgets.LIST, "{}") }
                .getOrNull()?.takeIf { it.status == 200 }?.let { HomeWidgets.items(it.body) }
            runOnUiThread { if (!isFinishing) show(items) }
        }.start()
    }

    private fun show(items: List<HomeWidgets.Item>?) {
        when {
            items == null -> status.setText(R.string.home_widget_unreachable)
            items.isEmpty() -> status.setText(R.string.home_widget_library_empty)
            else -> {
                list.removeView(status)
                val current = HomeWidgetStore(this).shown(widgetId)?.itemId
                items.forEach { list.addView(row(it, it.id == current)) }
            }
        }
    }

    private fun row(item: HomeWidgets.Item, current: Boolean): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(16), dp(14), dp(16), dp(14))
        minimumHeight = dp(56)
        background = GradientDrawable().apply {
            cornerRadius = dp(12).toFloat()
            setColor(getColor(R.color.surface))
            setStroke(dp(1), getColor(if (current) R.color.steel else R.color.border))
        }
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            .apply { bottomMargin = dp(10) }
        addView(text(item.title, 16f, R.color.text))
        if (item.topic.isNotBlank()) addView(text(item.topic, 13f, R.color.text_2))
        isClickable = true
        setOnClickListener { pick(item) }
    }

    private fun pick(item: HomeWidgets.Item) {
        HomeWidgetStore(this).pick(widgetId, item)
        HomeWidget.draw(this, widgetId, note = getString(R.string.home_widget_refreshing))
        HomeWidget.schedule(this, widgetId, tapped = true)
        setResult(RESULT_OK, Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId))
        finish()
    }

    private fun text(value: String, size: Float, color: Int) = TextView(this).apply {
        text = value
        setTextSize(TypedValue.COMPLEX_UNIT_SP, size)
        setTextColor(getColor(color))
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()
}
