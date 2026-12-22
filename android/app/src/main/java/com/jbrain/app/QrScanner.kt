package com.jbrain.app

import androidx.camera.core.CameraSelector
import androidx.camera.core.ExperimentalGetImage
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.activity.ComponentActivity
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.ReaderException
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import android.util.Size
import java.util.concurrent.Executors

/** Reads QR codes off the camera, on the phone: no Google service sees the picture. */
class QrScanner(private val activity: ComponentActivity, private val view: PreviewView, private val found: (String) -> Unit) {
    private val worker = Executors.newSingleThreadExecutor()
    private var camera: ProcessCameraProvider? = null

    @Volatile
    private var running = false

    fun start() {
        if (running) return
        running = true
        val ready = ProcessCameraProvider.getInstance(activity)
        ready.addListener({
            if (!running) return@addListener
            val provider = runCatching { ready.get() }.getOrNull() ?: return@addListener
            camera = provider
            val preview = Preview.Builder().build().apply { surfaceProvider = view.surfaceProvider }
            // Enough to read a code off a TV across the room.
            val size = ResolutionSelector.Builder().setResolutionStrategy(
                ResolutionStrategy(Size(1920, 1080), ResolutionStrategy.FALLBACK_RULE_CLOSEST_LOWER_THEN_HIGHER),
            ).build()
            val frames = ImageAnalysis.Builder().setResolutionSelector(size).build()
            frames.setAnalyzer(worker) { image -> image.use(::look) }
            provider.unbindAll()
            runCatching {
                provider.bindToLifecycle(activity, CameraSelector.DEFAULT_BACK_CAMERA, preview, frames)
            }
        }, activity.mainExecutor)
    }

    fun stop() {
        running = false
        camera?.unbindAll()
    }

    fun close() {
        stop()
        worker.shutdown()
    }

    private fun look(image: ImageProxy) {
        if (!running) return
        val plane = image.planes[0]
        val gray = ByteArray(plane.buffer.remaining()).also(plane.buffer::get)
        val text = decode(gray, plane.rowStride, image.height, image.width) ?: return
        activity.runOnUiThread { if (running) found(text) }
    }

    companion object {
        private val HINTS = mapOf(DecodeHintType.TRY_HARDER to true)

        /** The QR in a grayscale picture whose rows are [stride] bytes apart, or null. */
        fun decode(gray: ByteArray, stride: Int, height: Int, width: Int): String? {
            // The last row may stop at the picture's edge rather than fill its stride.
            val full = if (gray.size < stride * height) gray.copyOf(stride * height) else gray
            val source = PlanarYUVLuminanceSource(full, stride, height, 0, 0, width, height, false)
            return try {
                QRCodeReader().decode(BinaryBitmap(HybridBinarizer(source)), HINTS).text
            } catch (_: ReaderException) {
                null
            }
        }
    }
}
