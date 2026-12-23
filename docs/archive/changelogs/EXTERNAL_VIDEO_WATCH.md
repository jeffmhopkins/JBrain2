# EXTERNAL_VIDEO_WATCH — what changed when, up to 2026-12-19

> **Status:** Superseded by git history · 2026-12 — this was the running log in the header of
> `../../runbooks/EXTERNAL_VIDEO_WATCH.md`, moved here whole and in its order (newest first). It records
> past edits: where the two disagree, that doc is right.

(A video whose captions fail (YouTube often answers the caption fetch 429) is transcribed on the box again: YouTube offers no combined audio+video format, so the resolve picks a video and an audio leg and the audio pass reads the audio one; before this every such video came back with no transcript.

Prior: `check_channel` is now `external_video(action=channel)`, TOOL_CATALOG_PLAN.md T1; a saved Task that still says `check_channel` is told the new call and works, one round later, but rewording it saves that round.

Prior: check_channel v4: format tags + `full_descriptions`; "no new videos" now names the channel's last-analyzed upload; the corpus reads are the `external_video(action=…)` umbrella since #1030)
