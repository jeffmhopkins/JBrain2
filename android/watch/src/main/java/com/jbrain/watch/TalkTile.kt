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

/** The tile: the logo, and two buttons that each open the app straight into its talk (a tile cannot
 * hold the mic itself), "Tap to talk" for one question and "Auto listen" to go on listening after
 * each answer. Wear Widgets are the next step from tiles, and a tile still works where they are not. */
class TalkTile : TileService() {
    // Images by resource id, which every tile renderer up to Wear OS 7 takes; protolayout's newer
    // inline images are for renderers this watch may not have yet.
    @Suppress("DEPRECATION")
    override fun onTileRequest(request: RequestBuilders.TileRequest): ListenableFuture<TileBuilders.Tile> {
        val layout = LayoutElementBuilders.Column.Builder()
            .setHorizontalAlignment(LayoutElementBuilders.HORIZONTAL_ALIGN_CENTER)
            .addContent(
                LayoutElementBuilders.Row.Builder()
                    .setVerticalAlignment(LayoutElementBuilders.VERTICAL_ALIGN_CENTER)
                    .addContent(image(LOGO, 28f))
                    .addContent(LayoutElementBuilders.Spacer.Builder().setWidth(dp(6f)).build())
                    .addContent(text(getString(R.string.app_name), 14f, TEXT))
                    .build(),
            )
            .addContent(LayoutElementBuilders.Spacer.Builder().setHeight(dp(8f)).build())
            .addContent(
                LayoutElementBuilders.Row.Builder()
                    .addContent(button("Tap to talk", MIC, WatchSettings.Mode.TAP, STEEL, INK))
                    .addContent(LayoutElementBuilders.Spacer.Builder().setWidth(dp(6f)).build())
                    .addContent(button("Auto listen", LOOP, WatchSettings.Mode.LISTEN, SURFACE_2, STEEL_LIGHT))
                    .build(),
            )
            .build()
        val tile = TileBuilders.Tile.Builder()
            .setResourcesVersion(RESOURCES)
            .setTileTimeline(TimelineBuilders.Timeline.fromLayoutElement(layout))
            .build()
        return now(tile)
    }

    @Suppress("DEPRECATION")
    private fun image(id: String, size: Float) =
        LayoutElementBuilders.Image.Builder().setResourceId(id).setWidth(dp(size)).setHeight(dp(size)).build()

    private fun text(text: String, size: Float, color: Int) = LayoutElementBuilders.Text.Builder()
        .setText(text)
        .setFontStyle(LayoutElementBuilders.FontStyle.Builder().setSize(sp(size)).setColor(argb(color)).build())
        .build()

    private fun button(label: String, icon: String, mode: WatchSettings.Mode, fill: Int, ink: Int): LayoutElementBuilders.LayoutElement {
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
            .setWidth(dp(78f))
            .setHeight(dp(72f))
            .setModifiers(
                ModifiersBuilders.Modifiers.Builder()
                    .setClickable(ModifiersBuilders.Clickable.Builder().setId(mode.name).setOnClick(open).build())
                    .setBackground(
                        ModifiersBuilders.Background.Builder()
                            .setColor(argb(fill))
                            .setCorner(ModifiersBuilders.Corner.Builder().setRadius(dp(22f)).build())
                            .build(),
                    )
                    .setSemantics(ModifiersBuilders.Semantics.Builder().setContentDescription(label).build())
                    .build(),
            )
            .addContent(
                LayoutElementBuilders.Column.Builder()
                    .setHorizontalAlignment(LayoutElementBuilders.HORIZONTAL_ALIGN_CENTER)
                    .addContent(image(icon, 26f))
                    .addContent(LayoutElementBuilders.Spacer.Builder().setHeight(dp(3f)).build())
                    .addContent(text(label, 12f, ink))
                    .build(),
            )
            .build()
    }

    override fun onTileResourcesRequest(request: RequestBuilders.ResourcesRequest): ListenableFuture<ResourceBuilders.Resources> =
        now(
            ResourceBuilders.Resources.Builder()
                .setVersion(RESOURCES)
                .addIdToImageMapping(LOGO, drawable(R.drawable.jbrain_logo))
                .addIdToImageMapping(MIC, drawable(R.drawable.tile_mic))
                .addIdToImageMapping(LOOP, drawable(R.drawable.tile_loop))
                .build(),
        )

    private fun drawable(id: Int) = ResourceBuilders.ImageResource.Builder()
        .setAndroidResourceByResId(ResourceBuilders.AndroidImageResourceByResId.Builder().setResourceId(id).build())
        .build()

    private fun <T> now(value: T): ListenableFuture<T> = CallbackToFutureAdapter.getFuture { it.set(value) }

    companion object {
        private const val LOGO = "logo"
        private const val MIC = "mic"
        private const val LOOP = "loop"

        /** Raised with the images, so a watch holding the old set asks for them again. */
        private const val RESOURCES = "2"
        private const val TEXT = 0xFFE6E7E9.toInt()
        private const val STEEL = 0xFF7FA7C9.toInt()
        private const val STEEL_LIGHT = 0xFFA9C6DF.toInt()
        private const val SURFACE_2 = 0xFF1E2024.toInt()
        private const val INK = 0xFF0E0F11.toInt()
    }
}
