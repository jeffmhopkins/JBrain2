# JBrain as the phone's assistant: hold the power button for jerv

> **Status:** In progress · **Last verified:** 2026-12-27 · **Waves:** A✅ A2✅ A3✅ A4✅ A5✅ A6✅ A7✅ A8✅ A9✅ A10✅ A11✅ A12✅ A13✅ A14✅ A15✅ A16✅ A17✅ A18✅ A19✅ A20✅ A21✅ A22✅ A23✅ A24✅ B◻️ C◻️ D✅

The owner, 2026-12-24: replace the long press of the power button with JBrain, see what is on the
screen, circle or crop it, and carry on as an ordinary chat in JBrain. Direction **A, the peek
sheet**, picked from three (`../mocks/phone-assistant/`; B "circle first" and C "straight to
chat" kept as the rivals). "Let's build it out. We can iterate if we need to after build."

## How it works

- **Android's assistant slot.** The phone app (`com.jbrain.app`) declares a voice interaction
  service (`assist/AssistService`, `AssistSessionService`, `AssistSession`, a do-nothing
  `AssistRecognizer` that Android insists on), so it shows up in Settings → Apps → Default apps →
  Digital assistant app. Picked there, a hold of the power button (with that gesture set to
  "Digital assistant") or the corner swipe opens a session. Switching back to Gemini is the same
  setting. Nothing listens for a wake word: Android keeps that for Google's own apps.
- **The screen.** With the switch that shares the screen on in the same settings ("Use screen and
  app data" on a Pixel, "Use screenshot" elsewhere), Android hands the session a picture of the
  screen. The Pixel 10 Pro's power button opens the session with only its source flag
  (`SHOW_SOURCE_ASSIST_GESTURE`, 4: `assist.show` in the Trail, 2026-12-24), so Android never takes
  the screen there although the switch is on. Asking again from the session alone
  came back stripped too (flags 4, `again: true`, 2026-12-25): Android drops the screen flags from
  an assistant's own ask unless its app is in the foreground ("VIS self trigger not allowed"). So
  with no screen offered the sheet opens first, still see-through and drawing nothing, and once it
  is resumed asks through the session (`AssistSession.askForScreen`, `show(…, SHOW_WITH_ASSIST |
  SHOW_WITH_SCREENSHOT)`); the page waits for that answer (`AssistShot.afterShot`, at most 5 s)
  before it draws anything the picture would catch. The owner's switch still decides: off,
  Android answers with no picture. A hold dismissed while it asks stays dismissed. `AssistShot`
  keeps it in memory only (JPEG, at most 2560 px, five
  minutes, gone when the sheet closes) and the app serves it to its own WebView at
  `/__assist/shot.jpg`, a path the box never sees. Apps that block screenshots come through
  blank, and without the setting the sheet opens with no picture. The web app's service worker
  passes the page's fetch on from its own side, which a WebView's page client never sees, so the
  app answers the path from its service worker client too, and only while a sheet is open. With
  no picture the 404 carries `X-Assist-Shot` (`off`, `none` or `late`) and the sheet says why, an
  `off` with a button to Android's assistant settings (`__jbrainAssist.settings`). The session
  leaves `assist.show` and `assist.shot` lines in the app's Trail (flags and whether one came,
  never the picture) for the debug API's phone logs.
- **The sheet.** `AssistActivity` is the app's `MainActivity` in assistant mode: a see-through
  window over the app underneath, signed in with the phone's own key as the app always is,
  showing the web app's `/assist` page (`frontend/src/assist/AssistApp.tsx`). The page draws only
  the app's own `Omnibox`, floating in Home's glass over the app underneath (no tray), and the
  answer in a glass card above it: the `Omnibox` (Entry, Research and Brain), the snapshot
  staged in it with the box's ✕ and Mark up chips, and the mic beside Send but off until tapped.
- **The chat.** A Research send starts a new jerv chat and a Brain send a Curator one, each with
  the scopes a new chat of that tab gets in the app, marked `from_assistant` (migration 0383) so
  the Chats list pills it *assistant*. The staged files go as that turn's attachments and the
  reply streams into the sheet. Follow-ups stay in the same chat. An Entry is sent straight to the box;
  one the box can't be reached for goes in the app's own outbox (the sheet never flushes it, as
  the app underneath may be), and the app sends it the next time it is open. That is the one way
  a screenshot outlives the sheet: in the outbox on the phone, until it is sent. Stop also cancels the run at the box (found by the chat's live run if its id has not come
  back yet); a turn stopped before it went out is taken back, words and picture kept to resend. *Open in JBrain* (the expand button, or the
  button under the answer) hands `chat:<id>` to the app through the bridge
  (`window.__jbrainAssist.open`), which holds it the way a notification's tap does
  (`notify/Tapped`) and opens the app on that chat. Tool cards show there, not in the sheet.
- **Mark up** (`frontend/src/markup/`), after a Pixel's screenshot editor: Delete, Undo, Redo and
  Save on top; Crop (rounded corners on the picture), Pen, Highlighter, Eraser and Text, each
  marking tool with a colour and a size. It works in the picture's own
  pixels and burns the marks into a new JPEG. The same screen opens from a **Mark up** chip on
  a picture staged in the sheet's box (the app's own composer has none since A23).
