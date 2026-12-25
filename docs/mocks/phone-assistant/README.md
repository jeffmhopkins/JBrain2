# Phone assistant on the power button: three directions

> **Status:** Living · **Last verified:** 2026-12-24 · owner picked A, 2026-12-24

What holding the power button could do once JBrain is the phone's default digital assistant.
Every direction starts from the same email (a school concert notice), attaches a snapshot of
the screen, lets you circle or crop it, and ends as an ordinary chat in the JBrain app. Phones
are 412 × 915 (Pixel 10 Pro), dark theme, using the app's tokens verbatim. The pictures are static.

- `a-peek-sheet.html`: **A · Peek sheet.** A JBrain sheet rises over the dimmed app. The snapshot is already in the composer and the mic is on. Tap the snapshot to circle or crop it. The first answer comes back in the sheet, and *Open in JBrain* or a swipe up turns it into a full chat. Includes the locked-phone panel.
- `b-circle-first.html`: **B · Circle first.** The screen freezes with a steel edge, like Circle to Search. You circle, crop, or just talk over a slim composer, and the answer floats up in a card. *Open chat* carries it into the app.
- `c-straight-to-chat.html`: **C · Straight to chat.** The power button opens the JBrain app on a new chat with the snapshot in the composer and Circle and Crop beside it. A *Back to Mail* pill returns you.

- `d-camera.html`: **D · Camera from the sheet** (follow-up, 2026-12-24). D1 (built): a camera button turns the sheet into a live viewfinder with the omnibox floating at the bottom; tap the mic, ask, and Send takes the still. D2, the rival: the button opens Android's own camera app and the photo comes back staged.
- `e-ask-text.html`: **E · Ask about selected text** (follow-up, 2026-12-25, built): *Ask JBrain* in another app's selection menu opens the sheet with the text quoted above the box; nothing is sent until the owner asks. Built with the box's selector kept (owner) and a *Use copied text* pill for menus that leave other apps' entries out.

`assist.css` and `assist.js` are shared mock code; `tokens.css` is the app's, copied verbatim. A is binding (built: `frontend/src/assist/`, `frontend/src/markup/`, `android/app/src/main/java/com/jbrain/app/assist/`); B and C are the rivals, kept for the record.
