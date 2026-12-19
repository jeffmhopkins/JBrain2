# Watching YouTube channels into the video corpus

> **Status:** Living · **Last verified:** 2026-12-19 (A video whose captions fail (YouTube often answers the caption fetch 429) is transcribed on the box again: YouTube offers no combined audio+video format, so the resolve picks a video and an audio leg and the audio pass reads the audio one; before this every such video came back with no transcript. Prior: `check_channel` is now `external_video(action=channel)`, TOOL_CATALOG_PLAN.md T1; a saved Task that still says `check_channel` is told the new call and works, one round later, but rewording it saves that round. Prior: check_channel v4: format tags + `full_descriptions`; "no new videos" now names the channel's last-analyzed upload; the corpus reads are the `external_video(action=…)` umbrella since #1030)

How to set up automatic nightly ingestion of a YouTube channel's new videos into the
external-source corpus, using a recurring **Jerv Task** (the shipped Tasks feature) — no
backend change, no deploy. Background: `../plans/EXTERNAL_VIDEO_INGESTION_PLAN.md`.

## What the tools give you

Three jerv tools make the corpus self-maintaining once a Task drives them:

- **`external_video(action=channel)`** (was `check_channel`) — lists a channel's recent uploads (title · length · publish date · a
  one-line description teaser · format tags) and returns only the ones **not already in the
  corpus**. jerv reads that metadata and **decides which are worth analyzing** (e.g.
  news/update-style). Two tags flag the usual skips: **`was live`** (a finished-livestream
  re-upload, often multi-hour) and **`Short?`** (a vertical short-form clip — a hint from a
  vertical aspect ratio + short duration, since yt-dlp exposes no is-short flag). Optional
  narrowing: `title_include` (keep titles containing ANY of several phrases) and
  `published_within_days` (a recency window like the last 7 days); `full_descriptions: true`
  swaps the one-line teaser for each upload's complete blurb when the teaser isn't enough to
  judge. The metadata comes from a cheap per-video resolve on the new uploads only — no
  download, far cheaper than an analysis. When it finds **nothing new** (everything's already
  ingested, or the recent uploads fall outside `published_within_days`), the reply names the
  channel's **most recently analyzed** video and how long ago — so "no new videos" reads as
  *caught up*, not *discovery failed*, and you can tell a redundant re-analysis is unnecessary.
- **`analyze_stream`** (full mode) — analyses a video and, on completion, **writes it through**
  to the corpus (summary + timeline passages + embeddings). Reuses the analysis it produces,
  so there is no extra cost, and a repeat is a no-op (`ON CONFLICT`).
- **`external_video(action=search)`** — hybrid search over everything ingested, cited to the video +
  timestamp. The same umbrella tool also browses: `external_video(action=list)` enumerates the
  library (exact total, newest-analyzed first).

A Task is just a saved jerv prompt on a schedule; the agent loop does discovery → analysis.

> **Related — seeing a specific moment.** `analyze_stream` gives a text caption of a clip; to
> look at *one still* (e.g. "what module is on screen at 2:44?"), jerv uses **`grab_frame`** (a
> URL or attachment + a `seek`), which returns a reusable image it can then `analyze_image` or
> `compare_images` — the companion to the corpus tools (docs/plans/VIDEO_IMAGE_TOOLS_PLAN.md).
> A single-frame grab now honours `seek` (a fix for the `analyze_stream` single-mode bug that
> always sampled t=0 and returned a black intro frame).

## Create the Task

In the Tasks UI (or `POST /api/tasks`): persona **jerv**, a **repeat** schedule (e.g. daily at
02:00 in your timezone), and a prompt naming the channels + filters and a per-run cap. Example:

> For each of my watched channels below, call `external_video` with `action: channel` (pass `published_within_days: 7` so
> you only see the last week). It returns each new upload with its length, publish date, a
> description teaser, and format tags — use those to pick the ones that are clear **news or
> update-style** episodes and **skip** anything tagged `was live` (livestream re-uploads) or
> `Short?`, plus clips and off-topic uploads. For each you pick, call `analyze_stream` on the URL
> in **full** mode to add it to my library. Analyse at most **5** this run; the rest are caught
> next run. Don't re-analyse anything — the channel action already excludes what's in the library.
>
> Watched channels:
> - NASASpaceflight (`@NASASpaceflight`) — no title filter needed; judge from the metadata. (To
>   force a narrow instead, pass `title_include: ["Starship", "Starbase"]`.)
> - (add more as `channel-id-or-@handle`)

Notes:
- **Channel identifier:** a `UC…` channel id or an `@handle` (not a URL). The channel action
  validates this.
- **The cap N is the cost lever.** Each full analysis frame-captions the video (a serial run of
  vision calls); captions-first (#879) means no whisper pass for captioned videos, but frames
  still cost. Pick N so a run fits your nightly budget; the backlog drains over subsequent nights.
- **No transcript on a video that has speech**: the card's source is empty. Read the worker log for
  `captions.fetch_failed` (YouTube rate-limits the caption fetch with a 429) and then
  `stream.audio_failed`, whose `stderr` says why the on-box transcription had no audio to read.
- **Live streams**: a *currently-live* stream is skipped automatically (full mode refuses one). A
  *finished* livestream VOD would analyze, but the channel action tags it `was live` so the
  prompt can skip the multi-hour re-uploads.
- **Watchlist config lives in the Task prompt** — edit the prompt to add/remove channels. (A
  first-class watchlist table + UI is a named follow-on if prompt-editing gets unwieldy.)

## Verifying it works

- Ad hoc first: in chat, ask jerv to analyze one video (full mode), then `external_video(action=search)`
  for a phrase from it — it should come back cited to the timestamp.
- After a Task run: `external_video(action=search)` finds the newly-ingested videos; the Tasks/Runs view
  shows the run and surfaces any failed analysis.

## Cost & retention

- Frame captioning dominates per-video cost (see the plan §10). Lower the frame density or drop to
  captions-only if you want cheaper, text-only coverage.
- The corpus grows nightly (chunks + 384-dim vectors + frame thumbnails). An external-source blob
  reaper + optional frame-JPEG pruning are named follow-ons (plan §13) if growth becomes a concern.
