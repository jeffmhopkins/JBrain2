# STRIX_HALO_SETUP — what changed when, up to 2026-12-23

> **Status:** Superseded by git history · 2026-12 — this was the running log in the header of
> `../../runbooks/STRIX_HALO_SETUP.md`, moved here whole and in its order (newest first). It records
> past edits: where the two disagree, that doc is right.

Models are downloaded and removed from Settings → LLM → **Models → Catalog**, and switched off on its *On the box* tab; the manual Stage and Load are gone

Prior: ComfyUI keeps one copy of its weights: `--gpu-only`, and no pinning to copy them ("Image generation").

Prior: Every image model can be removed from Settings, and Update remembers a removed recommended model instead of downloading it again ("Image generation").

Prior: Every memory figure counts page cache as used and the meter's segments add up to it ("Memory" fixes, 2026-08-19 bullet).

Prior: Gufo is the only on-box engine: the Standard and Pooled engines, their llama.cpp builds and the small Qwen3.5 models are retired, with no fallback ("Gufo — the box's only engine").

Prior: The NSFW LoRA pair is retired: the next update's image sync deletes its file, and the 9B stays ("Image generation").

Prior: ComfyUI runs with `--disable-pinned-memory`, after a GPU fault in pinned memory killed a music render ("Image generation").

Prior: The installer no longer asks for cloud keys, and offers on-box models by default.

Prior: A render that is short of room frees what ComfyUI and YuE2 hold before it is refused ("Memory").

Prior: Renders run beside Gufo full time on a kernel with the queue-eviction fixes, and pause again on an older one ("Image generation").

Prior: The box runs mainline 7.3.9 (the GPU queue-eviction fixes) with `ttm.pages_limit` at 105 GiB, and a watched render beside Gufo is opened from the debug API ("Image generation").

Prior: Gufo serves four models, each with its own pool, picked in the engine sheet ("Gufo").

Prior: The kernel, MES firmware and BIOS carve-out are checked on Ops, and `GET /api/debug/gpu` reads GPU queue evictions ("Image generation").

Prior: the ComfyUI image is built on the box from a digest-pinned base, its ROCm runtime patched like Gufo's ("Image generation").

Prior: An opt-in image model has its own Download and Remove in Settings → Image models.

Prior: Ops → Update's image-weight sync keeps installed opt-in models (YuE2) besides the recommended set, and re-fetches a pinned model when its revision changes.

Prior: every Update now applies self-recovery from a hard hang: reboot on a kernel panic or hard lockup, and the chipset's hardware watchdog ("Self-recovery from a hard hang").

Prior: Gufo, a third switchable engine for Qwen4, is installed and switched from the PWA (`docs/plans/GUFO_ENGINE_PLAN.md` G2).
