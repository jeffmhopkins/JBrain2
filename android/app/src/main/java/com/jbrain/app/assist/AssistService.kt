package com.jbrain.app.assist

import android.service.voice.VoiceInteractionService

/** What makes the app eligible as the phone's digital assistant (Settings → Apps → Default apps);
 * all the work is in [AssistSession]. */
class AssistService : VoiceInteractionService()
