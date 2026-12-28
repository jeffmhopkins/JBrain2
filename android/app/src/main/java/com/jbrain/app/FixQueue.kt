package com.jbrain.app

import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption

/** A persistent FIFO of pending location fixes, so a network lapse backfills instead
 * of dropping points. Bounded — the oldest are discarded when full, which takes a day offline. An interface so
 * the drain logic is unit-tested with an in-memory fake. */
interface FixQueue {
    fun enqueue(report: LocationReport)

    /** The oldest queued fix without removing it, or null when empty. */
    fun peek(): LocationReport?

    /** The up-to-[max] oldest fixes (oldest first) without removing them, for a
     * batched upload. Corrupt lines are skipped (and dropped) so they can't wedge. */
    fun peekBatch(max: Int): List<LocationReport>

    /** Drop the [count] oldest fixes (after they've been sent). */
    fun removeFirst(count: Int = 1)

    fun size(): Int

    fun clear()
}

/** Newline-delimited JSON on disk; survives process death, a reboot and an update. A fix is
 * appended, never written by rewriting the file, so a phone killed mid-write loses at most the
 * line it was writing, where a rewrite cut short loses the whole backlog. What has been sent is
 * counted in a small side file ([head], the lines at the top already gone) instead of rewriting
 * the backlog after every batch, which on a day's backlog would write gigabytes to drain it. The
 * file is compacted, by a write beside it and a rename, once enough of its top is gone.
 *
 * Every crash order resends rather than loses: the head only grows after the box has a batch,
 * and a compaction resets the head before the shorter file replaces the longer, so the worst a
 * crash in between does is send some fixes twice, which the box stores once. */
class FileFixQueue(
    private val file: File,
    private val capacity: Int = CAP,
    private val onDropped: (Int) -> Unit = {},
) : FixQueue {
    private val lines = ArrayDeque<String>()
    private val headFile = File(file.path + ".head")
    private var head = 0

    init {
        val raw = if (file.exists()) file.readText() else ""
        val all = if (raw.isEmpty()) emptyList() else raw.removeSuffix("\n").split("\n")
        head = headFile.takeIf { it.exists() }?.readText()?.trim()?.toIntOrNull()?.coerceIn(0, all.size) ?: 0
        all.drop(head).forEach { if (it.isNotBlank()) lines.addLast(it) }
        // A line cut off by a crash, a blank, or the old joined-up format: start from a clean file,
        // so the next append can't run on into a broken line and spoil it too.
        if (raw.isNotEmpty() && (!raw.endsWith("\n") || lines.size != all.size - head)) compact()
    }

    override fun enqueue(report: LocationReport) {
        val line = report.toJson()
        lines.addLast(line)
        file.appendText(line + "\n")
        val over = lines.size - capacity
        if (over > 0) {
            repeat(over) { lines.removeFirst() }
            advance(over)
            onDropped(over)
        }
    }

    override fun peek(): LocationReport? = peekBatch(1).firstOrNull()

    override fun peekBatch(max: Int): List<LocationReport> {
        if (max <= 0) return emptyList()
        val out = ArrayList<LocationReport>()
        var i = 0
        var dirty = false
        while (i < lines.size && out.size < max) {
            val parsed = LocationReport.fromJson(lines[i])
            if (parsed == null) {
                lines.removeAt(i) // drop a corrupt line; the next shifts into its place
                dirty = true
            } else {
                out.add(parsed)
                i++
            }
        }
        if (dirty) compact()
        return out
    }

    override fun removeFirst(count: Int) {
        var removed = 0
        while (removed < count && lines.isNotEmpty()) {
            lines.removeFirst()
            removed++
        }
        if (removed > 0) advance(removed)
    }

    override fun size(): Int = lines.size

    override fun clear() {
        lines.clear()
        compact()
    }

    private fun advance(by: Int) {
        head += by
        if (lines.isEmpty() || head >= COMPACT_AT) compact() else replace(headFile, head.toString())
    }

    private fun compact() {
        val tmp = File(file.path + ".tmp")
        durable(tmp, lines.joinToString("") { it + "\n" })
        replace(headFile, "0")
        head = 0
        rename(tmp, file)
    }

    private fun replace(target: File, text: String) {
        val tmp = File(target.path + ".tmp")
        durable(tmp, text)
        rename(tmp, target)
    }

    // On disk before the rename: a rename alone is atomic only against a kill, and after a battery
    // that died it can be there while the data it points at is not.
    private fun durable(target: File, text: String) {
        FileOutputStream(target).use {
            it.write(text.toByteArray())
            it.fd.sync()
        }
    }

    private fun rename(from: File, to: File) {
        Files.move(from.toPath(), to.toPath(), StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE)
    }

    companion object {
        /** The queue and every file it keeps beside it, so a stale count can't be read against the
         * next pairing's fixes. */
        fun delete(file: File) {
            for (suffix in listOf("", ".tmp", ".head", ".head.tmp")) File(file.path + suffix).delete()
        }

        // A day of driving at the 2 s the phone's GPS really delivers (asked for 5 s), or months of
        // still heartbeats: a box down overnight, or a long trip out of signal, keeps every fix.
        const val CAP = 43_200
        private const val COMPACT_AT = 2_000
    }
}