- **Locked phone.** The sheet asks Android to unlock first (`requestDismissKeyguard`) and loads
  nothing until it has; cancelled, or the screen going off meanwhile, it closes. Android gives no
  screenshot on the lock screen.
- **One sheet at a time.** A second hold replaces the sheet (`CLEAR_TASK`), and a sheet closing
  late clears only its own hold's screenshot (`AssistShot.generation`). Only the sheet's WebView
  answers `/__assist/shot.jpg`; the app's own answers 404, so the path never reaches the box.
  Until the page has drawn, a tap anywhere closes the see-through window.

## Waves

- **A ✅ The peek sheet** (this plan's first PR): the sheet, the chat, Mark up.
- **A15 ✅ The screenshot only under the sheet; a thinner glow (owner, 2026-12-26):** the flicker
  stayed on build 317 (which opens in ~150 ms, `assist.drawn`), and the owner put it on the
  screenshot: a still of the screen laid over the live one never quite matches it. It is now
  clipped to the sheet (`clip-path` from the sheet's `offsetTop`), where the glass blurs it;
  above, the app itself shows through the see-through window. The edge glow is half as wide.
  The WebView also stays clear (`alpha` 0, so its touch guard still holds) until `/assist`
  commits (`drawn`), so nothing of the start page shows. That was taken for the flicker; it was
  not (A16).
- **A24 ✅ Swipe the answer away (owner, 2026-12-27: "if I side-swipe the response bubble, it
  should just kind of clear the previous conversation… separate quick fact checks"):** a
  sideways swipe on the answer card slides it off and the next question opens a new chat; the
  old one stays in the chat list. A reply still streaming springs back instead.
- **A23 ✅ Mark up back out of the app's own box (owner, 2026-12-27: "you've changed how the
  Omnibox works in the main application as well, the spacing is all wrong, and I don't want the
  markup on there"):** wave A had put a *Mark up* chip on every staged picture in every composer,
  and its 44px hit area stretched the app's attachment row. The chip is now the assistant's alone
  (`markupChips`), and the row's centring with it.
- **A22 ✅ The screen goes only when asked; Mark up zooms; centred camera icons (owner,
  2026-12-27):** the sheet opens with nothing attached, and the screen above the box is the
  screenshot's switch: a tap attaches or removes it, a long press attaches it and opens Mark up.
  Mark up pinch-zooms and pans with two fingers on any tool. The camera's ✕ and flip sat right of
  centre in their circles: the global `button` padding squeezed every fixed round button's glyph
  off its middle, so each such rule now sets its own padding and `roundButtons.test.ts` fails a
  new one that doesn't.
- **A21 ✅ The mic rings like the keyboard's (owner, 2026-12-27: "operate the same as my keyboard
  does. with the border that reacts to sound? and then we can remove that line that's above
  it"):** the omnibox's listening mic takes the keyboard's look (`JBrainBar.lit`), a filled disc
  whose ring grows inward with the voice and turns amber while a phrase is at the box, and the
  *Listening* / *Paused* strip over the box is gone (it stays for an error). The omnibox is one
  component, so the app's own box changes with the assistant's.
- **A20 ✅ The sheet seen as soon as it is up; the camera holds its shot (owner, 2026-12-26):**
  build 338's first openings logged `assist.shown` at ~210-260 ms and `assist.drawn` at ~690-720
  ms after the window opened, and the WebView stays clear until it is told: the page was ready
  ~450 ms before anyone could see it. The page's own word (`assistShown`) now reveals it too. And
  the viewfinder ran on while a still encoded ("the video still updates for a second or two…
  feels like huge delay"): the picture was always the tap's (`drawImage` runs before the first
  await), but the preview now pauses on it at once, and the still is decoded before it replaces
  the viewfinder.
- **A19 ✅ The band under the omnibox (owner, 2026-12-26: "below the omnibox… I updated server
  and app, still occurring"):** in the third recording the navigation bar's strip changes for
  ~80 ms on every opening, ~0.8 s before the box: darker over the home screen (71 → 49) and
  lighter over JBrain's Ops page (13 → 21), so not a plain black scrim. The suspect is the
  voice-interaction session's own window, which is up about that long and whose platform theme
  is translucent-navigation; unconfirmed until a recording shows the band gone. It draws nothing,
  so it is now never shown (`setUiEnabled(false)`): a shown one also flags a voice window to the
  system bar, which recolours its strip. The sheet asks for no navigation-bar scrim either.
- **A18 ✅ Where an opening's time goes (2026-12-26):** on build 328 `assist.drawn` moved from
  ~250 ms to ~690 ms after the window opened. Since A16 the page paints nothing until the sheet
  shows, so `drawn` now waits for that, and the log can no longer tell the page's load from its
  wait for the screenshot. The page now tells the app when it showed (`__jbrainAssist.shown`),
  and the app logs `assist.shown`: `ms` since the window opened, plus the page's own `mount`,
  `shot` and `page` times (ms since it began loading), and `by`: `picture`, `none` or `cap`
  (the 400 ms limit).
- **A17 ✅ The box see-through for its first frames (owner, 2026-12-26: "Bottom of screen has a
  box that flickers", a third recording on build 328):** no dark frame any more. As the box faded
  in, for ~100 ms the app showed sharp through it, then the glass went dark: the page showed once
  the screenshot had arrived, before the phone had decoded the full-screen JPEG under the glass.
  It now waits for the picture's `load` and `decode()` (the 400 ms cap still holds). A Chromium
  screencast at 8x CPU throttle shows the box's first frames short of the picture before, and
  none after.
- **A16 ✅ The dark frame, found and reproduced (owner, 2026-12-26: "Still flickering", with a
  second recording on build 325):** the dark frame is the app's own background, `#0e0f11`
  measured in both recordings, and it lands as `/assist` commits (`assist.drawn`), not as the
  window opens. The page painted `body { background: var(--bg) }` until React mounted and set
  `.assist-root`. Reproduced in Chromium with a see-through background and a screencast: the
  first frame of `/assist` was opaque `#0e0f11`. `index.html` now sets the class in an inline
  script before the first paint, and the same screencast shows no opaque frame.
  In the same wave (owner: "make sure the glow follows the rounded corners… lower the max
  brightness by half and reduce glow width by half"): no maker publishes the Pixel 10 Pro's
  corner radius, so the app asks the phone (`RoundedCorner`, passed as `?corner=`) and the glow's
  mask follows that curve; its peak is 48% (was 95%) and it fades out within 18px.
- **A14 ✅ Quicker, no flicker (owner, 2026-12-26: "almost two seconds… a little flicker"):**
  the screenshot is ready ~20 ms after the hold (`assist.shot`), so the wait is the sheet's
  sign-in and page load. Its sign-in now skips the home-address lookup (`StartPage.QUICK`, a
  round trip of up to 1.5 s the app's own start makes anyway), and `assist.in` / `assist.drawn`
  log how long the sign-in and the page took. The page stays unseen (`.assist-hold`) until the
  screenshot is in, or 400 ms (`SHOT_HOLD_MS`), so it no longer flicks from solid glass to
  see-through; the edge glow's pulse is on its own layer.
- **A13 ✅ A glow round the screen's edge (owner, 2026-12-25, after Google's circle-to-search
  tint):** while the sheet is up, the app's own colours (steel, teal, amber, the chat lane's
  blue) sweep round the frame and fade out a little way in (`.assist-glow`), over the
  screenshot and under the box, which is unchanged. Its colours turn slowly round the frame
  while it pulses (owner: "slowly rotate around and pulse at the same time"; the first pulse,
  40-80%, was too faint to see), and it holds still under reduced motion.
- **A12 ✅ The screenshot in the full chat, mid-answer (owner, 2026-12-25):** *Open in JBrain*
  while the answer was still coming showed the owner's words without the screenshot sent with
  them: the transcript binds a turn's files to its message only once the turn ends. The live
  run now carries them too (`question_attachments` on `GET /api/chat/sessions/{id}/live-run`,
  this chat's own uploads only), so the attaching chat's bubble shows the picture at once.
- **A11 ✅ Fades in and out (owner, 2026-12-25):** the sheet fades in as it opens (0.22 s, the box
  rising 12px with it) and fades out however it closes, a back gesture included: the app fades
  the window to nothing (180 ms, the system's animation scale applied) and only then finishes, so
  A10's "nothing left to slide" still holds.
- **A10 ✅ Leaving, the last words, a smooth answer (owner, 2026-12-25):** a back gesture slid
  the sheet away with its screenshot like a picture; the theme now has no window animation, and
  the sheet empties and finishes once a frame has drawn it empty, so whatever Android animates
  moves nothing. A pause or stop tapped while the last words were still in the page's audio
  graph lost them. The mic now stops at the tap (an early 600 ms listening tail was reverted at
  the owner's word: "I don't want you listening after I turn off the mic"), and the graph runs on
  two more audio blocks (`DRAIN_BLOCKS`) with the mic already off to hand over what it had
  captured (`useDictation.ts`).
  The answer card scrolls over a glass layer of its own, fades at its
  edges, and stops following a reply once scrolled back up.
- **A9 ✅ Readable box, one bottom row (owner, 2026-12-25):** over a busy home screen the box's
  glass still let icons through its words, so the sheet's glass is thicker than Home's (80%
  tint, 24px blur). A staged picture's chips (*screen.jpg*, *Mark up*) share the bottom row with
  the camera, paperclip, mic and send instead of a row of their own.
- **A8 ✅ Ask about selected or copied text (owner, 2026-12-25; mock
  `docs/mocks/phone-assistant/e-ask-text.html`):** *Ask JBrain* in other apps' text-selection
  menus (Android's `PROCESS_TEXT`, `assist/AskText.kt`) opens the same sheet, the same box with
  its selector (owner: "the same Omnibox everywhere"), on Research (jerv), with the text quoted
  above it and its app named. Menus that leave other apps' entries out (the Claude app's own
  *Select text* shows only Copy and Select all) are covered by copying: once the sheet has focus,
  the one moment Android lets it read the clipboard, a copy from the last two minutes is offered
  as one pill, *Use copied text*; a copy marked sensitive (a password manager's) never is. The
  quote goes with the words as a Markdown blockquote (an Entry's body too), × drops it, and it
  lives in memory for that one sheet (`AssistQuote`, served at `/__assist/quote`).
- **A7 ✅ After the switch worked (2026-12-25):** closing the sheet slid the whole screen down,
  since Android's window animation moved the screenshot laid under the glass with it; the sheet's
  window now comes and goes with no animation and the box alone rises in (`assist-rise`). The
  box starts at one line, not the chat's two-line floor, and a picture's chip no longer
  stretches to Mark up's 44px hit area (`.staged-files` centres its chips; the assistant's box only, since A23).
- **A6 ✅ The accessibility switch:** build 274 asked through the service 427 ms after the sheet
  resumed and still got flags 0, so Android won't hand a power-button assistant the screen however
  it asks. `AssistScreen` is an accessibility service that can do one thing, take the screen
  (`canTakeScreenshot`, no event types, no window content), and only when a hold asks. The owner
  turns it on once ("JBrain screenshot" under Settings → Accessibility). With it on, the hold takes
  the screen before the sheet draws, as if Android had offered it. With it off, the foreground
  ask still runs (other phones may answer it); when that comes back stripped the box says *No
  screenshot yet* and shows one glass pill, *Turn on screenshots*, which the app answers
  (`/__assist/screen-setup`) by opening the switch's own settings page. On Android 13+ an app
  installed outside a store may find the switch greyed out until App info → ⋮ → *Allow restricted
  settings*. Opening Settings closes the sheet; the owner holds the power button again after. Only the
  sheet's own fetch (GET with `X-Assist-Setup: 1`) opens it, so no frame or `<img>` can.
- **A5 ✅ After the fourth try:** build 251 asked 36 ms after the hold and got flags 0, so the
  foreground check hadn't caught up. The sheet now waits 400 ms after it resumes, then asks through
  the service's own `showSession` (what the snipsearch project used on Android 17), falling back to
  the session's. The answer's citations, which drew as bare full-size buttons, now share the chat's
  markdown styles (`.assist-jerv` in the markdown scope). Open in JBrain shrinks to a quiet corner link, and the glass with no screenshot is fully solid. The camera's top row sat over the status bar's clock (the sheet reaches up under it and the app's padding zeroes `env(safe-area-inset-top)`), so the app passes the bar's height as `/assist?top=`. The sheet now reaches under the navigation bar too (the camera's picture stopped short of it): the app passes its height as `?bottom=` and updates `--assist-bottom` as the keyboard comes and goes. The viewfinder stays hidden until its first frame plays, and the app's WebView has a blank default video poster, so the grey play button no longer flashes.
- **A4 ✅ After the third try:** the screen asked for from the foreground, and the glass. A page
  can't blur another app's window, so the box's glass blurs the screenshot laid exactly over the
  app instead; with no screenshot the glass goes near solid (92%) so its words stay readable.
- **A3 ✅ After the second try:** no tray (the box floats in Home's glass over the app), the
  screenshot asked for again where the hold brings no screenshot flag, the reason in the box's
  placeholder, and paused dictation no longer amber anywhere.
- **A2 ✅ After the first try on the phone:** the mic starts off, the app's own omnibox, the
  screenshot through the service worker, why none came, and the *assistant* pill.
- **B ◻️ Questions while locked.** Mock A frame 6: ask without unlocking, with no snapshot and no
  notes, chats or owner data. Needs a box-side jerv mode that reads nothing of the owner's (a
  locked phone is anyone's hands) and a native panel, since the owner's page must not load over
  the lock screen. Not started; the owner decides whether it is wanted.
- **C ◻️ Seen on the phone.** Still to try on the owner's Pixel: the power-button hold and corner
  swipe reaching JBrain, the screenshot arriving within the session's 1.2 s wait, the camera picker from the sheet (the sheet stays open while a picker is
  up), and *Open in JBrain* landing in the app's existing task. Fix what that shows.
- **D ✅ Camera from the sheet.** The owner, 2026-12-24: one button on the sheet to go to the
  camera, point it at something and ask what it is by voice. Stills, not video. Mock
  `../mocks/phone-assistant/d-camera.html`, D1 built (`assist/AssistCamera.tsx`): the box's
  Camera button turns the sheet into a live viewfinder (`faceCam.startCamera`, stills up to
  1600 px) under the same box; Send takes the still at that moment and sends it with the words
  (an Entry too), the shutter stages it in the box instead, and the still stays behind the sheet
  while the answer comes. Nothing is recorded, and the camera stops when the viewfinder closes.
  The app's existing camera permission path (`onPermissionRequest`) asks for it the first time,
  and the sheet stays open under that question. Turning to the camera takes the hold's
  screenshot out of the box: the owner is asking about what the camera sees now.

## Security

- The page loads only after the phone is unlocked, in the app's own WebView, under the same
  owner-CA pin, client certificate and bridge origin checks as the app itself.
- The screenshot never leaves the phone unless the owner sends it, and then only to the box as an
  ordinary chat attachment. It is never written to disk.
- `assist_open` takes only an id that matches the notification tap grammar (`Tapped.allowed`),
  so a page can't steer the app anywhere a notification couldn't.
- The assistant activity is not exported; the voice interaction service is bound only by the
  system (`BIND_VOICE_INTERACTION`).
