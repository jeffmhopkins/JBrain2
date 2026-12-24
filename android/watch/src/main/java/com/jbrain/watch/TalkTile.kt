package com.jbrain.watch

import androidx.concurrent.futures.CallbackToFutureAdapter
import androidx.wear.protolayout.ActionBuilders
import androidx.wear.protolayout.ColorBuilders.argb
import androidx.wear.protolayout.DimensionBuilders.dp
import androidx.wear.protolayout.DimensionBuilders.sp
import androidx.wear.protolayout.LayoutElementBuilders
import androidx.wear.protolayout.ModifiersBuilders
import androidx.wear.protolayout.ResourceBuilders
import androidx.wear.protolayout.TimelineBuilders
import androidx.wear.tiles.RequestBuilders
import androidx.wear.tiles.TileBuilders
import androidx.wear.tiles.TileService
import com.google.common.util.concurrent.ListenableFuture

/** The tile: the last thing JBrain said, and two buttons, "Tap to talk" (one question, answered) and
 * "Listen" (listening on after each answer). A tile cannot hold the mic itself, so each opens the app
 * straight into its talk. Wear Widgets are the next step from tiles, and a tile still works where
 * they are not. */
class TalkTile : TileService() {
    // The image by resource id, which every tile renderer up to Wear OS 7 takes; protolayout's newer
    // inline images are for renderers this watch may not have yet.
    @Suppress("DEPRECATION")
    override fun onTileRequest(request: RequestBuilders.TileRequest): ListenableFuture<TileBuilders.Tile> {
        val reply = WatchSettings(this).lastReply
        val layout = LayoutElementBuilders.Column.Builder()
            .setHorizontalAlignment(LayoutElementBuilders.HORIZONTAL_ALIGN_CENTER)
            .addContent(
                LayoutElementBuilders.Image.Builder().setResourceId(LOGO).setWidth(dp(36f)).setHeight(dp(36f)).build(),
            )
            .addContent(LayoutElementBuilders.Spacer.Builder().setHeight(dp(6f)).build())
            .addContent(
                LayoutElementBuilders.Text.Builder()
                    .setText(reply ?: getString(R.string.talk))
                    .setMaxLines(3)
                    .setMultilineAlignment(LayoutElementBuilders.TEXT_ALIGN_CENTER)
                    .setFontStyle(
                        LayoutElementBuilders.FontStyle.Builder()
                            .setSize(sp(if (reply == null) 14f else 12f))
                            .setColor(argb(if (reply == null) TEXT else TEXT_2))
                            .build(),
                    )
                    .setModifiers(
                        ModifiersBuilders.Modifiers.Builder()
                            .setPadding(ModifiersBuilders.Padding.Builder().setStart(dp(22f)).setEnd(dp(22f)).build())
                            .build(),
                    )
                    .build(),
            )
            .addContent(LayoutElementBuilders.Spacer.Builder().setHeight(dp(10f)).build())
            .addContent(
                LayoutElementBuilders.Row.Builder()
                    .addContent(button("Tap to talk", WatchSettings.Mode.TAP))
                    .addContent(LayoutElementBuilders.Spacer.Builder().setWidth(dp(6f)).build())
                    .addContent(button("Listen", WatchSettings.Mode.LISTEN))
                    .build(),
            )
            .build()
        val tile = TileBuilders.Tile.Builder()
            .setResourcesVersion(RESOURCES)
            .setTileTimeline(TimelineBuilders.Timeline.fromLayoutElement(layout))
            .build()
        return now(tile)
    }

    private fun button(label: String, mode: WatchSettings.Mode): LayoutElementBuilders.LayoutElement {
        val open = ActionBuilders.LaunchAction.Builder()
            .setAndroidActivity(
                ActionBuilders.AndroidActivity.Builder()
                    .setPackageName(packageName)
                    .setClassName(MainActivity::class.java.name)
                    .addKeyToExtraMapping(
                        Launch.EXTRA,
                        ActionBuilders.AndroidStringExtra.Builder().setValue(WatchBox.of(this).launchToken).build(),
                    )
                    .addKeyToExtraMapping(Launch.MODE, ActionBuilders.AndroidStringExtra.Builder().setValue(mode.name).build())
                    .build(),
            )
            .build()
        return LayoutElementBuilders.Box.Builder()
            .setWidth(dp(70f))
            .setHeight(dp(36f))
            .setModifiers(
                ModifiersBuilders.Modifiers.Builder()
                    .setClickable(ModifiersBuilders.Clickable.Builder().setId(mode.name).setOnClick(open).build())
                    .setBackground(
                        ModifiersBuilders.Background.Builder()
                            .setColor(argb(STEEL))
                            .setCorner(ModifiersBuilders.Corner.Builder().setRadius(dp(18f)).build())
                            .build(),
                    )
                    .build(),
            )
            .addContent(
                LayoutElementBuilders.Text.Builder()
                    .setText(label)
                    .setFontStyle(LayoutElementBuilders.FontStyle.Builder().setSize(sp(12f)).setColor(argb(INK)).build())
                    .build(),
            )
            .build()
    }

    override fun onTileResourcesRequest(request: RequestBuilders.ResourcesRequest): ListenableFuture<ResourceBuilders.Resources> =
        now(
            ResourceBuilders.Resources.Builder()
                .setVersion(RESOURCES)
                .addIdToImageMapping(
                    LOGO,
                    ResourceBuilders.ImageResource.Builder()
                        .setAndroidResourceByResId(
                            ResourceBuilders.AndroidImageResourceByResId.Builder().setResourceId(R.drawable.jbrain_logo).build(),
                        )
                        .build(),
                )
                .build(),
        )

    private fun <T> now(value: T): ListenableFuture<T> = CallbackToFutureAdapter.getFuture { it.set(value) }

    companion object {
        private const val LOGO = "logo"
        private const val RESOURCES = "1"
        private const val TEXT = 0xFFE6E7E9.toInt()
        private const val TEXT_2 = 0xFF9A9DA3.toInt()
        private const val STEEL = 0xFF7FA7C9.toInt()
        private const val INK = 0xFF0B0D10.toInt()

        /** A new reply to show: the tile is asked to draw again. */
        fun refresh(context: android.content.Context) {
            runCatching { getUpdater(context).requestUpdate(TalkTile::class.java) }
        }
    }
}
