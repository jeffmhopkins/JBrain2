package com.jbrain.app.dictate

/** Punctuation said aloud, as phone keyboards take it: "comma", "period", "question mark", "new
 * line" and the rest become the mark, on top of the marks the speech engine adds by itself. Pure,
 * for the JVM tests.
 *
 * A word that is also an ordinary word is a command only where an ordinary one can't be: "period"
 * and "colon" only at the end of what was said, before another mark, or before a new sentence, so
 * "a long period of time" stays as it is. The engine often writes its own mark beside the spoken
 * one ("comma," or "question mark."), which would double it: one mark is kept. */
object Spoken {
    private enum class Kind { ALWAYS, ENDING }

    private class Mark(val words: List<String>, val text: String, val kind: Kind)

    private val MARKS = listOf(
        Mark(listOf("new", "paragraph"), "\n\n", Kind.ALWAYS),
        Mark(listOf("new", "line"), "\n", Kind.ALWAYS),
        Mark(listOf("question", "mark"), "?", Kind.ALWAYS),
        Mark(listOf("exclamation", "mark"), "!", Kind.ALWAYS),
        Mark(listOf("exclamation", "point"), "!", Kind.ALWAYS),
        Mark(listOf("full", "stop"), ".", Kind.ENDING),
        Mark(listOf("comma"), ",", Kind.ALWAYS),
        Mark(listOf("semicolon"), ";", Kind.ALWAYS),
        Mark(listOf("colon"), ":", Kind.ENDING),
        Mark(listOf("period"), ".", Kind.ENDING),
    )

    private val ENGINE_MARKS = ".,?!;:"
    private val ENDS_SENTENCE = ".?!"

    /** A word as the engine wrote it, and the marks it wrote after it. */
    private class Token(val word: String, val after: String) {
        val bare = word.lowercase().trim('"', '\'', '“', '”')
    }

    fun apply(text: String): String {
        val tokens = text.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }.map { raw ->
            val word = raw.trimEnd { it in ENGINE_MARKS }
            Token(word, raw.substring(word.length))
        }
        if (tokens.isEmpty()) return text.trim()
        val out = StringBuilder()
        var capitalize = false
        // How many of the last characters are marks the engine wrote, not ones said.
        var engineTail = 0
        var i = 0
        while (i < tokens.size) {
            val mark = match(tokens, i)
            if (mark != null) {
                // The engine's own mark just before a spoken one is the same mark, written twice.
                out.setLength(out.length - engineTail)
                engineTail = 0
                while (out.isNotEmpty() && out.last() == ' ') out.setLength(out.length - 1)
                out.append(mark.text)
                capitalize = mark.text.last() in ENDS_SENTENCE || mark.text.startsWith("\n")
                i += mark.words.size
                continue
            }
            val t = tokens[i]
            if (out.isNotEmpty() && !out.endsWith("\n")) out.append(' ')
            out.append(if (capitalize) t.word.replaceFirstChar { it.uppercaseChar() } else t.word).append(t.after)
            capitalize = t.after.lastOrNull()?.let { it in ENDS_SENTENCE } ?: false
            engineTail = t.after.length
            i++
        }
        return out.toString()
    }

    private fun match(tokens: List<Token>, at: Int): Mark? {
        for (mark in MARKS) {
            val n = mark.words.size
            if (at + n > tokens.size) continue
            if ((0 until n).any { tokens[at + it].bare != mark.words[it] }) continue
            // Inside a mark ("question, mark") the engine's marks mean it was said apart, not as one.
            if ((0 until n - 1).any { tokens[at + it].after.isNotEmpty() }) continue
            if (mark.kind == Kind.ENDING && !ending(tokens, at + n, tokens[at + n - 1].after)) continue
            return mark
        }
        return null
    }

    /** What follows could only follow a mark: nothing, another mark, a mark the engine wrote, or a
     * new sentence (a capital, but not "I", which is capital anywhere). */
    private fun ending(tokens: List<Token>, next: Int, engineAfter: String): Boolean {
        if (next >= tokens.size) return true
        if (engineAfter.isNotEmpty()) return true
        if (match(tokens, next) != null) return true
        val word = tokens[next].word
        return word.firstOrNull()?.isUpperCase() == true && word != "I" && !word.startsWith("I'")
    }
}
