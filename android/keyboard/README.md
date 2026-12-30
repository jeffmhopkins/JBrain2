# JBrain Keyboard

**License: GPL-3.0-only** (`LICENSE`), as HeliBoard is. This folder alone is under it: it is its own
Gradle build and shares no code with the JBrain apps beside it, which talk to it only through Android
(an input method's voice shortcut and one content provider). Some upstream assets carry their own
licenses (`LICENSE-Apache-2.0`, `LICENSE-CC-BY-SA-4.0`), and FUTO Swipe's models, which the build fetches, carry
the FUTO Model Weights License 1.0 (see FUTO Swipe under Patches); CleverKeys' model is GPL-3.0.

HeliBoard (https://github.com/HeliBorg/HeliBoard), imported at commit
`106386356f0ff5b13ab6617bca4d1cea4d9513e6` (4.3-beta2), built as `com.jbrain.keyboard` so it sits
beside any HeliBoard the phone already has. Left out of the import: upstream's CI, docs, fastlane and
tools folders, and every dictionary but `main_en-US` and `main_en-GB`.

## Patches

Each is marked `JBrain Keyboard` where it is made.

- `app/build.gradle.kts`: the package name; the version is CI's run number (`JBRAIN_VERSION_CODE`), as
  the JBrain apps' is; 64-bit ARM only; Android 13 and up, since the box signs with APK Signature
  Scheme v3 alone.
- `build.gradle.kts`, `settings.gradle`: Google's mirror of Maven Central first (Central answers CI
  runners 429), jitpack dropped.
- `RichInputMethodManager.kt` `updateShortcutIme`: where the JBrain app can't hear in the keyboard
  (an older app), the mic key opens JBrain voice typing (`com.jbrain.app/.dictate.DictateIme`)
  ahead of any other voice input that is on.
- `Defaults.kt`: key borders and the emoji key on, closer to Gboard; "Always use middle suggestion"
  on, so the typed word stays in the strip's middle (or beside a correction) to be kept as typed.
- Emoji suggestions, as Gboard's: `JBrainEmoji.kt` (new) looks the typed word (or, when it has
  none, the word a space would enter) up in `assets/jbrain/emoji_en.tsv` and puts up to three emoji
  in the suggestions from index 3 on, the strip's right-hand slot, the rest under the long press
  (plurals are listed under their own spelling, a possessive's 's dropped);
  picking one puts it in the word's place, as upstream's emoji suggestions do. Hooked in at
  `Suggest.kt` (typing and swiping), under Text correction → Emoji suggestions, English only.
  It reads the list through `App.jbrain()`: upstream's `App.getApp()` hands the app out once.
  `emoji/build_emoji_words.py` builds the list from emojibase-data's English tags (MIT, from
  Unicode CLDR's annotations; both licenses packed as `jbrain/emoji_en_LICENSE.txt`): a word's
  emoji by how closely it names them, then how often people send them, with a short hand-ordered
  list for words like happy and love, and none for words as common as "the". Upstream's emoji
  dictionaries are a download the keyboard (no internet permission) never makes.
- Next-word guesses after a space, as Gboard's: `SuggestionStripView.setSuggestions` and
  `JBrainBar.suggesting` let the predictions take the JBrain bar's place too (it gave way only to a
  word being typed), except in an empty box, while the mic is on or the box still hearing, and
  while the bar has a note up. Beside the words and guesses, a menu key (`jbrain_ic_bar`) on the
  far left, where the bar has its settings key, brings the bar back over them until the next letter
  is typed (`JBrainBar.peek`), and a Clean up key stays just left of the mic, where the bar has it
  (`JBrainBar.cleanUp`; a long press holds it on). Either brings the bar up, until the next letter,
  so Clean up's pulse or ring shows.
- The clipboard's suggestion (something copied in the last minute) is one paste icon in the JBrain
  bar, just left of Clean up, in place of upstream's pill across the whole strip
  (`SuggestionStripView.setExternalSuggestionView`, `JBrainBar.offerPaste`): a tap pastes it, a
  long press drops it, and any new suggestions take it down, as they did the pill. Autofill's chips still show over the bar.
