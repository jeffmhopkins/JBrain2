package com.jbrain.app.dictate

import android.text.InputType
import kotlin.math.PI
import kotlin.math.sin
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class EarTest {
    private fun silence(ms: Int) = FloatArray(Ear.RATE * ms / 1000)
    private fun voice(ms: Int) = FloatArray(Ear.RATE * ms / 1000) { (0.3 * sin(2 * PI * 220 * it / Ear.RATE)).toFloat() }

    @Test
    fun `a pause ends a phrase, with the lead-in kept and the trailing quiet dropped`() {
        val cutter = Ear.Cutter()
        assertTrue(cutter.push(silence(500)).isEmpty())
        assertTrue(cutter.push(voice(1000)).isEmpty())
        val phrases = cutter.push(silence(800))
        assertEquals(1, phrases.size)
        val p = phrases[0]
        assertEquals(220L, p.startMs)
        assertEquals(1520L, p.endMs)
        // The phrase holds the pre-roll and the speech, as s16: two bytes a sample.
        assertTrue(p.pcm.size >= Ear.RATE * 2 * 1000 / 1000)
    }

    @Test
    fun `a click is not a phrase`() {
        val cutter = Ear.Cutter()
        cutter.push(silence(300))
        cutter.push(voice(60))
        assertTrue(cutter.push(silence(800)).isEmpty())
    }

    @Test
    fun `stopping mid-phrase hands over what was said`() {
        val cutter = Ear.Cutter()
        cutter.push(voice(400))
        assertTrue(cutter.flush() != null)
        assertNull(cutter.flush())
    }

    @Test
    fun `a speaker who never pauses is cut at the box's limit`() {
        val cutter = Ear.Cutter()
        val phrases = (1..32).flatMap { cutter.push(voice(1000)) }
        assertTrue(phrases.isNotEmpty())
        assertTrue(phrases.first().endMs - phrases.first().startMs <= Ear.MAX_PHRASE_MS)
    }

    @Test
    fun `samples go out little-endian and clipped`() {
        val pcm = Ear.pcm16(listOf(floatArrayOf(1f, -2f, 0f)))
        assertEquals(listOf(0xff, 0x7f, 0x01, 0x80, 0, 0), pcm.map { it.toInt() and 0xff })
    }

    @Test
    fun `words land at the cursor with a space either side`() {
        val p = Ear.place("Hello", " world", selected = false, phrase = "there.")
        assertEquals(0, p.deleteBefore)
        assertEquals(" there", p.text)
        val mid = Ear.place("Say ", "now", selected = false, phrase = "it right.")
        assertEquals("it right ", mid.text)
    }

    @Test
    fun `a cursor inside a word replaces the word`() {
        val p = Ear.place("I like ca", "ts a lot", selected = false, phrase = "dogs")
        assertEquals(2, p.deleteBefore)
        assertEquals(2, p.deleteAfter)
        assertEquals("dogs", p.text)
    }

    @Test
    fun `a selection is replaced as it is`() {
        val p = Ear.place("I like ", " a lot", selected = true, phrase = "dogs")
        assertEquals(0, p.deleteBefore)
        assertEquals("dogs", p.text)
    }

    @Test
    fun `passwords and number fields are kept out`() {
        val text = InputType.TYPE_CLASS_TEXT
        assertTrue(Ear.keepsOut(text or InputType.TYPE_TEXT_VARIATION_PASSWORD))
        assertTrue(Ear.keepsOut(text or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD))
        assertTrue(Ear.keepsOut(text or InputType.TYPE_TEXT_VARIATION_WEB_PASSWORD))
        assertTrue(Ear.keepsOut(InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_VARIATION_PASSWORD))
        assertTrue(Ear.keepsOut(InputType.TYPE_CLASS_PHONE))
        assertFalse(Ear.keepsOut(text or InputType.TYPE_TEXT_FLAG_MULTI_LINE))
        assertFalse(Ear.keepsOut(text or InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS))
    }

    @Test
    fun `an incognito field is private`() {
        assertTrue(Ear.isPrivate(android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING or android.view.inputmethod.EditorInfo.IME_ACTION_SEND))
        assertFalse(Ear.isPrivate(android.view.inputmethod.EditorInfo.IME_ACTION_SEND))
    }
}
