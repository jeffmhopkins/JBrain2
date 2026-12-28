// JBrain Keyboard: its way to the box through the JBrain app (JBrainVoice.kt): the keyboard has no internet
// permission, so the JBrain app sends what it hears and asks for. A copy of this file is in
// android/app; the two must stay the same.
package com.jbrain.voice;

import com.jbrain.voice.IHeard;

oneway interface IVoice {
    /** Hears the 16 kHz mono s16 little-endian PCM written to [audio], phrase by phrase, until the
     * keyboard closes it; each phrase's words come back through [heard], in the order said. */
    void listen(in ParcelFileDescriptor audio, IHeard heard);

    /** [text] rewritten by the box's model with [preset] (clean_up, shorten, formal). */
    void rewrite(String text, String preset, IHeard heard);

    /** [text] rewritten as the owner's own button asks: [instruction] is what they set up in the
     * keyboard's settings ("to Spanish"). Last, so an older app or keyboard keeps its numbering. */
    void rewriteAs(String text, String instruction, IHeard heard);

    /** [listen], with the keyboard's own noise gate ([gate]: low, medium or high), not the one the
     * web app's Device settings picks for the app's own voice keyboard. An app that has it says so
     * in its manifest (`com.jbrain.voice.LISTEN_WITH` on the service), as a oneway call to an app
     * without it would be dropped unheard. */
    void listenWith(in ParcelFileDescriptor audio, String gate, IHeard heard);

    /** [rewrite] or [rewriteAs] ([instruction] null for a preset), told [how] the text was written:
     * JSON {"said": [phrases dictated], "swiped": [words swiped]}, the rest typed key by key, so
     * Clean up looks for each kind's own slips where they are. [text] may be empty for an ask
     * that writes into an empty box. An app that has it says so in its manifest
     * (`com.jbrain.voice.REWRITE_HOW`), as for [listenWith]. */
    void rewriteHow(String text, String preset, String instruction, String how, IHeard heard);

    /** A line for the app's trail from the keyboard, which can't send it itself: [event] (letters
     * and underscores) and [fields], a JSON object of plain values, never what was typed or said.
     * An app that has it says so in its manifest (`com.jbrain.voice.NOTED`), as for [listenWith]. */
    void noted(String event, String fields);
}
