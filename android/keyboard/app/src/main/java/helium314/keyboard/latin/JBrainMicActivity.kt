// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in upstream HeliBoard.
package helium314.keyboard.latin

import android.Manifest
import android.app.Activity
import android.os.Bundle
import android.widget.Toast

/** Android's microphone question, which a keyboard can't ask from its own window: shown once on the
 * first tap of the mic, gone at the answer. Granted, listening starts as the keyboard comes back
 * ([JBrainVoice.askedForMic]). */
class JBrainMicActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Toast.makeText(this, R.string.jbrain_mic_why, Toast.LENGTH_LONG).show()
        requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        if (grantResults.firstOrNull() != android.content.pm.PackageManager.PERMISSION_GRANTED) JBrainVoice.askedForMic = false
        finish()
    }
}
