package com.jbrain.app

import com.google.zxing.BarcodeFormat
import com.google.zxing.qrcode.QRCodeWriter
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ShellTest {
    @Test
    fun `reads a pairing code out of a camera picture with padded rows`() {
        val text = JSONObject(javaClass.getResource("/enrollment.json")!!.readText()).getString("qr")
        val size = 480
        val stride = size + 32
        val code = QRCodeWriter().encode(text, BarcodeFormat.QR_CODE, size, size)
        // The last row is not padded, as a camera's isn't.
        val gray = ByteArray(stride * (size - 1) + size) { i ->
            val x = i % stride
            (if (x < size && code.get(x, i / stride)) 0 else 0xff).toByte()
        }
        assertEquals(text, QrScanner.decode(gray, stride, size, size))
        assertNull(QrScanner.decode(ByteArray(stride * size), stride, size, size))
    }

    @Test
    fun `a page's file name can't leave Downloads or hide`() {
        assertEquals("report.pdf", Downloads.safeName("report.pdf"))
        assertEquals("passwd", Downloads.safeName("../../etc/passwd"))
        assertEquals("x.txt", Downloads.safeName("C:\\dir\\x.txt"))
        assertEquals("nomedia", Downloads.safeName(".nomedia"))
        assertEquals("download", Downloads.safeName("../"))
    }

    @Test
    fun `the start page's answers are the ones the app knows`() {
        for (word in listOf("in", "waiting", "removed", "lost")) {
            assertEquals(word, StartPage.answer(word)?.name?.lowercase())
            assert("\"$word\"" in StartPage.HTML)
        }
        assertNull(StartPage.answer("<script>"))
    }
}
