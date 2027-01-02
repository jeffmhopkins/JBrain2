# Live dictation: words while you talk (Parakeet Unified on the box)

> **Status:** In progress · **Last verified:** 2027-01-02 · **Waves:** L1✅ L1b✅ L2◻️ L3◻️

The owner, 2026-12-27: "the goal is to have a gboard type experience". Gboard shows the words of a
phrase while it is still being said; JBrain dictation showed nothing until each pause, because
Parakeet TDT v2 (`PARAKEET_STT_PLAN.md`) hears whole phrases only. Shown NVIDIA's own figures,
the owner picked Parakeet Unified over Nemotron Speech Streaming ("Sounds like parakeet unified is
what we want then"), asked to keep the current Parakeet as the other choice, and asked for both
on the Models list ("we might need an extra tab in here"). The phone's own model stays as it is
until the owner has tried the box version ("don't apply it to the phone yet").

## 1. The model and why

| Model (NVIDIA model cards, Open ASR average WER, no punctuation) | After the phrase | ~0.56 s behind | ~0.16 s behind |
|---|---|---|---|
| Parakeet TDT 0.6B v2 (what the box runs) | 6.04% | 69.55% (not a streaming model) | — |
| **Parakeet Unified 0.6B** (`nvidia/parakeet-unified-en-0.6b`) | 5.91% | 6.52% | 8.44% |
| Nemotron Speech Streaming 0.6B | 6.92% | 7.09% | 7.84% |

Unified is a FastConformer-RNNT trained for offline and buffered streaming at once, English with
punctuation and capitals, under the NVIDIA Open Model License. Buffered streaming recomputes
about 5.6 s of left context for each chunk, so it costs far more CPU per second of audio than a
batch decode; it runs only while a dictated phrase is being said.

**Measured in a dev container** (4 slow cores, 4 threads, the 560 ms export): about 0.35 s of CPU
per 0.16 s chunk, about twice real time, so here it falls behind; the 1120 ms export (0.56 s
chunks) ran at 0.62x real time. The box's 16 Zen 5 cores on 8 threads should be several times
faster, which L2 measures. Resident memory with the model loaded was about 0.8 GB, and it sat
beside Kokoro's onnxruntime in one process without trouble.

## 2. Decisions

| Decision | Choice |
|---|---|
| Runtime | sherpa-onnx 2.0.4 (k2-fsa, Apache-2.0), whose `nemo_transducer` online recognizer keeps the feature window and decoder state between chunks. Installed in both of `tts-stt`'s interpreters, non-fatal. Hand-writing buffered streaming on bare onnxruntime was the alternative; the feature normalization over each window is the part most likely to be subtly wrong. |
| Weights | csukuangfj2's sherpa-onnx int8 export with 560 ms of latency (0.16 s chunks, 0.4 s right context), pinned by revision and SHA-256 in `Dockerfile.tts-stt`, baked at `/opt/parakeet-unified` (0.65 GB). The 1120 ms export shares the same weights file and differs only in its 42 MB encoder graph, so it is a cheap swap if the box cannot keep up. |
| Where it runs | `tts-stt`, `deploy/tts-stt/stt_live.py`, behind `POST /stt/live` (open), `POST /stt/live/<id>` (more audio, answers the words so far), `POST /stt/live/<id>/end` (last audio, answers the phrase) and `DELETE /stt/live/<id>`. One model, sessions decoded one at a time, at most 6 open, abandoned ones let go after 30 s, the model after 10 idle minutes. |
| Quiet audio | The batch leveler cannot run on a phrase not yet finished, so `stt_live.Lift` keeps its numbers as a running make-up gain: loud speech so far raised to -20 dBFS by at most 48 dB, eased half way per chunk, peaks under -1 dBFS. |
| The choice | One setting, `dictation_engine` = `parakeet-unified` (the default since the owner's first use, 2026-12-27) or `parakeet`, through `GET /api/dictate/engines` and `PUT /api/dictate/engine`. It changes dictation only: voice notes, the room panel and every other recording stay on Parakeet TDT. |
| Where it is chosen | LLM Settings → Models gets a **Speech** filter. Both engines show there with a speech chip; the one in use says *In use*, the other offers *Use* (grayed until the box has built it). On Catalog they show as built in, with nothing to download. The rows reuse the Models card's own row, chip and button, so no new surface was mocked. |
| How live words travel | The phone already streams each phrase to `POST /api/dictate` while it is said. Each upload now carries `?listen=<id>&n=<k>`, and the phone opens one server-sent event stream per listening, `GET /api/dictate/live?listen=<id>`. The api passes each phrase's audio on to `/stt/live` (at least 0.16 s per call; while a call is out, what arrives waits for the next, so a slow model falls behind without queueing calls) and publishes `{n, text}` on each change and `{n, done}` at the end. The phrase's final words still come back on its upload, so a lost event stream loses only the live words. A box with the batch engine chosen answers `{"live": false}` and the phone closes the stream. |
| Fallback | Any live failure (no model, a 503, a call past 8 s) hands the whole phrase to Parakeet TDT on the same request. So does a live engine more than 1.5 s behind the speaker when the phrase ends (unsent plus in-flight audio), and a phrase end that takes the live engine more than 4 s: the phone gives up on a phrase at 25 s and sends it again, so the live wait and the batch decode (20 s at most) must both fit under that. Every phrase that was heard live sends its `done`, however it ended (a refusal, a dropped upload, a fallback). |
| Nothing kept | The owner, 2026-12-27: "I turn on the dictation button in the keyboard, talk a bunch, hit the button again, and nothing actually gets transcribed". The trail showed a listening with 4.4 s of loud audio whose phone gate kept no phrase, so nothing was ever sent. The JBrain app now keeps the whole listening beside the gate (`Rescue.kt`, from just before its first sound, up to the box's 30 s phrase cap): when no phrase was kept but 0.6 s or more was louder than a room, all of it goes to the box as one, and the keyboard is told *No words were heard* (or the box trouble) when that comes back empty. `keyboard.listened` logs `loud_ms`, `phrases` and `kept`, and `keyboard.rescued` each rescue, so the next miss says whether the gate never opened or dropped what it opened. |
| Why it stopped | The owner, 2026-12-28: in a long dictation the words "stop and go orange, and the underline will go away, and then it won't listen anymore". The keyboard has no internet, so it tells the JBrain app over `IVoice.noted` (gated by `com.jbrain.voice.NOTED`): `keyboard.mic_stopped` with why (tap, idle, mic_failed, hidden, crossing, rewrite, ...), `keyboard.live_lost` when live words could no longer be taken back out of the field, and `keyboard.trouble`. The app adds `keyboard.phrase` for a phrase whose words took over 3 s, went again whole, or were lost, and sends the trail after each listening rather than only when the app opens. |
| Easing in | The owner, 2026-12-28, asked for each word to fade in over about 300 ms, "in all locations". The keyboard can't fade text in another app's field (the app draws it; an input method sends characters and fixed-color spans only), so new live words come in one at a time instead, all of a burst within the set time (`JBrainAi.easeMs`, 300 ms by default, 30 ms a word at least). JBrain settings has the switch and the time. The final words still land in one edit. |
| Dictation first | The owner, 2026-12-28: "sometimes I talk for a whole sentence before it actually transcribes it". The logs showed a batch of 64 local model calls (a debug-console accuracy test) running at the time: every live call took twice as long, and a phrase fell behind and lost its live words. While audio arrives, the api marks a hold (`jbrain.llm.dictation_hold`, a settings row both processes read, 20 s past the last audio), and a NEW local call for background work (a worker job, a debug batch, or a call no owner-facing surface named) waits before it starts, 90 s at most. Chats, Dave, games and Clean up never wait, and a call already running finishes. The keyboard also now takes live words out of the field when they are no longer just before the cursor (an empty composing set), rather than leaving them underlined. |
| Logs that outlast an update | The owner, 2026-12-28, runs Ops → Update several times a day, and the phone's trail lived in the api's memory, so each update threw away the dictations being asked about (the box's own container log goes with it). The trail is now kept a week in `app.phone_trail` and read back when the api starts, and the box writes its per-phrase timings into the same trail as the phone `box` (live and whole-phrase engine times, falling behind, dropped phrases): timings and events only, never words. One `GET /api/debug/phone-logs` shows both sides of a dictation (`docs/runbooks/DEBUG_ACCESS.md`). |
| Sent mid-phrase | The owner, 2026-12-29: "I hit enter while the [underline] was still under the whole message. the message sent, and then the message was rewritten as the keyboard finished the dictation." The phrase's final words landed after the send and were typed into the emptied box. Now when Enter is the field's send (not a new line) while live words show, the keyboard commits them and any held keys so the message goes as shown. When the app's own Send empties the box under them, the box is taken as sent. Either way, the answers that land afterwards for phrases said before the send are dropped, up to and including the one whose live words went (`JBrainVoice.SentWith`, only from that listening, and with no live words showing the phrases still out; at most 3 phrases or 15 s). The app restarting the field empty on its Send counts too, and the next phrase's live words resume once the window closes. The keyboard notes `keyboard.sent_over` and `keyboard.phrase_dropped`. |
| Speech past the send | The owner, 2026-12-29: "I just did the thing where I sent a message and it popped back up." One long phrase ran across the app's own Send, and the keyboard never took the box as sent, so the phrase's final hearing typed the sent sentence back into the emptied box, followed by what came after. Every selection update now checks for an empty box while words are still coming, before any filter that takes an update for the keyboard's own late echo, and whether or not live words show (`boxEmptied`). A send takes only the words of the open phrase that the box showed (`phraseShown`). Later live guesses and the final hearing of that phrase have those words taken off their front (`afterSent`, which lines up most of the words in order, since a hearing revises a word or two), and what was said after the send goes into the next message. The trail notes `keyboard.box_restarted` and `sent_over` with `live` and `heard`. |
| Erased mid-phrase | The owner, 2026-12-31: while the whole phrase was underlined, "I backspace it all, and after it erases, then transcription turns yellow, and it refills it". Backspace stepped the live words aside like any key, so one press took the whole underlined phrase, and the phrase's final hearing then typed it all back. Now Backspace (or delete-word, or a hardware Delete) over live words makes them the field's own text and erases a letter at a time, as Gboard does. The words it kept are taken off the front of that phrase like a send's (`SentWith`), so its final hearing brings back only what was said after them, and erased text stays erased. The keyboard notes `keyboard.live_kept`. |
| The final words | The live engine's own, at 6.5%. Redoing each phrase on Parakeet TDT at the end (6.0%) was offered as an idea and not asked for; L3 if the live finals read worse in use. |
| In the keyboard | The words show in the field as composing text (underlined, not yet the field's own), the way Gboard does, read once at the start of each phrase for where they go. When the phrase's words land they replace it through the usual placement. Composing text is taken away on any status, on done, on leaving the field, and when a key is pressed (Backspace instead keeps them as typed and erases into them), a word is swiped, a suggestion is picked or a hardware key is pressed; after that no more live words show until that phrase lands. A tap that moves the cursor takes the live words out of the composing span before the typing engine can commit them, and puts the cursor back where the owner tapped. Before replacing or clearing them, the keyboard checks the field still ends with exactly what it showed; if not (the app rewrote the field), it leaves the field alone. Inside a word or over a selection, no live words show, because the phrase will replace them. The phone marks a phrase done when its words land, so a late live update can't show beside them. |
| A keyboard word left open | The owner, 2027-01-02 (a recording): ten seconds of the app's own dictation showed nothing, then landed doubled beside the keyboard's. The composer holds phrases and live words while the keyboard composes a word, and a composition the keyboard never ended kept that hold on until the box lost focus. A word no key has touched for 1.5 s no longer counts as being typed. The box also lets go of focus when the keyboard is put away, so a mic tap no longer brings the keyboard back, and a tapped Send puts it away on a touch screen. |
| On the phone's own model | Live words by hearing the phrase so far again, about once a second, on the Parakeet TDT already on the phone (`Glimpse.kt`), both when the keyboard is set to the phone and in the box-down fallback window (`Spare`). Parakeet Unified itself was measured for the phone first and left on the box (L3). Each glimpse waits twice as long as the last took, the model is never asked twice at once (a glimpse skips while a phrase's own words decode), and a phrase's live words go when its words land. The first phrase after the box falters is still heard whole only. |

## 3. Waves

### L1: the engine, the route, the choice, the keyboard ✅

- `stt_live.py`, the `/stt/live` routes and health fields, the Dockerfile bake and sherpa-onnx.
- `jbrain.dictate_live` (listenings, the live phrase pump, warm-up on stream open), the
  `/api/dictate` live path with batch fallback, `/api/dictate/live`, `/engines`, `/engine`.
- The Models card's Speech filter.
- The JBrain app's `LiveWords` and `IHeard.partial` (appended to both copies of the AIDL, so an
  older keyboard never hears it), and JBrain Keyboard's composing-text live words.
- Tests: the session lifecycle, caps, reap and gain on a scripted recognizer; the routes; the
  Dockerfile pin; the api's live path, fallbacks and choice; the Speech rows; `LiveWords`.

### L1b: the composer's live words ✅

The web app's composer (the omnibox, in the Android app and the browser alike) shows live words
too (owner, 2026-12-27: "replacing the dictation button in the Omni box ... to use the streaming
service"). `liveDictation.ts` streams each phrase as it is said (a `fetch` with a stream body,
`duplex: "half"`, which needs HTTP/2, so only where `canStreamUploads()` says the browser can)
to the same `POST /api/dictate?listen=&n=` the keyboard uses, and reads the same
`GET /api/dictate/live`. `PhraseCutter.live` reports each phrase as it opens, its audio, and how
it ended. The omnibox shows the words in the box where the phrase will land (`showLive`), puts
the text back as it was when the phrase's own words land, and steps aside when the owner types
(`typedOverLive`), as the keyboard does. A stream that fails sends the phrase whole, so the
words always come.

The composer takes a phrase the way the keyboard does (owner, 2026-12-31: dictation in the
omnibox "doesn't seem to handle things like question marks as well as my keyboard does").
`spoken.ts` ports the phone's `Spoken.kt` (said "comma", "question mark", "new line" become the
mark, without doubling the engine's own), and the two suites read one set of cases,
`android/app/src/test/resources/spoken_cases.tsv`. `placePhrase` spaces a phrase as
`JBrainVoice.place` does: a mark said on its own sits against the word before, and no space or
doubled full stop goes before a mark that follows. A backspace into live words keeps them as
typed, and the phrase's own words land without them (`afterKept`, the keyboard's `afterSent`), so
erased words don't come back. Not carried over: the keyboard lowercases a phrase's first word
mid-sentence only when its dictionary knows the word, and the composer has no dictionary.

Known gaps, for L2 on a real device:

- Leaving a field mid-phrase: the framework may commit the field's composing text on the way out
  before the keyboard's `hidden()` clears it, leaving the half-heard words behind.
- `/stt/live` has no authentication, like every `tts-stt` route; anything on `growbot_lane`
  could hold its six sessions and starve live words (dictation then falls back to TDT).

### L2: measured on the box ◻️

- After Ops → Update, `GET /tts/health` (debug console) shows `stt_live_available: true`.
- Pick Parakeet Unified under Models → Speech, dictate, and read the api's
  `dictate.live_behind` and `dictate.live_failed` lines. If phrases fall behind, swap to the
  1120 ms encoder graph (or more threads), and record the box's real-time factor here.
- The owner's verdict on live words and the live finals against Parakeet TDT.
- First use (2026-12-27): live words worked once the keyboard itself was on the new build, but
  some listenings showed none and gave each phrase whole. No fallback line was logged, so the box
  kept up. Two changes to find out why: each live phrase now logs `dictate.live_phrase` (live
  words made, how soon the first came, the slowest call, and `readers`, whether a phone was
  reading the stream), and the app's trail logs `keyboard.live` once a listening (`open_ms`,
  `box_live`, `shown`, the live words passed on to the keyboard). A miss with live words made and
  shown is the keyboard's; one with none made is the box's. The likely keyboard cause is fixed:
  a field telling late of an earlier, shorter set of live words read as the owner moving the
  cursor, which stopped live words for the rest of the phrase (`JBrainVoice.ownUpdate`).

### L3: after the owner's verdict ◻️

- If the finals read worse: redo each phrase on Parakeet TDT at the end.
- Live words on the phone's own model ✅ (the owner, 2026-12-27: "Are we getting the streaming
  parakeet on the local version of the keyboard, also?"). Measured in a 4-core dev container that
  decodes a 5 s phrase on the phone's TDT in 0.33 s (about the estimate for the owner's Pixel):
  Unified's 560 ms export took 20 s for 10 s of speech; its 1120 ms export kept up at 0.62x real
  time on 4 threads (0.83x on 2) with 2.5 cores busy throughout, and would add a second 650 MB
  download and a second model's memory. Hearing the phrase so far again each second on TDT cost
  5 s for a 12 s phrase, under half the 1120 ms export's, with its words so far close to its
  finals. The trail notes `keyboard.glimpsed` (live words shown) once a listening. Still to see
  on the owner's phone: heat and battery over a long dictation.
- Then this plan archives.
