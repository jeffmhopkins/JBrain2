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
    private fun voice(ms: Int, amp: Double = 0.3) =
        FloatArray(Ear.RATE * ms / 1000) { (amp * sin(2 * PI * 220 * it / Ear.RATE)).toFloat() }

    private fun heard(gate: Ear.Gate, vararg parts: FloatArray): Int {
        val cutter = Ear.Cutter(gate = gate)
        return parts.sumOf { cutter.push(it).size }
    }

    @Test
    fun `the gate asks for longer, louder sounds as it rises, as the web app's does`() {
        assertEquals(Ear.Gate.MEDIUM, Ear.Gate.DEFAULT)
        val cough = arrayOf(silence(500), voice(200), silence(1000))
        assertEquals(1, heard(Ear.Gate.LOW, *cough))
        assertEquals(0, heard(Ear.Gate.MEDIUM, *cough))
        val word = arrayOf(silence(500), voice(320), silence(1000))
        assertEquals(1, heard(Ear.Gate.MEDIUM, *word))
        assertEquals(0, heard(Ear.Gate.HIGH, *word))
        val murmur = arrayOf(silence(500), voice(600, 0.02), silence(1000))
        assertEquals(1, heard(Ear.Gate.LOW, *murmur))
        assertEquals(0, heard(Ear.Gate.MEDIUM, *murmur))
        val soft = arrayOf(silence(500), voice(600, 0.035), silence(1000))
        assertEquals(1, heard(Ear.Gate.MEDIUM, *soft))
        assertEquals(0, heard(Ear.Gate.HIGH, *soft))
        for (g in Ear.Gate.entries) assertEquals(1, heard(g, silence(500), voice(600), silence(1000)))
    }

    @Test
    fun `the gate sits further over a noisy room as it rises`() {
        val hum = voice(3000, 0.012)
        assertEquals(1, heard(Ear.Gate.LOW, hum, voice(600, 0.06), hum))
        assertEquals(1, heard(Ear.Gate.MEDIUM, hum, voice(600, 0.06), hum))
        assertEquals(0, heard(Ear.Gate.HIGH, hum, voice(600, 0.06), hum))
    }

    @Test
    fun `a long run of speech is cut no sooner at a higher step`() {
        val run = FloatArray(Ear.RATE * 20) {
            (0.2 * sin(2 * PI * 220 * it / Ear.RATE) * (0.6 + 0.4 * sin(2 * PI * 4 * it / Ear.RATE))).toFloat()
        }
        fun first(g: Ear.Gate): Long {
            val cutter = Ear.Cutter(gate = g)
            val p = (cutter.push(run) + cutter.push(silence(1000))).first()
            return p.endMs - p.startMs
        }
        val low = first(Ear.Gate.LOW)
        assertTrue(first(Ear.Gate.MEDIUM) > low - 1500)
        assertTrue(first(Ear.Gate.HIGH) > low - 1500)
    }

    @Test
    fun `the page's gate names are read, and nothing else`() {
        assertEquals(Ear.Gate.HIGH, Ear.Gate.named("high"))
        assertEquals(Ear.Gate.LOW, Ear.Gate.named("low"))
        assertNull(Ear.Gate.named("loud"))
        assertNull(Ear.Gate.named(null))
    }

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

    private val noise = java.util.Random(7)
    private fun room(ms: Int, rms: Double) = FloatArray(Ear.RATE * ms / 1000) { (noise.nextGaussian() * rms).toFloat() }
    private fun over(room: Double, vararg parts: FloatArray) = parts.map { p -> FloatArray(p.size) { p[it] + (noise.nextGaussian() * room).toFloat() } }.toTypedArray()

    private fun phrases(gate: Ear.Gate, parts: Array<FloatArray>, lift: Double = 4.0): List<Ear.Phrase> {
        val cutter = Ear.Cutter(gate = gate, lift = lift)
        return parts.flatMap { cutter.push(it) } + listOfNotNull(cutter.flush())
    }

    @Test
    fun `quiet speech from the phone's raw mic is lifted over the gate it fell under`() {
        // About -43 dBFS: arm's length on the phone's voice-recognition source.
        val quiet = over(0.0015, silence(500), voice(400, amp = 0.01), silence(1000))
        assertEquals(0, phrases(Ear.Gate.LOW, quiet, lift = 1.0).size)
        assertEquals(1, phrases(Ear.Gate.LOW, quiet).size)
    }

    @Test
    fun `a quiet room, lifted, is never a phrase`() {
        for (db in listOf(-60.0, -56.0, -50.0)) {
            val rms = Math.pow(10.0, db / 20)
            assertEquals("room at $db dBFS", 0, phrases(Ear.Gate.LOW, arrayOf(room(10_000, rms))).size)
        }
    }

    @Test
    fun `speech from the first instant over a lifted room still ends at its pause`() {
        // Speaking at once, a little louder than arm's length (-37 dBFS): the room is learned after.
        val said = over(0.0015, voice(600, amp = 0.02), silence(2000))
        val heard = phrases(Ear.Gate.LOW, said)
        assertEquals(1, heard.size)
        assertTrue(heard.single().endMs < 1_500)
    }

    @Test
    fun `a loud word does not deafen the next quiet one`() {
        val said = over(0.0015, silence(500), voice(400, amp = 0.3), silence(1000), voice(400, amp = 0.01), silence(1000))
        assertEquals(2, phrases(Ear.Gate.LOW, said).size)
    }

    @Test
    fun `an unlifted mic hears speech from the first instant, as before`() {
        val said = arrayOf(voice(2000, amp = 0.03), silence(1000)) // about -33 dBFS
        assertEquals(1, phrases(Ear.Gate.MEDIUM, said, lift = 1.0).size)
    }

    @Test
    fun `the box gets the audio as it came`() {
        val said = voice(400, amp = 0.01)
        val p = phrases(Ear.Gate.LOW, arrayOf(silence(500), said, silence(1000))).single()
        val loudest = (0 until p.pcm.size / 2).maxOf { kotlin.math.abs((p.pcm[2 * it].toInt() and 0xff) or (p.pcm[2 * it + 1].toInt() shl 8)) }
        assertTrue(loudest < 0.011 * 0x7fff)
    }
}
