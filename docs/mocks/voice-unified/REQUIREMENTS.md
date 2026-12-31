# Voice: one screen, per-voice sound — requirements

A phone-first PWA screen (430px wide) for a personal assistant that reads things aloud. Dark
theme by default; light must also work. Use only the tokens in `tokens.css`.

## The owner's ask

- Every voice has its own sound settings: speed, pitch, effects (and anything else that shapes
  how it sounds). Today speed, pitch and effects are one global setting.
- Today there are two screens (a Voice page with voice cards and a separate "How it sounds"
  settings list). They become **one integrated screen**.
- It should feel like **one unified system**, not a page of cards plus a page of settings.

## What exists (the data, not the layout)

### Engines
- **Kokoro** — built-in box voices (e.g. Heart, Bella, Nicole, Lewis · British M, …), ~20–50 of them.
- **Qwen3** — higher-quality box voices (e.g. Ryan, Uncle Fu…), plus the owner's own voices.
  Qwen3 voices run on the GPU (the NPU and its "Runs on" choice were dropped, owner 2026-12-31).
  **Qwen3 ignores speed** (it speaks at its own pace); pitch and effects do apply.
- **Native** — the phone's own speech voice. No effects; speed and pitch map onto the phone voice.

### The owner's own voices ("Your voices")
- Made three ways: **Describe** (type what it should sound like, the box designs it),
  **Record** (record a clip of someone), **Upload** (an audio file).
- Each can be renamed, deleted, played.
- Example names: Sammy, Jeff, Jeff 2, Old Man.

### Per-voice sound (new: saved with each voice)
- **Speed**: 0.5×–2.0×, step 0.05, default 1.00×. Disabled/explained on Qwen3 voices.
- **Pitch**: −12 to +12 semitones, step 0.25, default 0.
- **Effects**: Chorus, Robot (on/off each; both can be on). Box voices only.
- Room for more effects later (e.g. echo, radio, whisper) — the design should not break at 5–6.
- A **Reset to default** for a voice's sound.
- A preview: play a sample sentence in that voice with its settings, live as they change.

### Who uses which voice (the "roles")
The same pool of voices is used by several parts of the app. A role picks a voice; the voice
brings its own sound. Roles:
- **Reading to you** (chat answers read aloud, and the wall display) — the main one.
- **Video narrator** — tells a video's story; default "Same as reading to you".
- **Puppets** — each puppet has its own voice (set on the puppet's own page; show count only).
- **Tabletop game** (RPG: the game master and characters) and **GrowBot personas** — these
  can also follow "Same as reading to you". Today the RPG keeps its own pitch per character.
- Worth showing: on a voice, which roles use it ("Reading to you · Narrator · 2 puppets").

### Global (not per voice)
- **How to say a word**: a pronunciation list (word → "say it like", e.g. GIF → jiff),
  each with a Test (play) button, add/edit/delete. Applies to every voice. ~4–30 entries.
- **Engine availability**: Qwen3 may be unavailable (box not ready); clones may be unavailable.

### States to handle
- Something playing (one at a time; play turns to stop).
- Box unreachable / a save failed (inline error line).
- A voice being made (Describe/Record takes a minute; it should show progress).

## Deliverable

Three distinct directions, each a self-contained HTML file plus a 2× PNG of the full scroll
height, and one extra PNG per direction showing a single voice's sound controls opened.
Plus a light-theme PNG of your favorite. Label each with a short name and a 2-line rationale
in a `README.md`.
