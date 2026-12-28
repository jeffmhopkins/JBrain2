package com.jbrain.app

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class FixQueueTest {
    private fun tempFile() = File(java.nio.file.Files.createTempDirectory("fixes").toFile(), "fixes.ndjson")
    private fun fix(tst: Long) = LocationReport(lat = tst.toDouble(), lon = 0.0, tst = tst)

    @Test
    fun persistsAcrossInstancesInFifoOrder() {
        val f = tempFile()
        FileFixQueue(f).apply {
            enqueue(fix(1))
            enqueue(fix(2))
        }
        // A fresh instance reads the file back — survives process death.
        val reloaded = FileFixQueue(f)
        assertEquals(2, reloaded.size())
        assertEquals(1L, reloaded.peek()?.tst) // oldest first
        reloaded.removeFirst()
        assertEquals(2L, reloaded.peek()?.tst)
    }

    @Test
    fun dropsTheOldestWhenOverCapacity() {
        val q = FileFixQueue(tempFile(), capacity = 2)
        q.enqueue(fix(1))
        q.enqueue(fix(2))
        q.enqueue(fix(3))
        assertEquals(2, q.size())
        assertEquals(2L, q.peek()?.tst) // the oldest (1) was discarded
    }

    @Test
    fun clearEmptiesAndPersists() {
        val f = tempFile()
        FileFixQueue(f).apply {
            enqueue(fix(1))
            clear()
        }
        assertEquals(0, FileFixQueue(f).size())
    }

    @Test
    fun skipsACorruptHeadLineSoItCannotWedge() {
        val f = tempFile()
        f.writeText("garbage\n" + fix(5).toJson())
        assertEquals(5L, FileFixQueue(f).peek()?.tst)
    }

    @Test
    fun peekBatchReturnsUpToMaxOldestFirstWithoutRemoving() {
        val q = FileFixQueue(tempFile())
        for (t in 1..5L) q.enqueue(fix(t))
        assertEquals(listOf(1L, 2L, 3L), q.peekBatch(3).map { it.tst })
        assertEquals(5, q.size()) // peek does not remove
    }

    @Test
    fun removeFirstCountDropsThatManyOldest() {
        val q = FileFixQueue(tempFile())
        for (t in 1..5L) q.enqueue(fix(t))
        q.removeFirst(2)
        assertEquals(3, q.size())
        assertEquals(3L, q.peek()?.tst) // 1 and 2 dropped
    }

    @Test
    fun peekBatchSkipsCorruptLinesAndPersistsTheCleanup() {
        val f = tempFile()
        f.writeText("garbage\n" + fix(2).toJson() + "\nalso bad\n" + fix(4).toJson())
        val q = FileFixQueue(f)
        assertEquals(listOf(2L, 4L), q.peekBatch(10).map { it.tst })
        // The two corrupt lines were dropped from disk, leaving only the valid two.
        assertEquals(2, FileFixQueue(f).size())
    }

    @Test
    fun aFixIsAppendedNotRewritten() {
        val f = tempFile()
        val q = FileFixQueue(f)
        q.enqueue(fix(1))
        q.enqueue(fix(2))
        assertEquals(fix(1).toJson() + "\n" + fix(2).toJson() + "\n", f.readText())
    }

    @Test
    fun whatWasSentStaysGoneAfterARestart() {
        val f = tempFile()
        FileFixQueue(f).apply {
            for (t in 1..5L) enqueue(fix(t))
            removeFirst(2)
        }
        val reloaded = FileFixQueue(f)
        assertEquals(listOf(3L, 4L, 5L), reloaded.peekBatch(10).map { it.tst })
        reloaded.enqueue(fix(6))
        assertEquals(listOf(3L, 4L, 5L, 6L), FileFixQueue(f).peekBatch(10).map { it.tst })
    }

    @Test
    fun aLineCutOffByACrashCostsOnlyThatLine() {
        val f = tempFile()
        FileFixQueue(f).apply {
            enqueue(fix(1))
            enqueue(fix(2))
        }
        f.appendText(fix(3).toJson().take(12)) // killed mid-append
        val q = FileFixQueue(f)
        q.enqueue(fix(4))
        assertEquals(listOf(1L, 2L, 4L), FileFixQueue(f).peekBatch(10).map { it.tst })
        assertEquals(listOf(1L, 2L, 4L), q.peekBatch(10).map { it.tst })
    }

    @Test
    fun theOldJoinedUpFileIsReadAndCarriedOn() {
        val f = tempFile()
        f.writeText(fix(1).toJson() + "\n" + fix(2).toJson()) // no newline at the end
        val q = FileFixQueue(f)
        q.enqueue(fix(3))
        assertEquals(listOf(1L, 2L, 3L), FileFixQueue(f).peekBatch(10).map { it.tst })
    }

    @Test
    fun compactsOnceEnoughIsSentAndWhenEmpty() {
        val f = tempFile()
        val q = FileFixQueue(f)
        for (t in 1..2_100L) q.enqueue(fix(t))
        for (i in 0 until 41) q.removeFirst(50) // 2,050 sent: past the compaction mark
        assertEquals(100, f.readLines().size) // compacted at 2,000, then 50 more sent
        assertEquals(listOf(2_051L, 2_052L), FileFixQueue(f).peekBatch(2).map { it.tst })
        q.removeFirst(50)
        assertEquals("", f.readText())
        assertEquals(0, FileFixQueue(f).size())
    }

    @Test
    fun aHeadAheadOfTheFileIsReadAsEmpty() {
        val f = tempFile()
        FileFixQueue(f).enqueue(fix(1))
        File(f.path + ".head").writeText("9")
        assertEquals(0, FileFixQueue(f).size())
    }

    @Test
    fun droppingTheOldestIsReportedAndSurvivesARestart() {
        val f = tempFile()
        val dropped = mutableListOf<Int>()
        val q = FileFixQueue(f, capacity = 2) { dropped.add(it) }
        for (t in 1..3L) q.enqueue(fix(t))
        assertEquals(listOf(1), dropped)
        assertEquals(listOf(2L, 3L), FileFixQueue(f, capacity = 2).peekBatch(10).map { it.tst })
    }

    @Test
    fun holdsADayOfDriving() {
        assertTrue(FileFixQueue.CAP >= 24 * 60 * 30)
    }

    @Test
    fun deleteTakesTheSentCountWithIt() {
        val f = tempFile()
        FileFixQueue(f).apply {
            for (t in 1..3L) enqueue(fix(t))
            removeFirst(2) // the side file now says 2
        }
        FileFixQueue.delete(f)
        // The next pairing's first fixes, then a crash before anything is sent: none are skipped.
        FileFixQueue(f).apply {
            enqueue(fix(10))
            enqueue(fix(11))
        }
        assertEquals(listOf(10L, 11L), FileFixQueue(f).peekBatch(10).map { it.tst })
    }
}
