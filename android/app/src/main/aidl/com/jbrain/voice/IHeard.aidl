// See IVoice.aidl; a copy of this file is in android/keyboard and the two must stay the same.
package com.jbrain.voice;

oneway interface IHeard {
    /** One phrase's words, in the order said. */
    void phrase(String text);

    /** Something the keyboard shows in its strip: "sending", "unreachable", "no_stt", "refused",
     * "failed", or "on_phone" (the box couldn't hear, so the phone's own model did). */
    void status(String what);

    void rewritten(String text);

    /** The audio was closed and every phrase in it has been answered. */
    void done();

    /** How many phrases said are still at the box being heard; 0 once each has its words. Added
     * last, so an older keyboard simply never hears it. */
    void working(int phrases);
}
