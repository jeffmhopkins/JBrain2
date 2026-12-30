package com.jbrain.app.homewidget

import android.app.PendingIntent
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.PersistableBundle
import android.view.View
import android.widget.RemoteViews
import androidx.core.graphics.scale
import com.jbrain.app.App
import com.jbrain.app.MainActivity
import com.jbrain.app.R
import com.jbrain.app.Trail

/** A JBrain widget on the home screen: one widget from the box's widget library, as its newest
 * picture, with what it is and when it was drawn under it (WIDGETS_PLAN.md W5). The picture is the
 * one the library page draws, so a countdown in it moves only when it is drawn again: on Android's
 * own update (every 30 minutes at the most often) and on the refresh button. */
class HomeWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        for (id in ids) {
            runCatching { draw(context, id) }
            schedule(context, id, tapped = false)
        }
    }

    override fun onReceive(context: Context, intent: Intent) {
        super.onReceive(context, intent)
        if (intent.action != REFRESH) return
        val id = intent.getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID)
        if (id == AppWidgetManager.INVALID_APPWIDGET_ID) return
        runCatching { draw(context, id, note = context.getString(R.string.home_widget_refreshing)) }
        schedule(context, id, tapped = true)
    }

    override fun onDeleted(context: Context, ids: IntArray) {
        val store = HomeWidgetStore(context)
        val jobs = context.getSystemService(JobScheduler::class.java)
        for (id in ids) {
            store.forget(id)
            jobs.cancel(JOB_BASE + id)
        }
    }

    companion object {
        const val REFRESH = "com.jbrain.app.homewidget.REFRESH"
        // JobScheduler ids are app-wide; this block is the home widgets' alone.
        private const val JOB_BASE = 0x4A570000
        // The longest side a picture is drawn at: sharp on a phone-wide widget.
        private const val MAX_SIDE = 1280

        fun schedule(context: Context, widgetId: Int, tapped: Boolean) {
            val job = JobInfo.Builder(JOB_BASE + widgetId, ComponentName(context, HomeWidgetJob::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setExtras(PersistableBundle().apply { putInt(HomeWidgetJob.WIDGET, widgetId) })
                // A tap is the owner waiting on it; Android's own update can wait for a good moment.
                .setExpedited(tapped)
                .build()
            context.getSystemService(JobScheduler::class.java).schedule(job)
        }

        /** Paints the widget from what the phone holds: the last picture and the footer, or [note]
         * in place of the footer. */
        fun draw(context: Context, widgetId: Int, note: String? = null) {
            val store = HomeWidgetStore(context)
            val shown = store.shown(widgetId)
            val views = RemoteViews(context.packageName, R.layout.home_widget)
            // Android refuses an update whose bitmaps pass 1.5 screens of pixels; a third of a screen
            // leaves the launcher room and is still sharper than the widget is drawn.
            val screen = context.resources.displayMetrics
            val picture = store.png(widgetId)?.let { bitmap(it, screen.widthPixels.toLong() * screen.heightPixels / 3) }
            views.setViewVisibility(R.id.home_widget_picture, if (picture != null) View.VISIBLE else View.GONE)
            views.setViewVisibility(R.id.home_widget_empty, if (picture != null) View.GONE else View.VISIBLE)
            picture?.let { views.setImageViewBitmap(R.id.home_widget_picture, it) }
            val footer = when {
                note != null -> note
                shown == null -> context.getString(R.string.home_widget_unpicked)
                else -> HomeWidgets.footer(shown.title, shown.drawnAtMs, System.currentTimeMillis())
            }
            views.setTextViewText(R.id.home_widget_footer, footer)
            views.setTextViewText(
                R.id.home_widget_empty,
                context.getString(if (shown == null) R.string.home_widget_unpicked else R.string.home_widget_no_picture),
            )
            val open = if (shown == null) {
                Intent(context, HomeWidgetPick::class.java)
                    .putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            } else {
                Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            val tapOpen = PendingIntent.getActivity(context, widgetId, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            views.setOnClickPendingIntent(R.id.home_widget_picture, tapOpen)
            views.setOnClickPendingIntent(R.id.home_widget_empty, tapOpen)
            val refresh = Intent(context, HomeWidget::class.java)
                .setAction(REFRESH)
                .putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId)
            views.setOnClickPendingIntent(
                R.id.home_widget_refresh,
                PendingIntent.getBroadcast(context, widgetId, refresh, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT),
            )
            views.setViewVisibility(R.id.home_widget_refresh, if (shown == null) View.GONE else View.VISIBLE)
            AppWidgetManager.getInstance(context).updateAppWidget(widgetId, views)
        }

        private fun bitmap(png: ByteArray, maxPixels: Long): Bitmap? {
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(png, 0, png.size, bounds)
            val longest = maxOf(bounds.outWidth, bounds.outHeight)
            if (longest <= 0) return null
            var sample = 1
            while (longest / (sample * 2) >= MAX_SIDE) sample *= 2
            val decoded = BitmapFactory.decodeByteArray(png, 0, png.size, BitmapFactory.Options().apply { inSampleSize = sample })
                ?: return null
            val side = maxOf(decoded.width, decoded.height)
            val pixels = decoded.width.toLong() * decoded.height
            val scale = minOf(1f, MAX_SIDE.toFloat() / side, kotlin.math.sqrt(maxPixels.toFloat() / pixels))
            if (scale >= 1f) return decoded
            return decoded.scale((decoded.width * scale).toInt(), (decoded.height * scale).toInt())
        }
    }
}

/** Asks the box for a home widget's picture off the main thread: a refresh (the item run, as the
 * library page's Refresh runs it) for Android's update and the refresh button alike. */
class HomeWidgetJob : JobService() {
    override fun onStartJob(params: JobParameters): Boolean {
        val widgetId = params.extras.getInt(WIDGET, AppWidgetManager.INVALID_APPWIDGET_ID)
        val shown = HomeWidgetStore(this).shown(widgetId) ?: return false
        Thread {
            try {
                runCatching { fetch(widgetId, shown.itemId) }
                    .onFailure { Trail.of(this).note("widget.home", "ok" to false, "error" to it.javaClass.simpleName) }
                // Drawn whatever came back: a box out of reach leaves the old picture, whose time says how old it is.
                runCatching { HomeWidget.draw(this, widgetId) }
            } finally {
                jobFinished(params, false)
            }
        }.start()
        return true
    }

    private fun fetch(widgetId: Int, itemId: String) {
        val answer = (application as App).ownerSite.call(
            "POST", HomeWidgets.refreshPath(itemId), "{}", HomeWidgets.MAX_REPLY, HomeWidgets.REFRESH_TIMEOUT_MS,
        )
        Trail.of(this).note("widget.home", "ok" to (answer.status == 200), "status" to answer.status)
        val store = HomeWidgetStore(this)
        // Removed from the library: the widget goes back to asking which one to show.
        if (HomeWidgets.removed(answer.status, answer.body)) store.forget(widgetId)
        if (answer.status != 200) return
        // Kept only if the widget still shows this item: it may have been removed or re-picked meanwhile.
        if (store.shown(widgetId)?.itemId != itemId) return
        HomeWidgets.picture(answer.body)?.let { store.drew(widgetId, it) }
    }

    override fun onStopJob(params: JobParameters): Boolean = true

    companion object {
        const val WIDGET = "widget"
    }
}
