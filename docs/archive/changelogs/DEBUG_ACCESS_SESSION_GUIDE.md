# DEBUG_ACCESS_SESSION_GUIDE — what changed when, up to 2026-12-23

> **Status:** Superseded by git history · 2026-12 — this was the running log in the header of
> `../../runbooks/DEBUG_ACCESS_SESSION_GUIDE.md`, moved here whole and in its order (newest first). It records
> past edits: where the two disagree, that doc is right.

the PWA step names the page as it now reads (**Settings → Access**, **Mint**); earlier (2026-12-22): the `/disk` breakdown no longer lists the retired `whisper-models` (`../../plans/PARAKEET_STT_PLAN.md` R1); earlier: the `video --spec` example names a Gufo model (the llama.cpp `qwen3.8-flash-next` is retired).

Prior: `rpg-pack <dir>` added (loads a private RPG pack directory from its `pack.json`).

Prior: `whoami` reports the token's expiry, and every call warns on stderr once under 24 h remain.