- `donottranslate.xml`: the name, JBrain Keyboard.
- `AndroidManifest.xml`: sees the JBrain app and its swipe provider (package visibility).
- Voice typing inside the keyboard, as Gboard's mic key does it: `JBrainVoice.kt` (new) records
  and hands the audio to the JBrain app over `IVoice` (`src/main/aidl`, the same file as
  `android/app`'s), which streams each phrase to the box while it is said and hands back the words;
  the mic is opened as a privacy-sensitive capture, so Android gives it the shared mic over an
  ordinary app's, and when another app holds it anyway (a call always does) it starts once more to
  take it back, then says another app is using the microphone for as long as that lasts. From the tap
  until the first sound comes through (the app still binding, a mic still starting or held), a quarter
  of the mic's ring spins (`JBrainSpinner.kt`, new), with a note after 3 s of silence;
  `JBrainBar.kt` (new) is the strip over the suggestions: settings, Clean up, Shorten and More
  formal as icons (`jbrain_ic_*`, a tooltip on a long press names one, except Clean up, whose long
  press holds it on, the ring its only sign: ringed in the accent, it then runs on its own on what each listening typed
  once the mic goes off, `JBrainAi.PREF_AUTO_CLEAN`), the owner's own buttons by their first
  letters, Undo, and the mic, with Clean up pinned just left of it outside the buttons that scroll, which lights while listening with a ring that grows with the voice
  and turns amber while the box is still hearing what was said (`IHeard.working`, the watch's
  amber); a rewrite lights and pulses its own button until the text comes back, and goes with how the
  text was written (`IVoice.rewriteHow`: the phrases dictated and the words swiped that still stand
  in it, so Clean up looks for each kind's slips where they are). A period, comma, ? or ! pressed
  while a phrase's live words show is held for that phrase's end (`JBrainVoice.holds`), in place of
  the recognizer's own, and so is a space (two make ". "), so the live words stay up;
  `JBrainAi.kt` and `JBrainAiScreen.kt` (new) are the keyboard's noise gate, its accent color (the
  swipe trail, the lit mic, a rewrite's busy button) and the owner's own buttons (up to eight, each
  a name and an instruction), under Settings → Voice and AI buttons; `JBrainButtonActivity.kt`
  (new) edits one, opened by a long press on it, with Duplicate, New and Delete. A phrase
  dictated mid-sentence loses the engine's capital when its first word is a plain dictionary
  word (`LatinIME.jbrainKnowsWord`);
  `JBrainMicActivity.kt` (new) asks for the microphone. `JBrainAsk.kt` (new) and `JBrainBar.kt`: the Ask chip opens a panel above the keys
  (a title, a large box and the recent asks on their own row, the strip growing to fit, a down arrow
  over Send to close it, and the recent asks in a last row as tall as the bar that ends in the mic, so
  the mic stays in the bar's spot) for an instruction typed or said each time, applied to the highlighted text
  (or all of it) like an own button, or, in an empty box, writing what it asks for; recent asks that
  differ only by capitals or punctuation are kept once; `LatinIME.getCurrentInputConnection` turns the keys into that box while it is open, and the AI
  buttons read the app's field through `jbrainAppConnection`. `onCreateInlineSuggestionsRequest` asks for
  no autofill chips over a multi-line (message) field. `JBrainUnseen.kt` (new) keeps the keyboard's own screens and
  the Ask box out of the phone's autofill and content capture. `JBrainBackspace.wordStep`: each step of
  a held Backspace takes a word with the spaces and marks after it (a line break is a step of its own),
  through `InputLogic`'s word delete, which no longer doubles up on a long hold. The bar's mic buzzes on start and stop under
  the keys' vibration setting (the strip's toolbar keys already do), and its accent color is offered
  in Appearance too (`AppearanceScreen.kt`). `JBrainHearing.kt` (new) puts the JBrain app's box-or-phone choice for voice
  typing under Voice and AI buttons → Voice typing, through the app's
  `HearingChoice` provider, which answers only this keyboard's signer; its
  Download row opens the app's keyboard setup screen (a signature permission of the app's), where the long
  download runs with that app in front. Hooked in at `LatinIME.java` (the mic key,
  the input view, start/finish), `SuggestionStripView.kt` (the bar gives way to suggestions while a
  word is typed or the cursor sits on one, the mic on or not), `RichInputMethodManager.kt` (the mic key shows with the JBrain app installed) and
  the manifest (`RECORD_AUDIO`).
- `PointerTracker.java` `onKeyRepeat`, `JBrainBackspace.kt` (new), `LatinIME.java` (a haptic tick
  per word): a tap on Backspace is one letter; held, it deletes whole words at once, slowly for the
  first four, then quicker (letters as upstream in a key-event field, a terminal's).
- `KeyboardTheme.kt` (`THEME_JBRAIN`, the night default), `Defaults.kt`: Gboard's dark gray, the
  Rounded style, the suggestion-strip toolbar mode; `ToolbarUtils.kt`: the mic pinned by default.
  The Rounded style's key drawables (`btn_keyboard_key_*rounded*`) have one 7dp corner on every key,
  squarer than upstream's 10dp letters and pill-shaped function keys.
- Every user-facing "HeliBoard" in `res/values*/strings.xml` reads "JBrain Keyboard", but for the
  gesture-data project's credits.
- `JBrainSwipe.kt` (new), `JniUtils.java`: with no swipe library yet, the keyboard takes it from the
  JBrain app's provider (`content://com.jbrain.app.swipe/library`) and keeps it only if it hashes to
  the checksum HeliBoard already expects. The keyboard still has no internet permission.
- FUTO Swipe, the default swipe engine (Gesture typing → Swipe engine). Google's library is a
  choice too when it loaded (dropped 2026-12-27, back 2026-12-29: `Suggest.swipeEngine` had read
  the app through `App.getApp()`, which JniUtils empties at startup, so every swipe had gone to
  Google's library whatever was chosen). The engine that runs is logged each time it changes
  ("swipe engine: futo"); a phone set to Google's without its library gets FUTO. `futo-swipe/build.sh` builds FUTO's GPL-3.0 swipe library (gitlab.futo.org/keyboard/swipe-library,
  ExecuTorch underneath) for arm64 from a pinned commit, adds `futo-swipe/jbrain_trie_jni.cpp` to it,
  and fetches its models by checksum from a pinned Hugging Face revision; the Gradle build runs it
  (`futoSwipe`, before `preBuild`) and packs `futo-swipe/out/` into the APK. The models are under the
  FUTO Model Weights License 1.0 (packed beside them as `futo_swipe/LICENSE.md`), which asks for a
  visible "Powered by FUTO Swipe": a row under the engine picker and an About entry, which
  links to the library's source. `org/futo/ml/inference/SwipeDecoder.kt` is the library's Kotlin
  interface, unchanged. `JBrainFutoSwipe.kt` (new) feeds it the letter keys' centers and the swipe,
  both scaled to the letter keys' box, and a trie of the main dictionary's and personal dictionary's
  words for the language; the QWERTY decoder and the English context model are added for QWERTY
  English; a letter the layout lacks is swiped as its base letter (café as cafe). Hooked in at
  `Suggest.kt` (a swipe's suggestions; until FUTO's words are built, a few seconds after the first
  swipe in a language, the dictionaries answer when Google's library is loaded and nothing does
  otherwise, since the open engine has no gesture code and crashes on a batch lookup),
  `JniUtils.java` (`sHaveGoogleGestureLib`), `PointerTracker.setKeyDetector` (the touch correction,
  so a swipe's points sit where the keys are) and `proguard-rules.pro` (the classes the library's
  native half builds). The build's codegen venv comes from pinned, checksummed wheels, since what it
  runs ends up in the published APK.
- CleverKeys' swipe model, the other choice in the same picker (CleverKeys under Swipe engine).
  `tribixbite/cleverkeys/swipe` holds CleverKeys' (https://github.com/tribixbite/CleverKeys, GPL-3.0)
  featurizer, emission model, trie and beam search, copied from a pinned commit (headers name it; two
  marked edits drop references to its files not copied). Its encoder (`cleverkeys_swipe/ctc_swipe_encoder.onnx`,
  GPL-3.0, trained by CleverKeys from scratch on MIT-licensed swipes) is fetched by checksum by
  `futo-swipe/build.sh` and run with ONNX Runtime (`onnxruntime-android`, MIT). `JBrainCleverSwipe.kt`
  (new) reuses FUTO Swipe's layout frame and words, and an About entry credits it; CleverKeys'
  LICENSE and NOTICE and ONNX Runtime's license are packed beside the model. Latin layouts only: the
  model is CleverKeys' Latin encoder, so another script's layout gets no suggestions from it.
  `JBrainCleverSwipeTest` runs the model on the JVM (`./gradlew testDebugUnitTest` here; no CI job
  runs the keyboard's tests). On 581 of FUTO's test swipes with the same 32k-word list as FUTO
  Swipe's check: 80% right first (FUTO Swipe 89%). The APK grows by about 9 MB (ONNX Runtime).
- Removed: HeliBoard's gesture-data study (NLNet), which could record swipes into a local
  table for the owner to email to its researchers. Its screens, utilities, toolbar key, keyboard
  indicator, mail-attachment provider and test are gone, and `Database.kt` (version 4) drops the
  `GESTURE_DATA` table and any export zips it left in `files/gesture_data`. The gesture-data strings stay in the translations, unused.
- Settings trimmed: Toolbar and Secondary layouts leave the main list (the JBrain bar owns the
  toolbar), Advanced loses "Load gesture typing library" (the JBrain app supplies it), and About
  loses HeliBoard's wiki and community links but keeps the license and a "HeliBoard source code"
  entry crediting it (`jbrain.xml`, `donottranslate.xml` `app_slogan`).

## Building

`ANDROID_HOME=… ./gradlew assembleRelease` here, with the NDK `android/setup-android-sdk.sh` installs.
The first build also builds FUTO Swipe (`futo-swipe/build.sh`: about 3 minutes, python3-venv and cmake,
and a few hundred MB of downloads into `futo-swipe/work`).
The release build is unsigned; the box signs it (`backend/src/jbrain/owner_tunnel/app_release.py`).
To take a newer HeliBoard, import it again over `app/` and reapply the patches above.
