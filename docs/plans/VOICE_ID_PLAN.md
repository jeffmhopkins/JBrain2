# Voice ID: the GrowBot knows who is talking

> **Status:** In progress · **Last verified:** 2026-12-24 · **Waves:** V1✅ V2◻️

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
not been tried on a real child: that and a room mic at robot distance are V2's field checks.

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
   voice, one you know (told apart by its sound alone, so not certain)"* for one minute.
   Words with no voice clear it, so an old name never rides a new speaker.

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
- **V2 ◻️ — the Voices tab (mock A).** A fourth GrowBot tab beside Personas, Body and Phones:
  each person a row (samples, how well known, last heard), *Add a person* opens a sheet where
  they read three lines into the phone with a live meter, and a person's sheet records more,
  starts over, renames or deletes. The PWA encodes each line as 16 kHz WAV before upload. Then
  the field checks: a real child, and a person across the room from the robot.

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
