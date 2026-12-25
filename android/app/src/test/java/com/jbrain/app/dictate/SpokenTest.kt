package com.jbrain.app.dictate

import org.junit.Assert.assertEquals
import org.junit.Test

class SpokenTest {
    private fun said(engine: String, typed: String) = assertEquals(typed, Spoken.apply(engine))

    @Test fun spoken_marks_become_marks() {
        said("Hello comma how are you question mark", "Hello, how are you?")
        said("I'm here exclamation point", "I'm here!")
        said("Buy milk period", "Buy milk.")
        said("Dear Sam colon", "Dear Sam:")
        said("first semicolon second", "first; second")
    }

    @Test fun the_engines_own_mark_beside_a_spoken_one_is_not_doubled() {
        said("Hello, comma, how are you? Question mark.", "Hello, how are you?")
        said("Buy milk. Period.", "Buy milk.")
    }

    @Test fun ordinary_words_stay_words() {
        said("It was a long period of time.", "It was a long period of time.")
        said("The colon is part of the gut.", "The colon is part of the gut.")
        said("I need a full stop sign", "I need a full stop sign")
    }

    @Test fun a_mark_before_a_new_sentence_counts() {
        said("Done period Then we left", "Done. Then we left")
        said("See you period I mean it", "See you period I mean it")
    }

    @Test fun lines_and_paragraphs() {
        said("Dear Sam comma new line thanks for coming", "Dear Sam,\nThanks for coming")
        said("End of part one new paragraph part two", "End of part one\n\nPart two")
    }

    @Test fun a_phrase_that_is_only_a_mark() {
        said("Comma.", ",")
        said("Question mark.", "?")
        said("New line.", "\n")
    }

    @Test fun nothing_to_change() {
        said("  Testing one, two, three.  ", "Testing one, two, three.")
        said("", "")
    }
}
