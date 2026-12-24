package com.jbrain.app.watch

import android.content.Context
import com.google.android.gms.wearable.PutDataRequest
import com.google.android.gms.wearable.Wearable
import com.jbrain.app.BuildConfig
import com.jbrain.boxlink.PairTalk

/** Tells the watch app which build the phone has, so a newer one has the watch fetch its own from
 * the box at once. The box publishes both apps together and the phone updates itself first: before
 * this, the watch kept the old build until its own daily look, and the owner updated it by hand. A
 * data item, not a message: Play services holds it and hands it to a watch away now when it is back,
 * and an unchanged one is not sent again, so every start may put it. */
object WatchNudge {
    fun onStart(context: Context) {
        runCatching {
            val item = PutDataRequest.create(PairTalk.UPDATE).setData(PairTalk.version(BuildConfig.VERSION_CODE)).setUrgent()
            Wearable.getDataClient(context.applicationContext).putDataItem(item)
        }
    }
}
