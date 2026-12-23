package com.jbrain.watch

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class LogoTest {
    @Test
    fun `the logo is the favicon's shape`() {
        val svg = java.io.File("../../frontend/public/favicon.svg").readText()
        val lines = Regex("""M(\d+) (\d+) L(\d+) (\d+)""").findAll(svg).map { m -> m.groupValues.drop(1).map(String::toFloat) }.toList()
        val ours = LogoShape.branches.flatten().map { (a, b) -> listOf(a.first, a.second, b.first, b.second) }
        assertEquals(lines, ours)
        val dots = Regex("""<circle cx="(\d+)" cy="(\d+)" r="([\d.]+)"/>""").findAll(svg).map { m -> m.groupValues.drop(1).map(String::toFloat) }.toList()
        assertEquals(dots, LogoShape.tips.map { listOf(it.x, it.y, it.r) })
    }

    @Test
    fun `thinking runs a spark out along each branch in turn`() {
        val lit = (0 until 4).map { b -> (0 until 100).maxBy { LogoMotion.branch(TalkUi.Phase.THINKING, b, it / 100f) } }
        assertEquals(lit.sorted(), lit)
        assertTrue(lit.zipWithNext().all { (a, b) -> b - a in 20..30 })
    }

    @Test
    fun `offline is rose and dim`() {
        assertEquals(LogoMotion.ROSE, LogoMotion.color(TalkUi.Phase.OFFLINE))
        assertTrue(LogoMotion.overall(TalkUi.Phase.OFFLINE) < 1f)
    }
}
