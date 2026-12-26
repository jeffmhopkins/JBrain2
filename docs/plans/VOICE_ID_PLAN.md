# Voice ID: the GrowBot knows who is talking

> **Status:** In progress · **Last verified:** 2026-12-24 · **Waves:** V1✅ V2✅ V2b✅ V3◻️

Jeff (2026-12-24): *"When Dave is getting audio to listen to from a person talking, we go
through parakeet for speech to text. Does parakeet have some kind of tagging system to identify
the speaker as male or female"*, then, offered voice ID or a gender guess: *"Yes, but it'll have
to be super fast and a very small model"*. He picked **voice ID plus a gender guess**, and for
teaching it, **mock A, read three lines into the phone** (`docs/mocks/voice-id/`).

## 1. What it is

Parakeet writes the words and tags nothing about the speaker. Two small models already on, or
added to, the speech service (`tts-stt`) answer who:

- **Voice ID, CAM++** (3D-Speaker's `iic/speech_campplus_sv_en_voxceleb_16k`, Apache-2.0, the
  ONNX export at `csukuangfj/speaker-embedding-models`, 29.6 MB). It turns a clip into a
  voiceprint, 512 numbers; two clips of one voice score close. `deploy/tts-stt/voiceprint.py`
  computes its Kaldi filterbank features in numpy (checked cell by cell against torchaudio's
  `kaldi.fbank`, the features it was trained on) and runs it on two CPU threads: about 25 ms for
  2 s of speech, 45 ms for 4 s, 78 ms for 8 s on a 2.1 GHz Xeon. `POST /voiceprint` answers it.
- **Gender guess, CED-tiny**, the sound tagger already on every clip. AudioSet's labels include
  *Male speech*, *Female speech* and *Child speech*; the likeliest of the three is the guess.

Measured on LibriSpeech dev-clean (26 adult readers, 8 clips each): taught from three 4 s
clips, CAM++ named the reader of 130 of 130 test clips, a reader's own clips scored 0.78 on
average and 99% of scores against someone else stayed under 0.43. On 1.5 s clips it still named
129 of 130, but 17% of a reader's clips fell under a 0.5 floor. CED-tiny's likelier of man and
woman was right on 167 of the 177 4 s clips where either scored (94%). Its *Child speech* has
not been tried on a real child: that and a room mic at robot distance are V3's field checks.

## 2. How a turn learns who spoke (V1)

1. The page sends its WAV to the sidecar's speech-to-text route as before. Beside Parakeet the
   sidecar (`growbot/server/serve.py` `stt`) tags the clip (it already did) and asks
   `tts-stt` for the clip's voiceprint, then `POST /internal/growbot/voices/match` for the
   family voice it is closest to. Both finish inside Parakeet's time; a voice still unknown
   half a second after the words are back rides the turn as the guess alone, so the turn never
   waits on it.
2. The api (`jbrain.growbot.voices`) matches by each voice's mean print: named when it scores
   0.45 or more and 0.05 clear of the runner-up, else nobody, and says whether any voice had
   prints to compare. The sidecar stamps a named voice last heard only when the clip held
   words. A short "hi" from a known voice can fall under the floor and read as a stranger,
   never as someone else, which is the cheaper mistake.
3. `serve.py` `voice_words` says it as one line, `gb_voice` on the transcript: *"Quorra's
   voice, one you know"*, *"a voice you don't know yet, maybe a woman's"*, or, when no
   voiceprint or match could be had, no voice taught yet, or under a second of voice, only the
   guess (*"maybe a man's voice"*). The call log
   keeps it as `detail.voice`.
4. The page (`patches/apply.py` `VOICE_ID_PATCHES`) keeps the newest one with its time, and
   the turn's sense lines read *"the voice in the last words you heard (3s ago): Quorra's
   voice, one you know (the box's match by sound: usually right when it names someone, sometimes
   wrong; a man, woman or child guess is only a hunch)"* for one minute.
   Words with no voice clear it, so an old name never rides a new speaker.
5. **Who the creature answers** (`WHO_TALKS_PATCHES`). Jeff's first session with the voice and
   face lines (2026-12-25) showed Dave answering a daughter's words as Jeff's and saying he got no
   tags for pictures: nothing told him what the lines were, the old hedge ("often wrong: a hunch,
   not a fact") talked him out of them, and every heard turn read "they just said to you". So the
   constitution's WHO IS HERE gains a WHO IS TALKING passage (the box's match, usually right when
   it names someone; talk to the person it names; believe people who say who they are), and a
   heard turn whose voice came back within 8 s ends its moment with *"by the box's voice match,
   Quorra's voice, one you know: that is who you are answering."* A typed turn never does.

No audio is kept, only prints, and a print cannot be played back. `growbot_voices` and
`growbot_voice_samples` (migration 0379) are owner-only under RLS like the creature's visual
memories; the sidecar's match runs as the system owner after its token is checked. Voices
belong to the household, so every persona shares them. A voice's name joins the names the brain log hides when the owner shares it with
GrowBot's developer, since the sense lines say it.

Routes: the owner's `GET/POST /api/growbot/voices`, `PATCH`/`DELETE /api/growbot/voices/{id}`,
`POST /api/growbot/voices/{id}/samples` (a WAV of one line read aloud; at least 1.5 s of voice)
and `DELETE /api/growbot/voices/{id}/samples` (start over). A voice keeps its newest 30
prints; the box keeps 20 voices. A debug token reads `GET /api/debug/growbot/voices` and
scores any WAV with `POST /api/debug/growbot/voices/identify`, so matching can be checked on
the box with no terminal.

## 3. Waves

