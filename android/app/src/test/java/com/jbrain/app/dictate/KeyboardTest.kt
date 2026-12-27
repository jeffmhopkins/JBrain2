package com.jbrain.app.dictate

import com.jbrain.app.dictate.Keyboard.Phone
import com.jbrain.app.dictate.Keyboard.Step
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class KeyboardTest {
    private val ready = Phone(7, true, true, true, true)

    @Test fun only_this_apps_own_key_alone_counts_as_ours() {
        val ours = listOf(byteArrayOf(1, 2, 3))
        assertTrue(Keyboard.sameSigner(listOf(byteArrayOf(1, 2, 3)), ours))
        assertFalse(Keyboard.sameSigner(listOf(byteArrayOf(9)), ours))
        assertFalse(Keyboard.sameSigner(listOf(byteArrayOf(1, 2, 3), byteArrayOf(9)), ours))
        assertFalse(Keyboard.sameSigner(emptyList(), ours))
    }

    @Test fun a_set_up_phone_has_nothing_left() = assertEquals(emptyList<Step>(), Keyboard.todo(ready))

    @Test fun each_missing_piece_is_a_step_in_order() {
        val bare = Phone(null, false, false, false, false)
        // Hearing on the phone is a choice, never a step left to do.
        assertEquals(Step.entries - Step.PHONE, Keyboard.todo(bare))
        assertEquals(listOf(Step.INSTALL), Keyboard.todo(ready.copy(genuine = false)))
        assertEquals(listOf(Step.SWIPE), Keyboard.todo(ready.copy(swipe = false)))
        assertEquals(listOf(Step.ENABLE), Keyboard.todo(ready.copy(keyboardEnabled = false)))
    }

    @Test fun a_build_is_wanted_when_missing_foreign_or_newer() {
        assertFalse(Keyboard.wanted(null, ready))
        assertFalse(Keyboard.wanted(7, ready))
        assertTrue(Keyboard.wanted(8, ready))
        assertTrue(Keyboard.wanted(3, ready.copy(installed = null)))
        assertTrue(Keyboard.wanted(3, ready.copy(genuine = false)))
    }

    @Test fun the_box_hears_only_our_own_keyboard_and_0_for_none() {
        assertEquals("?have=7", Keyboard.haveQuery(7, true))
        assertEquals("?have=0", Keyboard.haveQuery(7, false))
        assertEquals("?have=0", Keyboard.haveQuery(null, false))
    }

    @Test fun the_checksum_is_hex_sha256() =
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", Keyboard.sha256("abc".toByteArray()))
}
