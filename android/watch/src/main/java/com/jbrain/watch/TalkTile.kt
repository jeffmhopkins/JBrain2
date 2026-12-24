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

/** A tile that starts a talk: the logo and "Talk to JBrain", one tap. Wear Widgets are the next step
 * from tiles, and a tile still works where they are not, so version 1 has the tile. */
class TalkTile : TileService() {
    // The image by resource id, which every tile renderer up to Wear OS 7 takes; protolayout's newer
    // inline images are for renderers this watch may not have yet.
    @Suppress("DEPRECATION")
    override fun onTileRequest(request: RequestBuilders.TileRequest): ListenableFuture<TileBuilders.Tile> {
        val open = ActionBuilders.LaunchAction.Builder()
            .setAndroidActivity(
                ActionBuilders.AndroidActivity.Builder()
                    .setPackageName(packageName)
                    .setClassName(MainActivity::class.java.name)
                    .addKeyToExtraMapping(
                        Launch.EXTRA,
                        ActionBuilders.AndroidStringExtra.Builder().setValue(WatchBox.of(this).launchToken).build(),
                    )
                    .build(),
            )
            .build()
        val tap = ModifiersBuilders.Modifiers.Builder()
            .setClickable(ModifiersBuilders.Clickable.Builder().setId("talk").setOnClick(open).build())
            .build()
        val layout = LayoutElementBuilders.Column.Builder()
            .setModifiers(tap)
            .setHorizontalAlignment(LayoutElementBuilders.HORIZONTAL_ALIGN_CENTER)
            .addContent(
                LayoutElementBuilders.Image.Builder().setResourceId(LOGO).setWidth(dp(56f)).setHeight(dp(56f)).build(),
            )
            .addContent(LayoutElementBuilders.Spacer.Builder().setHeight(dp(8f)).build())
            .addContent(
                LayoutElementBuilders.Text.Builder()
                    .setText(getString(R.string.talk))
                    .setFontStyle(
                        LayoutElementBuilders.FontStyle.Builder().setSize(sp(14f)).setColor(argb(0xFFE6E7E9.toInt())).build(),
                    )
                    .build(),
            )
            .build()
        val tile = TileBuilders.Tile.Builder()
            .setResourcesVersion(RESOURCES)
            .setTileTimeline(TimelineBuilders.Timeline.fromLayoutElement(layout))
            .build()
        return now(tile)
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

    private companion object {
        const val LOGO = "logo"
        const val RESOURCES = "1"
    }
}
