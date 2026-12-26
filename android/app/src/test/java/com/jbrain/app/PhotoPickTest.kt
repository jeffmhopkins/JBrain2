package com.jbrain.app

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PhotoPickTest {
    @Test
    fun `a picker that names no type offers the camera`() {
        assertTrue(PhotoPick.takes(arrayOf()))
        assertTrue(PhotoPick.takes(arrayOf("")))
        assertTrue(PhotoPick.takes(arrayOf("*/*")))
    }

    @Test
    fun `a picker for pictures offers the camera`() {
        assertTrue(PhotoPick.takes(arrayOf("image/*")))
        assertTrue(PhotoPick.takes(arrayOf("application/pdf", "image/png")))
        assertTrue(PhotoPick.takes(arrayOf("application/json, .JPG")))
    }

    @Test
    fun `a picker for other files does not`() {
        assertFalse(PhotoPick.takes(arrayOf("application/json", ".json")))
        assertFalse(PhotoPick.takes(arrayOf("audio/*")))
    }
}
