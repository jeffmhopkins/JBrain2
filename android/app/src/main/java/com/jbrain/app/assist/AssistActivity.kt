package com.jbrain.app.assist

import com.jbrain.app.MainActivity

/** The sheet the power button opens over another app: [MainActivity]'s sign-in and page, showing
 * the web app's `/assist` on a see-through window. */
class AssistActivity : MainActivity() {
    override val assistant = true
}