- **V1 ✅ — hearing who spoke.** CAM++ baked and served (`/voiceprint`), the two tables, the
  match and owner routes, the sidecar's `gb_voice`, the page's sense line. With no voices taught
  yet, every turn carries the guess alone. Names are letters, digits, spaces and ' - . only,
  since they are read into the creature's prompt.
- **V2 ✅ — the Voices tab (mock A).** A fourth GrowBot tab beside Personas, Body and Phones
  (`frontend/src/components/GrowbotVoices.tsx`, its count on the tab): each person a row (five
  pips at two samples each, *knows well* from 10 samples, *getting there* below, and when last
  heard). *Add a person* opens the record sheet (`GrowbotVoiceRecord.tsx`): a name, then three
  lines read into the phone, each with a live meter, a tick once caught (3.2 s of speech, or
  whatever was heard by 15 s if at least 1.5 s), and *Again*; *Save voice* once all three are
  in. A person's sheet has *Record three more lines*, *Start over* (the old samples stay until
  Save), *Rename* and *Delete* (two taps). `frontend/src/voiceLine.ts` takes the mic down to
  16 kHz mono with dictation's `Downsampler`, counts speech with its `PhraseCutter`, and makes
  the 16-bit WAV with `wavFromPcm16`. The lines go up on Save, one sample each: a line the box
  refuses (422 too short, 503 no voiceprints) shows the box's words on that line to read it
  again, and the lines it took stay. The first line drops the mock's "Dave": every persona
  shares the voices, so the line names none. The mock's optional face link is left out; the
  backend has none.
  - *Test recognition* (Jeff, after trying the tab: *"a button that says test recognition …
    a running thing so I can have multiple [people] … go and talk and it should kind of live
    show who it is"*). A sheet that listens until stopped (or five minutes): `voiceLine.ts`'s
    `ClipCutter` sends the last 3 s of audio every 1.5 s of talk, and a short phrase once it
    ends, to `POST /api/growbot/voices/identify` (owner), one at a time with only the newest
    waiting. The route answers what the debug identify does (the name, every voice's score)
    plus `known` and the tagger's man / woman / child `guess`, run beside the print. Nothing is
    kept and no voice is stamped heard. The sheet shows the answer live, the scores against the
    0.45 floor, and the last five answers.
- **V2b ✅ — voices taking turns.** Jeff: *"A bigger thing for him to recognize is that they
  are different voices or male and female voices or children voices. And make sure if we have
  one long voice recording where there's multiple talking that it correctly tags when the
  voices change over so he knows"*. A clip of 4 s or more goes to the speech service's
  `POST /voiceturns` instead of `/voiceprint` (`voiceprint.turns`): CAM++ prints 1.5 s windows
  every 0.5 s, a change is where the window just before a moment and the one just after differ
  by 0.6 (cosine), at least 1 s apart, moved to the quietest tenth of a second within 0.75 s;
  each stretch between changes gets its own print, and stretches agreeing by 0.4 are one voice.
  More than four voices reads as one (the clip is noise to it). A clip over 30 s keeps the one
  print, as later words would otherwise be put in the wrong voice.
  Each voice comes back with its print and the tagger's man / woman / child guess from its own
  stretches, and the sidecar matches the prints at once, each like a short clip's; prints the
  api names as the same person are folded into one voice (a short turn can split off from its
  speaker). Parakeet's word times put
  each word in a voice, and `gb_voice` names who said what: *2 voices took turns: Quorra's
  voice, one you know: "hi Dave"; then voice A, one you don't know, maybe a child's: "can we
  play"* (six runs at most, 60 characters of each). Words that all fall in one voice say that
  voice alone, as before; a `/voiceturns` that is missing (an older speech service) or broke
  on the clip falls back to the one print (not a timeout, which it would only repeat).
  "Voice A" holds only within its clip. **Measured** (LibriSpeech dev-clean-2 adults and
  speechocean762 children under 13, mixed into clips, 25 of each, on the box's model):

  | Clips | Changes found | Found changes that were real | Speech in the right voice | Right count of voices |
  |---|---|---|---|---|
  | 2 people, 2-6 s turns | 91% | 77% | 90% | 64% |
  | 3 people | 89% | 79% | 90% | 76% |
  | Short turns, 1-2.5 s | 81% | 97% | 78% | 48% |
  | A third of turns overlapping | 87% | 76% | 85% | 64% |

  The tagger named a man 89% of the time, a woman 82% and a child 54% on single clips of about
  4 s (children are most often heard as women). A guess from CAM++'s own print was tried and not
  taken: 78% / 62% / 71%, no better overall. About 30 ms per second of audio on the box (0.6 s
  for 16 s); Parakeet takes longer, so the turn waits on nothing new.
- **V3 ◻️ — the field checks.** A real child's voice (does CED-tiny's *Child speech* win, and
  does a child taught from three lines get named), and a person across the room from the
  robot's mic, scored with *Test recognition* or the debug identify route; then tune the floor, the margin or the
  lines if they need it.

## 4. Decisions

- **Voice ID is never an authentication factor.** A recording played back names the person
  it records. The name only rides a sense line marked not certain; nothing may grant, unlock
  or approve on it.
- **On the box, not the cloud**, on the CPU, next to Parakeet (the iGPU belongs to the LLMs).
- **audeering's wav2vec2 age/gender model was not taken:** 90.8M parameters (about 360 MB),
  licensed non-commercial, and it never says *who*.
- **Teach by reading lines (mock A), not from what Dave overheard (mock B)** or a Dave-led
  session (mock C): B keeps unknown voices' words, children's included, for a week, and C needs
  new persona-side work.
