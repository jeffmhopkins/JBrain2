package com.jbrain.watch

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import kotlin.concurrent.thread

/** The watch's check for its own update on the charger, every few hours, so a build from an
 * Ops → Update is on the watch by morning with nobody opening it ([SelfUpdate]). The charger,
 * because a watch on the wrist is one that may be about to talk, and the install ends the app. */
class UpdateJob : JobService() {
    override fun onStartJob(params: JobParameters): Boolean {
        if (!WatchBox.of(this).pairing.paired) return false
        thread(name = "update-job") {
            WatchUpdater.checkQuietly(this)
            jobFinished(params, false)
        }
        return true
    }

    // Cut short (taken off the charger): the next period asks again.
    override fun onStopJob(params: JobParameters) = false

    companion object {
        private const val ID = 1
        private const val NOW_ID = 2
        private const val EVERY_MS = 6 * 60 * 60_000L

        /** The phone said a new build is in: once, as soon as there is a network, charger or not. A
         * job and not a thread, so the download outlives the listener that heard the phone. */
        fun now(context: Context) {
            val jobs = context.getSystemService(JobScheduler::class.java) ?: return
            val job = JobInfo.Builder(NOW_ID, ComponentName(context, UpdateJob::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .build()
            runCatching { jobs.schedule(job) }
        }

        /** Idempotent: a job already booked is left as it is. Kept across a restart. */
        fun book(context: Context) {
            val jobs = context.getSystemService(JobScheduler::class.java) ?: return
            if (jobs.getPendingJob(ID) != null) return
            val job = JobInfo.Builder(ID, ComponentName(context, UpdateJob::class.java))
                .setRequiresCharging(true)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPeriodic(EVERY_MS)
                .setPersisted(true)
                .build()
            runCatching { jobs.schedule(job) }
        }
    }
}
