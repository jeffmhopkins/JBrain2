# Gufo engine: Qwen4-35B-A3B on a Strix Halo engine, with a patched shared pool and the Q8 engram

> **Status:** In progress · **Last verified:** 2027-01-01 (G9: Gufo moved to upstream's main at `69aac66a` after an on-box comparison, about 7% faster decode with the same answers, §G9; prior: G4: patch 0014's `cache_persist_prefix` puts only a chat persona's system turns and tools on the disk tier, §G4; prior: Qwen4 is the v3.5 build alone, §G7; prior: G8: Gufo moved to upstream's main at `c887aed9` after an on-box comparison with the build before it; prior: G7: a fifth choice, Unsloth's Dynamic v3.5 re-upload of the Qwen4 Q4, offered beside the qualified build for an on-box comparison, §G7; prior: Gufo is the only on-box engine, no fallback, `GUFO_ONLY_ENGINE_PLAN.md`; G3 started: a Gufo call reads its own prefill from its stream, §G3; G4 started: Qwen4's RAM cache, sized by the owner, holds checkpoints for the chats they replied in, the disk tier holds the keeper's primed prefixes only, patch 0010's `cache_sacrificial` lets automated sessions go before the owner's chats, and the pool offers 2.5M and 3M, §G4; one-off calls keep only their prefix in Gufo's cache, `cache_capture`, §4; patch 0009 streams a Qwen call's list or object argument as it is written, §6; patch 0008 gives Gufo a video part, built and unit-tested, its GPU path owed a box check, §6; patch 0007, the MTP gates as serve options, dropped, G5; renders run beside Gufo on a kernel with the GPU eviction fixes, §3; G7: Gufo offers four models, each with its own pool) · **Waves:** G0✅ G1🟡 G2✅ G3🟡 G4🟡 G5◻️ G6◻️ G7🟡 G8✅ G9✅

The owner asked on 2026-12-17, after a day of slow full-page rewrites and a 226k-token chat
that took minutes to re-read, whether Qwen4 should move to [Gufo](https://github.com/gufo-org/gufo).
The research reply recommended it as a switchable engine rather than a straight swap. The owner
then asked for this plan: "make a plan to build an engine around this", "I think I would want
to see if we could patch the 2M pool into it", and "I want to do the engrams the same way too":
keep serving the Q8_0 engram table beside the Q4 weights, as `qwen4-35b-a3b-q8e` does today.
The owner then asked whether the F16 K/V cost could be addressed, chose a q8_0 K/V cache (patch
P4), and asked for it from the first test: the target is Q4 weights, q8_0 K/V and the Q8_0
engram, and P4 lands in G1 with the other patches, so every wave from G2 tests on q8_0.
It is the evidence the Flash-Next plan's F5 ("custom engine track, evidence-gated",
`../archive/FLASH_NEXT_ENGINE_PLAN.md` §6) was waiting for, and it replaced F5 for Qwen4. Flash-Next
followed in G7. Since 2026-12-22 Gufo is the only on-box engine: the Standard and Pooled
engines were retired (`GUFO_ONLY_ENGINE_PLAN.md`), so where this plan calls them the fallback or
the engines beside Gufo, that describes the design as it was built, not the box today.

Figures are marked as Gufo's published numbers, our measurements, or *estimates*. "M" tokens
are binary (1M = 1,048,576, our pool's 2M = 2,097,152). Gufo source paths are relative to its
repository at commit `f3ed1488` (v0.43.0 plus a day), written as `gufo:path`. G0 replaces the
published numbers and the estimates with measurements from the box before the engine is built.

## 1. What Gufo is

An MIT-licensed C++/HIP inference server for one machine, Strix Halo (`gfx1151`, 128 GB), by
the author of the kyuz0 toolbox our flash-next image builds on (the repo moved from
`kyuz0/gufo` to `gufo-org/gufo`). It now ships tagged releases (v0.43.0 on 2026-12-17) under
semver before 1.0, so a minor release may break the command line. It serves Qwen4-35B-A3B from
the Unsloth GGUF release we pin (`unsloth/Qwen4-35B-A3B-GGUF` UD-Q4_K_XL at revision
`400b9113`, our `_QWEN4_HF_REVISION`; `gufo:src/models/qwen4_35b_a3b/models.lock.json` carries
the file hashes) and speaks the OpenAI API plus llama-server's `/slots`, `/metrics`, `/props`
and `/tokenize`. It runs behind llama-swap with `/ready` as the check.

### What it would buy (Gufo's published numbers against ours)

| | Ours, llama.cpp Vulkan, `qwen4-35b-a3b-q8e`, 2M x 14 (measured 2026-12-12) | Gufo Q4 (published, ROCm) |
|---|---|---|
| Prefill | 820-970 tok/s at 8k-32k | 3,300-3,640 tok/s at 0-32k |
| Decode, one user, no speculation | 53-63 tok/s | 57-60 tok/s |
| Decode, one user, speculation | MTP a loss (45-60, 48-52% acceptance) | MTP 125, DFlash2 135; 4.0-4.5 tokens per step |
| Decode, 8 users together | not measured | MTP 220, DFlash2 242 |

So prefill is about 3.5-4x ours, and speculative decode about 2x. Prefill is the 226k chat
(*estimate*, extrapolated from the 32k rates: about 4 minutes on ours, about 75 s on Gufo;
neither engine has been measured that deep). Speculative decode is the full-page rewrite. Gufo
checks greedy speculative output token for token against plain decoding, so the gain is not
paid for in output quality.

Sources: Gufo's Qwen4 model page and its internal Qwen4 benchmarks file, both in its
[docs tree at that commit](https://github.com/gufo-org/gufo/tree/f3ed1488037064e961a484f3bed72d3aa7d779d5)
(2026-12-07 and 2026-12-13 runs); ours, `../archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md` Q1b.

### How it differs from what we built around llama-server

| Our machinery (llama.cpp) | Gufo | Consequence |
|---|---|---|
| One `--kv-unified` 2M-cell pool shared by 14 slots | `--sessions N --context C`, one context for every session. A session's K/V lives in demand-mapped regions: a virtual range for the full context, backed by 2 MiB pages only as rows are written (Gufo's internal state-memory doc). When N sessions do not all fit at full context they **share** the K/V memory (`gufo:src/runtime/mem/account.cpp` `FitSessions`): admission reserves prompt + 8,192 output tokens, reclaim drops idle sessions' frontiers cheapest-first, then requests queue | The pool exists for K/V. Two things stop it being our 2M pool: its size comes from device memory free at load, and two kinds of per-session state are reserved for every session up front instead of shared (§3) |
| Role-pinned slots by `id_slot`, a router placer, a pool guard that erases slots | No slot pinning. Any session serves any request; the cache restores the longest exact prefix checkpoint into whichever session takes it | Our pinning, guard, keeper and prefix store are switched off on this engine, not ported |
| `KvPrefixStore`: a warm prefix per role, conversations saved to disk through slot save/restore and a carried patch | A RAM cache of prefix checkpoints (`--cache-ram-bytes`) and a disk tier (`--cache-disk`, `--cache-disk-bytes`, `--cache-disk-max-age`) that survives restarts | Same outcome, its own way; the owner's disk budget maps to `--cache-disk-bytes` |
| q8_0 K/V | F16 K/V only (`gufo:src/families/qwen/qwen4exp_engine/rocm/executor.cpp` `DeclareSessionState`) | 2M tokens of K/V cost about 44 GiB, against about 35 GB for our q8_0 pool (measured 1M→2M growth, `local_catalog._QWEN4_KV_GB_PER_128K`); P4 (G1) adds a q8_0 cache |
| `qwen4-35b-a3b-q8e`: Q4 GPU weights with the Q8_0 engram table through `--ple` | UD-Q4_K_XL with its IQ4_NL table, or UD-Q8_K_XL with its Q8_0 table, each read from its own model file. The table kernel and row decode already handle IQ4_NL, Q8_0 and BF16 (`gufo:src/families/qwen/qwen4exp_model/weights.cpp`, `ngram.cpp`), but there is no option to take the table from another file, and the reader opens every shard of a split set and fails if one is missing (`gufo:src/formats/gguf/cpp/gguf_reader.cpp`) | Patch P3 (§3) adds that option, so the Q8 engram carries over; shard 2 still has to be on disk |
| A 1M context, which our catalog treats as Qwen4's native one (`QWEN4_CTX_TRAIN`) | Gufo takes the native context from the GGUF key `qwen4exp.context_length` (`gufo:src/families/qwen/qwen4exp_engine/runner.cpp`). A `--context` above it is refused without `--enable-yarn`, and `--enable-yarn` is refused at or below it (`gufo:src/families/qwen/qwen4exp_model/rope_scaling.cpp`); with YaRN a session scales by whole-number factors as it grows and re-rotates its cached keys (`executor.cpp`). Gufo's Qwen4 docs never mention YaRN; its accuracy figures (factors 1.5625-3.875) are Flash-Next's | Gufo's own source calls 262,144 the shipped native context (`rope_scaling.cpp`) and its Qwen4 benchmarks run at 262,144, so the expected case is `--enable-yarn` at factor 4 for 1M, outside every factor Gufo has measured. G0 reads `qwen4exp.context_length` from shard 1 to confirm, and the 1M needle is a hard G0 gate |
| Vulkan, `/dev/dri` | ROCm 10.1/HIP: `/dev/kfd` and `/dev/dri`, video/render groups, unlimited memlock; `/dev/accel/accel0` only for `--npu`, which we do not use | ComfyUI already runs on ROCm beside it |
| Unknown request fields | Ignored silently. Rejected: settings that would change decoding in ways Gufo does not support (for example `logit_bias`, `samplers`, draft or speculative fields, turned-on `mirostat`/`xtc`/`dry`), `n` ≠ 1, `ignore_eos`, `audio`, non-text `modalities`, and an unserved model name (`gufo:src/serving/text/sampling_request.hpp`, `gufo:src/protocol/chat_request/src/chat.rs`) | `id_slot` is harmless; `reasoning_budget_message` is dropped without an error. Our checks test behavior, not just status codes |

## 2. Decisions

| Decision | Choice |
|---|---|
| Engine shape | A **third engine**, `gufo`, beside `standard` and `flash-next` (since 2026-12-22 the only one, `GUFO_ONLY_ENGINE_PLAN.md`): its own compose service and profile, its own image, its own llama-swap config, chosen in Ops → Engine. The switch (drain → stop → start → smoke → rollback, `engine_switch.py`) is reused, after its flash-next-only model pick is generalized to "an engine with a sole model" (§4). Never co-resident with either other engine. |
| Model and weights | A new catalog entry `qwen4-35b-a3b-q8e-gufo` with `engine="gufo"` and `weights_from="qwen4-35b-a3b-q8e"`. It serves the files the box already holds for q8e (Q4 shard 1 and the Q8_0 engram file). Its own folder adds shard 2 (11.5 GB, which Gufo's reader needs present though the table comes from the engram file), a **relative** symlink named exactly like shard 1 (`…-00001-of-00002.gguf`) pointing at q8e's copy, and the BF16 projector in an `mmproj/` subfolder (about 12.4 GB to download in all). The subfolder matters: with `--mmproj` empty Gufo looks for `mmproj-BF16.gguf` in the shard's folder and its parent and loads it whenever found (`gufo:src/families/qwen/vision/encoder.hip` `Encoder::Open`), and `--mmproj` has no off value, so a projector beside shard 1 could never be turned off. Images are off by leaving `--mmproj` out. Gufo is given the link's own path, never a resolved one, because its split reader looks for shard 2 beside the path it is given (`gufo:src/formats/gguf/cpp/gguf_reader.cpp`); both folders sit under the one `/models` mount, so the link resolves inside the container. The entry's size counts every file Gufo opens exactly once wherever it lives (shard 1 through the link, shard 2, the projector, and the Q8 engram in q8e's folder), and its resident weights subtract the file-backed shard 2 and engram from that same total, so they book about 23 GiB (with a test). Its download globs match shard 2 and the projector only, so `hf download` never replaces the link with a 24.7 GB copy, and `resolve_weight` / `unresolved_ids` count the link and shard 2 as the complete split set. Installing it installs q8e too, and pruning keeps q8e while it is installed. It is **not** built by `_qwen4`, which copies Flash-Next's llama.cpp-shaped fields (`dataclasses.replace`); it is its own `LocalModel` with every field set for Gufo: `engine`, `extra_server_args` (none of llama.cpp's), no `reasoning_format` (a llama-server flag), `image_min_tokens` dropped (Gufo has no such floor; image prompt estimates use Gufo's own image token counts, and G6's OCR check says whether fine print suffers), `gguf_include` matching shard 2 only, no `ple_include` (the engram comes through `weights_from`), `kv_restore_needs_patch` off, `mmproj_include` (BF16), no `mtp_graft_from` (the graft runs on q8e's shard 1, which this entry links to), restore flags off, `recurrent` kept true but irrelevant once `pins_slots` is false, no `checkpoint_gb` or `served_ctx_checkpoints`, per-token K/V figures for both types in place of llama.cpp's `kv_gb_per_128k`, priced by the K/V type setting (default q8_0), its own `runtime_overhead_gb`, `file_backed_gb` covering the Q8 engram and shard 2, and `supports_video=False`. A plain-Q4 sibling (`weights_from="qwen4-35b-a3b"`, its own IQ4_NL table) is a small addition if G6 wants it. For comparison only, and only if the owner still wants it after G6's Q4 results, G6 adds a Q8-weights sibling on Unsloth's UD-Q8_K_XL, which Gufo's own lock already pins: a standalone entry in its own folder (no `weights_from`, no P3; its 21.8 GB shard 2 is its own Q8_0 table, file-backed), a separate 62 GB download that duplicates the 21.8 GB engram already on disk. Gufo's benchmark on gfx1151 shows about 2,700 tok/s prefill and 34 tok/s plain decode at 32k against Q4's 3,300 and 58 (a later Gufo change lifted Q8 decode about 18%, to about 38), and Gufo's own experiment log found a Q8_0 file indistinguishable from UD-Q4_K_XL over 58,707 positions, so the sibling is unlikely to earn its 62 GB; and it holds about 15 GiB more resident, so the engine totals are about 104 / 93 / 82 GiB at F16 and 84 / 78 / 71 GiB after P4 (2M / 1.5M / 1M). G6 qualifies it at 1M. |
| Fallback | None since 2026-12-22. It was the llama.cpp pooled engine, kept with all its settings so the owner could switch back in Ops → Engine with no deploy; the owner retired it (`GUFO_ONLY_ENGINE_PLAN.md`). |
| Image | Gufo **built from source at a pinned commit with our patches**. Gufo's release build applies a patch to ROCm's own runtime (`gufo:.devops/nix/patches/rocr-fixed-cwsr-rocm10.patch`, keeping GPU queues resident under memory pressure, the ComfyUI case) through its Nix flake, so `deploy/Dockerfile.gufo` builds with that flake in a Nix builder stage. That stage trusts Gufo's binary cache (`gufo.cachix.org` and its key, from the flake's `nixConfig`, passed with `--accept-flake-config` or set in `nix.conf`), because ROCm 10.1 comes from Gufo's own nixpkgs fork and building it from source would take hours; G1 logs how many store paths were fetched against built. The patches are applied with `git apply --index` before `nix build`, because the flake builds only files git tracks, and the build fails if any file a patch adds is missing from the source it used. The flake has no option to limit extensions, so the stage overrides the package (`overrideAttrs`) to append `-DGUFO_EXTENSIONS=qwen4_35b_a3b` and to replace the install check (it greps for `Extension selection: discovery`, which an explicit list turns into `explicit`, and then expects another extension's license file, `gufo:.devops/nix/package.nix`) with a trimmed one, overriding the flake's `default` package (`release` sets the extension lock, which conflicts with an explicit list). It ships the production build; the tests run in a separate step, a HIP-free build (`-DBUILD_TESTING=ON -DENGINE_ENABLE_HIP=OFF`) of Gufo's `src/runtime/mem` and weight-binding tests plus ours, which must pass for the image to build. (`checked = true` would ship an assertion build and run no tests.) The runtime stage receives the whole Nix closure (`nix-store -qR`), because the patched ROCm runtime is reached through a store path; G1 checks at runtime that the patched library is the one loaded. llama-swap is added at the flash-next pin. G1 measures the build on the box; if a Nix build there proves impractical, the fallback is Gufo's runtime image pinned by digest with only the `gufo` binary rebuilt from our patched source against the same ROCm. Never `:latest`. |
| Pool | The owner's 2M, over 14 sessions at a 1M context with YaRN, once the patches land. As an owner setting the pool is 1M / 1.5M / 2M, because the pool is, with the weights, one of the two largest memory costs on the box (§3), and at the F16 fallback it is the largest. |
| Images | On, through the BF16 projector passed with `--mmproj`, which takes precedence over Gufo's own lookup (it searches the shard's folder and its parent for `mmproj-BF16.gguf`, `gufo:src/families/qwen/vision/encoder.hip`). BF16 because it is the file Gufo's lock pins; Gufo publishes no image quality figures for either file, so G6's photo caption and OCR checks are the only image qualification. |
| Speculation | MTP from the model's own head first (no extra file). DFlash2 (a 240 MB drafter from `gufo-org/Qwen4-35B-A3B-DFlash2-GGUF`) in G5, once a catalog entry can take a file from a second repository. |
| Upstream | The patches are written to land upstream (core memory and model-loading work, which Gufo's CONTRIBUTING.md welcomes). P1 and P2 touch code other models share (the qwen4exp engine Flash-Next links, the vision encoder Qwen3.8 27B and Flash-Next use), so P2's per-image reservation does nothing when no shared cap is set, G1 also builds every extension, and Flash-Next's greedy output matching unpatched Gufo is a precondition for the upstream PR, not for our image. Opening a PR on `gufo-org/gufo` is an outside post, so it waits for the owner's yes; until a release carries them, our image applies them from `deploy/patches/gufo/`. |
| Dev setup | No local toolchain is added: Gufo builds only inside the image on the box. CI gains one step that checks the carried patches apply to the pinned commit (`git apply --check`), which needs only git, so `scripts/dev-setup.sh` and `deploy/ensure-build-tools.sh` do not change. |

## 3. The pool and the engram

### What exists

For Qwen4 the runner (`gufo:src/families/qwen/qwen4exp_engine/runner.cpp` `ResourceClaim`)
reports a session's bytes, the demand-mapped part of them, and a **capacity**: device memory
free at load less deferred scratch. `FitSessions` returns early with no sharing when all N
sessions fit at full context. Otherwise it refuses the load if not even one session fits at full
context, if `N > capacity / fixed`, or if the fixed state of all N plus one full context's
demand-mapped state exceeds capacity; else it gives
the sessions a shared cap of `max(full_sessions x session_bytes - N x fixed, demand_bytes)`,
with `full_sessions = capacity / session_bytes`. Everything in a session's bytes that is not
demand-mapped counts as **fixed**, reserved for every session at creation.

### Why 14 x 1M does not load today (*estimates* from the source)

| Per session at a 1M context | Shared? | GiB |
|---|---|---|
| K/V: 10 attention layers x 2 heads x 256 x F16 x (K + V) = 20 KiB/token, + 2 KiB for the MTP layer when speculating | yes, demand-mapped | 22 |
| Vision rows: counted as context x (hidden 2048 x 4 B + 12 B) whenever the projector is loaded (`gufo:src/families/qwen/qwen4exp_engine/engine.cpp` `Model::SessionBytes`). The real storage is allocated per image, sized to that image (`gufo:src/families/qwen/vision/device_input.hip`), so this is a worst-case claim, not memory in use | claimed as fixed | 8.0 |
| Pooled indexer keys (`block_k`, backed whole at creation): (1M / 4) x 128 x F16 x 11 layers | no | 0.7 |
| Indexer ring, recurrent and convolution state, speculative rollback rows, the DFlash2 ring | no | ~0.2 |

Each session claims about **8.9 GiB fixed** at 1M with images on (about 0.9 GiB with images
off). Fourteen of them claim about 125 GiB before any K/V, and the load is refused.

### The patches (G1)

- **P1, fix the pool's size.** A server option, `--shared-state-tokens T`, so the shared cap is
  T tokens of demand-mapped state, computed from the runner's claim (`demand_bytes x T /
  context`, rounded up to pages) before any session exists. It applies even when all sessions
  would fit (today's early return), keeps the rule that one full context must fit (a cap below
  one context is refused), is refused if `N x fixed` plus the cap exceeds capacity, and also caps
  Qwen4's copy-verification width, which sizes itself against free memory in `FitCopyRows`,
  called both from the extension's `CreateRunner` and from `FinalizeRegistration`. Since the extension only sees
  `ext::TextRunnerOptions` (`gufo:src/ext/text.hpp`), the option is added there, with the
  extension-API change record Gufo's `tools/ci/check-extension-api.py` requires. Plumbing:
  the Rust CLI (`gufo:src/cli/dispatch`), `serve_request.cpp`, `text_serve_launch`, the backend
  load and the `TextRunnerPool` constructor. The existing `gufo_shared_state_charged_bytes` and
  `_reclaimable_bytes` gauges become visible once sharing is forced, so no new gauge is needed.
  The n-gram table placement, which copies the table into RAM only on slow storage, is left
  alone: on the SSD it stays read from the file.
- **P2, stop reserving what a session may never use.**
  - *Vision rows:* take the worst-case vision term out of the per-session claim, and reserve against
    the shared cap at both raw allocation sites, the per-image embeddings
    (`gufo:src/families/qwen/vision/encoder.hip`), the encoder's per-image scratch (pixels,
    hidden, work, attention buffers in the same file, sized by patch count and often larger than
    the embedding), and the rope-position buffer sized to the prompt prefix at 12 B a token
    (`device_input.hip`), so an image-heavy prompt waits for room
    instead of running out of memory. Accounting work, not new regions.
  - *Pooled indexer keys:* change `block_k` from a whole region to a demand-mapped one
    (`kContext`, `tokens_per_row = compress_ratio`), including `EnsureKv`, which today backs
    pooled keys whole after a restore, and `MapKvAhead`, which maps ahead only the K/V regions and
    must also map pooled keys to `end / compress_ratio` (`executor.cpp`). The restore path already shares pooled
    pages (`gufo:src/families/qwen/qwen4exp_engine/continuation_adapter.cpp`).
  - Fixed state falls to about 0.2 GiB a session. Gufo's Qwen4 greedy output checks must stay
    identical.
- **P3, the Q8 engram table.** A Qwen4 extension option, `--ngram-table PATH`, declared in the
  extension's own `extension.json` options (extensions already take path options through
  `provider_options`, so no extension-API change record is needed). `GgufWeightSource` opens a
  second reader on that file and binds `ple_table` (`per_layer_token_embd.weight`) from it, with
  today's checks (row count covers every head; IQ4_NL, Q8_0 or BF16). The table is only ever read
  as a file descriptor plus offset by `Ngram()` (`weight_source.cpp`), never uploaded; `Ngram()`
  takes that descriptor from the engram reader's regions instead of the trunk's. The option is
  wired for `serve`, and for the bench and prompt loads (`qwen4exp_engine/drivers.cpp`) so G0-style benches
  can use it. The model identity (`GgufIdentityHex` of the trunk, `runner.cpp`) folds in
  the table file's identity, so disk-cache entries made with the IQ4_NL and the Q8_0 table never
  collide. Shard 2 stays on disk, because the split set is opened whole in three places; teaching
  the reader to accept a missing shard is not worth 11.5 GB. G0 first confirms Unsloth's
  `engram/…-Q8_0.gguf_file` is a GGUF that holds that tensor (llama.cpp's `--ple` reads it as one).

- **P4, a q8_0 K/V cache (G1).** Gufo's Qwen4 path stores K and V only as F16 (`__half`
  throughout `gufo:src/families/qwen/qwen4exp_engine/rocm/kernels_attention.hip.cpp`, and
  `kv_row * sizeof(__half)` in `executor.cpp` and `executor_passes.cpp`). P4 adds
  `--kv-type f16|q8_0` (F16 stays the default, so upstream behavior is unchanged): llama.cpp's
  Q8_0 block (32 values, one F16 scale, 34 bytes) for the main and MTP draft caches. It touches
  the store kernels (`StoreKvKernel`, the fused store in `PrepareAttentionKernel`, and the fused
  QKV GEMM epilogue `AttentionF16Gemm` in `kernels_gemm.hip.cpp`, which writes the cache directly
  on wide prefills), every reader
  (`AttentionKernel` for decode and the WMMA prefill kernel, which dequantize a tile into LDS
  and keep their F16 math), `RerotateKeysKernel` (a YaRN factor change dequantizes, rotates and
  requantizes keys), the session-state declarations and `SessionBytes`, snapshot save and
  restore of the trunk and MTP K/V (`executor_passes.cpp`), the cache export and import paths that
  convert keys to native rotation (`continuation_adapter.cpp` `CopyNativeKeys`, `CopyRowsIn`;
  `executor.cpp` `CopyNativeKeys`), which with YaRN on make every save, restore and factor step
  another dequantize-rotate-requantize round, and the continuation layout, whose identity folds in the K/V
  type so a cache entry saved at one type never restores into the other; the session snapshot header
  (`SameGeometry` compares `kv_row` in elements) gains the type for the same reason. Pooled indexer keys
  stay F16 (and the raw indexer ring F32); pooling reads that ring, not K, so it needs no change. It is the largest patch, mostly HIP that the HIP-free tests cannot reach, so its
  checks are on-box (G1's exit), and it is the least likely of the four to land upstream, so we may
  carry it a long time.

*Estimate* of size: P1 and P3 a few hundred lines each with tests, P2 larger, P4 larger still. The accounting
lives in `gufo:src/runtime/mem`, which is HIP-free, so those unit tests run in the image build.
P4's size arithmetic (`SessionBytes`, layout) is HIP-free too; its kernels are not.

### What it costs after G1 (*estimates*)

The default is q8_0 K/V (P4); its figures follow the F16 table below, which is the fallback if
P4 fails G1's checks and the base the q8_0 figures are derived from.

At F16, with P2, a token in the pool costs about 22 KiB (K/V) + 0.7 KiB (pooled keys), **22.7 KiB, so
2M is about 45 GiB**. Images take memory only for images actually in a prompt, from the same cap.

The RAM cache matters more than its size suggests. Gufo lends idle cache pages to sessions, and
lets a checkpoint share a live session's pages instead of copying them, only when the GPU heap
covers host memory less a floor of MemTotal/16 clamped to 4-8 GiB, about 7.8 GiB here
(`HeapCoversHost`, `gufo:src/runtime/mem/ledger.cpp`), and the pages can be exported
(`gufo:src/runtime/hip/state_page_pool.cpp`). This box's GTT is
MemTotal less 16 GiB (`docs/runbooks/STRIX_HALO_SETUP.md`), so checkpoints are copies: a cold
1M checkpoint is about 23 GiB, and the cache is booked at its full size.

| Gufo at F16 K/V (fallback), Q4 + Q8 engram, images on, 14 sessions, GiB | 2M | 1.5M | 1M |
|---|---|---|---|
| Resident weights (shard 1 with the MTP head; the ~20 GiB Q8 table is read from the SSD) | 23.0 | 23.0 | 23.0 |
| Projector | 0.9 | 0.9 | 0.9 |
| Shared pool | 45 | 34 | 23 |
| Fixed state (14 x ~0.2), deferred scratch | ~4 | ~4 | ~4 |
| RAM prefix cache (owner-set; copies, see above) | 16 | 16 | 16 |
| **Total** | **~89** | **~78** | **~67** |

Today's baseline is not settled: `qwen4-35b-a3b-q8e` at 2M x 14 measured 87 GB of GTT (about
81 GiB) on 2026-12-07, likely with MTP on, which was worth 18.7 GB and was switched off on
2026-12-12, so today's engine is probably nearer 62-68 GB. G0 measures it. Against that, at F16 a Gufo
engine at a 2M pool costs about 8 GiB more than the 81 GiB reading, or about 26-31 GiB more than the
likelier 58-63 GiB, the RAM cache and F16 K/V being most of the difference. The GPU can map about 108 GiB (MemTotal less the 16 GiB reserve). A render needs its co-load
above a 6 GiB free floor (`MIN_FREE_GTT_GB`), read from host free memory with the page cache
counted as used (`host_metrics.py`), and the engram rows Gufo touches sit in that page cache. So at F16
**klein (25 GiB co-load) does not fit beside the 2M pool**; beside 1.5M it needs the RAM cache at
8 GiB or less (108 - 70 - 6 = 32 GiB, less the engram's page cache); beside 1M it fits with room
(35 GiB), and klein and music together want the 1M pool with a small cache. A smaller cache moves each line
by its size. The pool picker shows what each size leaves for ComfyUI, and the owner chooses. The
DFlash2 drafter adds about 0.3 GiB from G5.

**With P4, the default from G2**, K/V and the MTP cache cost about 11.7 KiB a token instead of 22, so a token costs
about 12.4 KiB: **2M is about 25 GiB, 1.5M about 19, 1M about 12** (derived: §1's row shows our measured llama.cpp
q8_0 pool running well above its derived size, so G1 measures it), and the totals above fall to
**about 69 / 63 / 56 GiB**. Klein then fits beside the 2M pool with the 16 GiB cache
(108 - 69 - 6 = 33 GiB, less the engram's page cache), and a cold 1M checkpoint is about 12 GiB. Against today's baseline the q8_0 engine at 2M is
about 12 GiB below the 81 GiB reading, or about 6-11 GiB above the likelier 58-63 GiB.

### ComfyUI beside a demand-mapped pool

Pages the pool has promised but not yet backed look free to the kernel, and ComfyUI's admission
(`image_gen/render.py` `_admit`) measures free memory. If a render takes them, Gufo does not stop
running requests for it, but a request that then cannot get its next page fails with "state
memory exhausted" (`gufo:src/runtime/hip/state_region.cpp`), and with lending off nothing can be
borrowed to cover it. New requests are refused with 503 `insufficient_memory` only once
MemAvailable falls more than 2 GiB below Gufo's host reserve. So on this engine, render admission
takes the smaller of measured free memory and what the residency ledger leaves, where Gufo is
booked at its full footprint including the whole cap. Model loads already work this way
(`llm/admission.py` `_available_gb`); renders gain it on this engine.

Built ahead of G3 (2026-12-18), after the first render beside Gufo hung the box hard enough to
need a power cycle: `image_gen/render.py` `gufo_ledger_room` (the ledger term, read only while
Gufo is the engine, through `admission.ledger_room_gb`) and `gufo_render_pause`. By the
figures above klein fit beside the 1M q8_0 pool that was loaded, so memory alone may not
explain the hang. What was new is two ROCm processes on the GPU at once (the other engines run
on Vulkan), and Gufo's own ROCm carries a patch because host compaction migrating a movable
queue save area (CWSR) or runtime arena evicts all of that process's GPU queues; ComfyUI's ROCm
did not. ComfyUI's image now carries the same patch (`deploy/Dockerfile.comfyui` rebuilds its
`libhsa-runtime64` from the base's own rocm-systems commit with Gufo's patch). That narrows the
exposure, but the kernel's KFD eviction races are fixed only in 6.18.68 / 7.3.8 and later, and the
box was last recorded on 6.18.35. Ops' host settings now flag a kernel without those fixes, and `GET /api/debug/gpu` reads each GPU process's queue-eviction time, so the test render that lifts the pause can be watched. So until the box's logs
say why, every render on this engine is refused unless the owner lends the model away for it
(`image_gen/llm_lend.py`): the lend's hold keeps Gufo from loading back mid-render, and the
ledger must show no Gufo row, which a reservation leaves only once the process is reaped. The
box moved to kernel 7.3.9 (2026-12-18), where watched renders beside a loaded Gufo ran clean with
Gufo never evicted, and the owner turned them on full time (2026-12-19): on a kernel with the fixes
nothing is paused, and booting an older one brings the pause back.

## 4. Seams in this repo

Paths are under `backend/src/jbrain` unless shown otherwise; `app.py`, `gateway.py` and
`coder_host.py` are under `supervisor/src/supervisor/`.

| Seam | Today | On the gufo engine |
|---|---|---|
| Engine identity | `llm/engine.py` `Engine`, `SERVICE`, `CONFIG_FILE`, `LABEL`; `supervisor/.../gateway.py` `ENGINE_SERVICES`; `app.py` one-engine guard; `coder_host.py` `SMOKE_TARGET_SERVICES`; `cli.py` engine `choices` (used by `local-engine.sh` `set-local-engine-effective`); `frontend/src/api/client.ts` `EngineId`; `frontend/src/screens/OpsScreen.tsx` service list and labels | `gufo` added to each; the guard covers three |
| Two-engine assumptions | `llm/residency.py` (`next(e for e in ENGINES if e != own)`), `api/llm_settings.py` `_remap_note`, `llm/smoketest.py` branching on `FLASH_NEXT` | Rewritten for three engines |
| Sole model and switch | `local_catalog.flash_models`, `served_flash_model` (also used by `llama_swap_config.py`), `sole_model`, `remap_for_engine`, `load_blocked_reason` assume every non-standard engine is flash-next; `engine_switch.py` branches on `FLASH_NEXT` for the model pick, the installed check and `llm_local_flash_model`; `engine_effort.levels_for`; `api/engine.py` snapshot fields `flash_model`/`flash_models` and `_served_id`, which `FlashModelSheet` reads | Generalized to "engines with a sole model", each with its own selected-model setting; the switch picks, checks and remaps per engine |
| Per-engine effort | Migration `0220_llm_engine_effort` constrains `engine IN ('flash-next')` | A migration widening the check to `gufo` (its downgrade deletes gufo rows before narrowing it), and a gufo row in the existing `backend/tests/integration/test_llm_engine_effort_rls.py` |
| Compose and image | `deploy/docker-compose.yml` `flash-next` service; `deploy/Dockerfile.flash-next` | A `gufo` service and profile: `/dev/kfd` + `/dev/dri`, video/render groups, `memlock: -1`, `restart: unless-stopped` like every service (Gufo exits 75 on a GPU reset, and it must come back after a reboot), the network alias `local-llm` that `JBRAIN_LOCAL_LLM_URL` points at, `gufo` added to the service-name deny lists in `deploy/egress/squid.conf` and `deploy/coder-egress/squid.conf` (`test_browser_compose.py` checks them), weights read-only, and `XDG_CACHE_HOME` on a persistent volume (the weight-digest cache; G4 adds the disk prompt cache there) owned by the container's user with no group or other permissions (Gufo silently ignores a digest cache that is not owner-only), because Gufo hashes every weight file in full at start unless a saved digest exists (`gufo:src/formats/gguf/cpp/gguf_identity.cpp`) — though only when the disk prompt cache is on (or on a TP pair: `gufo:src/families/qwen/qwen4exp_engine/runner.cpp` takes the fingerprint only then), so until G4 turns that cache on no start hashes — and llama-swap's `healthCheckTimeout` sized for that first hash of about 58 GB, with the API's own load-probe timeout (`local_gateway.py`, today `max(timeout, 120 s)` on `/upstream/{model}/health`) raised to match on gufo, with a test, or the switch's smoke load gives up and rolls back on a cold first start. `deploy/Dockerfile.gufo` (§2) |
| Selecting, building, stopping | `deploy/local-engine.sh`; `update-inner.sh` (including its hardcoded `rm -sf local-llm flash-next`); `local-models-sync.sh` (`for svc in local-llm flash-next`, `--engine`); `rebuild-inner.sh` and `refresh-inner.sh` (`local-llm\|flash-next)` cases) | Each learns the third engine, so a gufo rebuild never starts beside a live engine. Ops → Update builds the image when a gufo entry is installed or queued |
| Launch line | `llm/llama_swap_config.py` `render()`, plus `launch_line`, `served_shape_from_config` and `served_pool_cells_from_config` (read by `cli.py`), all llama-server flags | A `gufo` branch: `gufo serve --host 127.0.0.1 --port ${PORT} llm --model <shard 1> --ngram-table <Q8_0 engram> --served-model-name … --sessions 14 --context 1048576 [--enable-yarn] --shared-state-tokens … --mmproj <BF16> --speculative mtp --cache-ram-bytes …` (the disk tier, `--cache-disk … --cache-disk-bytes …`, comes back in G4), `--enable-yarn` only when the GGUF's native context is below 1M, `checkEndpoint: /ready`, a long `healthCheckTimeout`; the readers parse it; a golden file pins it |
| Operator flags | `llm/launch_flags.py` `EXTRA_ARG_FLAGS` (llama-server only) | A separate gufo allowlist with bounds: `--speculative`, `--reasoning-budget`, `--max-pending`, `--stall-timeout-ms`, the cache flags; the K/V type (G2) is a costed setting, not an extra arg |
| Flags read off the entry | `local_catalog` `is_speculative` / `is_mtp_speculative` test `--spec-type` (driving `MTP_OVERHEAD_GB`, `effective_slots`, `kv_prefix._eligible`, `launch_flags`, the speculation display); `cpu_mapped_tensor_patterns` reads `-ot …=CPU`, and `local_weights.drop_weights_page_cache_except_mapped` (called from the load sweep in `local_gateway.py`) drops the entry's whole folder from the page cache otherwise | Both made engine-aware: speculation read from the gufo `--speculative` value; one helper resolves "the folders an entry serves from" (its own and its `weights_from` base), and every page-cache drop site uses it: the load sweep, `_relieve_before_admission`, the drop beside the load, `drop_page_cache` behind `POST /llm/drop-page-cache` (which builds its keep set from served ids), and `_drop_mapped_residue` on unload (which today drops only the unloading model's own folder). While a gufo entry serves, its base folder counts as resident and mapped, so the Q8 engram that Gufo reads from the SSD on every token is never dropped, and on unload it is; a test covers each site |
| Catalog and memory | `llm/local_catalog.py` `_qwen4`, `footprint_gb`, `load_footprint_gb`, `declared_gb`; `llm/residency.py` | `qwen4-35b-a3b-q8e-gufo` with footprint terms from §3 (weights, pool, fixed per session, cache RAM, projector); no checkpoint or `-cram` terms; the pool term follows the K/V type setting |
| Weights | `download-local-weights.sh` writes each entry id to its own folder from one `hf_repo`; `resolve_weight`, `unresolved_ids`; `local_weights.weights_size_gb`; `prune-local-weights.sh` keeps installed ids | `weights_from` honored by the sync (install the base, add only the entry's own files), the resolver, the size, the prune keep-set, and the install's disk check (`_refuse_short_disk`) and progress bar, the layout (the shard-1 link inside `UD-Q4_K_XL/` beside shard 2, and the projector fetched by its own `hf download --include <mmproj glob> --local-dir /models/<id>/mmproj` call, never moved afterwards, since the entry's main download would leave `mmproj-BF16.gguf` in the shard folder's parent, where Gufo finds it on its own, and would fetch it back on every sync once moved; tests check neither the shard folder nor its parent holds one and that a second sync downloads nothing), which count only what this install downloads (the entry's own files, plus the base's if it is not installed), not the entry's full size; G5 adds a second source for the drafter |
| Pool shape | `local_catalog.pool_of`/`effective_pool` give a `KvPool`; an unsaved pool is resized from the entry's context window (`effective_pool`, `residency.py`, `smoketest.py`), which is why `QWEN4_POOL_CELLS` offers only 2M (`slot_roles.py`: a 1M choice would price an unsaved pool at the 1M window) | The gufo entry gets its **own** `KvPool`, with Qwen4's roles and caps, cell choices 1M / 1.5M / 2M and 2M as the default (1M if the engine ships on F16, G1). Its per-request context (1M) is kept apart from the pool size: with no saved size, every reader prices the pool at `kv_pool.n_ctx`, never the context window, with a test that an unsaved gufo pool is booked at 2M |
| Slot pinning (gated on a new catalog flag, `pins_slots=False`, not on `pool_of`) | `openai_compat._apply_slot`; `local_gateway.slot_for`; router `_place`; `openai_slot_fit.pinned_request` (used by `api/external_llm.py`, `api/jcode_llm.py`, `api/growbot_llm.py`, `growbot/prefix.py`); `coder/llm_route.py`, which refuses a model without a pool, raises Busy without a pinned jcode slot and sets `id_slot` itself; `llm/slot_broker.py` `_take` and `api/llm_internal.py` `/slots/place` | Each sends the request unpinned when `pins_slots` is false; jcode's route accepts an unpinned model instead of refusing or waiting for a slot; a test asserts no request to a gufo entry carries `id_slot` |
| Slot work | `llm/kv_prefix.py` `_eligible` (gates on catalog restore flags); `warm_keeper.py` (gates on `pool_of`, then a slot-pinned prime and `restore_if_lost`); the F4 conversation save; `kv_pool_guard.py` and its erase; `slot_probe.py`; `growbot/prefix.py` `pooled()` | All gated on `pins_slots`, so nothing calls slot save, restore or erase on Gufo; the keeper keeps the sole model loaded and keeps priming jerv's prefix without `id_slot` (which seeds Gufo's own prefix cache), and drops the slot-pinned prime, `restore_if_lost`, and per-slot role tending. Since Gufo's cache drops jerv's prefix as other chats fill it, a settled tick resends that prime every ten minutes while `/slots` is idle (`warm_keeper.SELF_CACHED_REPRIME_S`, 2026-12-20). Gufo has no pin or priority, so a one-off (the small role: titles, triage, one-shot image reads) is sent with `cache_capture: false` and leaves nothing behind in the pool or the RAM cache once it ends (it still takes a session while it runs), except the first call of each prefix every ten minutes, which captures so the prefix stays cached (`llm/cache_capture.py`, owner 2026-12-20). A test asserts no `/slots/{id}?action=` request reaches a gufo entry |
| Role caps | `slot_roles.admit` under a pool | Unchanged, and the gateway also refuses a prompt above `/props` `max_prompt_tokens` before sending it |
| Request fields | Effort via `chat_template_kwargs` (`apply_local_reasoning`, with `QWEN4_EFFORT_LEVELS`), `preserve_thinking`, `reasoning_budget_tokens`, `response_format` json_schema strict; samplers `top_k`, `min_p`, `presence_penalty`, `frequency_penalty`, `repeat_penalty` (`openai_compat.py`) | Gufo reads the reasoning fields (`gufo:src/protocol/chat_request/src/reasoning.rs`); its levels are low / high / xhigh and off, which `QWEN4_EFFORT_LEVELS` already sends, and it refuses a request whose top-level `reasoning_effort` and template-kwargs effort disagree, so only one is ever sent (a test). It documents these samplers; `reasoning_budget_message` is ignored, so it is not sent. G0 and the G3 probe send each sampler to confirm none is refused |
| Relayed client payloads | `external_llm`, `jcode_llm`, `growbot_llm` pass client fields through; `openai_slot_fit.strip_client_overrides` removes only `id_slot`, `slot_id`, `n_predict`, `n`, `n_cmpl` | On gufo the relays also strip the fields Gufo rejects (§1), so a client's `logit_bias` is dropped rather than failing the call; the G3 probe covers a relayed request. G2 strips the per-request speculation fields and a top-level effort beside the template's; the rest of the list lands in G3, best as an allowlist, and G3 also confirms Gufo takes no field that names a session or cache entry |
| Errors | `llm/retry.py` retries 429 and every status ≥ 500 | On gufo: retry 429 and 503 `memory_pressure` / `insufficient_memory` / loading with backoff; never retry 507 `insufficient_memory_permanent` or 413; treat 503 `device_lost` as the engine down, retried only once llama-swap has restarted it. Gufo sends `memory_pressure` and `insufficient_memory` as an SSE `error` frame on a 200, not as a status: `openai_compat._engine_parts` reads the frame (`LlmEngineBusyError`), waits 2s then 5s, then sends the request once more with the tools' pictures left out (never the owner's), and a chat turn that still cannot fit ends on `kv_pool_busy`, which the turn itself names (a jerv canvas turn died to four asks in 300ms read as a cut stream, 2026-12-23) |
| Load readiness | `local_gateway` treats a model as loaded once `GET /upstream/{model}/health` answers | Gufo's `/health` only says the process is alive; on gufo the probe reads `/ready` |
| `/slots` and template readers | The switch's drain (`engine_switch.py` reads `is_processing`), `prefill_meter.py` (`id_task`), router `_prompt_reader` (by `id_slot`), `slot_map` busy reads, `agent/context_view.py` slot fill, `api/ops.py` warmup, `api/llm_settings.py` speculation flag; jcode's `coder/llm_route.py` sizes every prompt with `/apply-template` first | G0 checks Gufo's `/slots` returns each field these read (the drain is the switch's safety check) and that Gufo's `POST /apply-template` answers as llama-server's does |
| Vitals and meters | `llm/prefill.py` and the router's prompt reader find a call's slot by `id_slot`, else the first busy slot; `parse_spec_counters` reads `llamacpp:*` including `n_decode_total`; `api/engine.py` reads `llamacpp:predicted_tokens_seconds` | An unpinned call cannot know its session, so on gufo a streamed call asks for its own prefill progress (`return_progress: true`, new to our code: nothing parses `prompt_progress` today, and G0 confirms Gufo emits it), a non-streamed call shows no per-call progress, and the box-level meters read `/slots` as a whole, never "first busy" for one call; tokens per step from Gufo's speculative counters (it exports no `n_decode_total`); the `gufo_slot_*` per-session rates and `gufo_shared_state_*` gauges on the vitals and the pool sheet |
| Model-id lists | `agent/readtools.py` `CANVAS_MODELS` and `agent/grounding.py` (allowlists); `growbot/server/serve.py` at the repo root (a stdlib-only preference order of box models) | The allowlists derived from the catalog's Qwen4 family; GrowBot's preference order gains the gufo id by hand |
| Debug routes | `api/debug.py` engine, load, extra-args, context-window (`PUT /llm/local-models/{id}/context-window`, which sets a pooled model's pool size), slot-probe, kv-prefix, perplexity | The G0 one-shot route; an owner-token fault injection on the switch (`fail_smoke`) so rollback can be proven from the console; a count of outgoing gufo requests that carried `id_slot` or hit `/slots/{id}?action=` (expected zero); the G3 request probe; from G2, `PUT /llm/local-models/{id}/kv-type` (beside context-window) and the matching control on the PWA's model sheet. Perplexity stays on the llama.cpp image as the quality reference |
| PWA | `LocalEngineCard`, `FlashModelSheet`, `KvPoolSheet`, `EngineBanner`; the Engine page has no switch since the owner settled on Pooled (`docs/reference/DESIGN.md`, "Ops Engine page") | A three-engine selector, mocked first per `docs/reference/DESIGN.md`: the owner picked C, one Engine row and a Sheet (`docs/mocks/engine-three/c-engine-sheet.html`), on 2026-12-18; the pool size picker showing what each size leaves for ComfyUI; the cache budgets |
| Docs | `docs/runbooks/DEBUG_ACCESS.md`, `docs/runbooks/STRIX_HALO_SETUP.md`, `docs/reference/SERVICES.md`, `docs/reference/PROMPT_CACHE.md` | The new owner-token routes in the first, in the wave that adds each; the gufo engine and its ROCm needs in the second; a gufo service row in the third; in the fourth, that the slot and keeper cache layers do not apply on gufo and Gufo's own cache does that job |

## 5. Waves

### G0 — Measure on the box ✅

Built: the one-shot (`POST /api/debug/llm/gufo-probe`), its pinned image and client.

First run (2026-12-17, 17 minutes, ComfyUI up): every hash matches Gufo's lock; the q8e shard's
native context is 1,048,576, so no YaRN. `gufo bench`: prefill 3,607 / 3,265 / 3,140 tok/s and
decode 61 / 59 / 59 tok/s at depth 0 / 8k / 32k (3.2-3.8x ours on prefill). At 1M, 14 and 8
sessions are refused (31.0 GiB claimed per session, against §3's 30.9) and 4 load in 9 s, 2 of
them at full context, sharing 26.1 GiB; GTT reads 41.7 GiB loaded. MTP on short code: 143 tok/s
greedy at 4.2 tokens per step, and 117 tok/s with our sampling and thinking on at 3.2 (about 2x
ours). Every sampler field we send is accepted, and a stream carries `prompt_progress`, usage
and timings. 325,821 tokens prefilled at 2,597 tok/s (126 s) and the needle was found. The first run missed three readings to probe bugs, all fixed for the second: the 1M haystack
overshot the context; the multi-user decode tried only 8 and 14 users, which cannot run when
only 4 sessions load at 1M; and the client cut `/metrics` short.

Second run (same day, 19 minutes): **the needle was found at 993,828 tokens** in 478 s (prefill
1,928 tok/s at that depth, decode 94 tok/s after it); 297,629 tokens again at 2,631 tok/s. With
"our" sampling and thinking on (temperature 0.6, which the probe sent and no call of ours does;
chats run at 1.0, so these and the 117 tok/s single-user figure probably overstate ours; not yet
measured), 2 users together decode 153 tok/s and 4 users 208 (about 52
each). `gufo_shared_state_bytes` reads 26.1 GiB with no waits, pauses or preemptions. GTT rose
from 41.7 GiB loaded to 64.7 GiB after the long requests, Gufo's RAM prompt cache filling its
32 GiB budget (it refused one capture for capacity), which G2's pricing has to carry.

**Exit met** on prefill (3.2-3.8x ours at 32k), speculative decode (about 2x ours with our
sampling and thinking on), the needle at 1M, and the per-session claim (31.0 GiB against §3's
30.9). Three readings stay open, none of them a reason to stop, and carry forward:
- Per-token state. Gufo logs no per-token figure, and the shared pool (26.1 GiB for two
  full-context sessions, about 13 KiB a token if it were all K/V) does not square with §3's 22
  KiB; G1 measures K/V per token directly when it checks the q8_0 cache. A lower real cost only
  makes §3's budget conservative.
- Resident weights. GTT less the shared pool, the projector and the cache backing leaves about
  13 GiB, against the 23 GiB §3 books, because GTT does not count the file-backed pages; G2
  prices from a host-memory reading instead.
- Today's engine footprint at 2M x 14. The probe unloads resident models before it stops the
  engine, so its before-and-after reading was empty; G2 reads it from the running engine.

A small PR, then a run from the debug console. The PR adds a supervisor one-shot beside the
perplexity job: under the engine-switch hold it stops the pooled engine, pulls Gufo's runtime
image by a digest allowlisted in code (the supervisor pulls it, no terminal), runs it against
the installed q8e files, and restarts the previous engine. An owner-token debug route starts it
and returns its log; tests cover the route, the allowlist and the hold; `DEBUG_ACCESS.md` gains
the route. It is the first time the supervisor pulls a third-party image, so the PR gets the
security-only review agent as well as the general one (CLAUDE.md rule 12).

The run records:
- `gufo diagnose` (kernel, firmware, GTT, memlock). A host gap, such as the GTT that turns off
  cache lending, is reported to the owner as a gap, per CLAUDE.md rule 10.
- Shard 1's SHA-256 against Gufo's lock (the box's copy may be MTP-grafted), its
  `qwen4exp.context_length`, and whether the Q8_0 engram file holds
  `per_layer_token_embd.weight` with the shape Gufo checks.
- Today's engine footprint at 2M x 14, read the same way, as the baseline for §3.
- `gufo bench` prefill and decode at depth 0 / 8k / 32k, with and without MTP, on the stock Q4
  files (unpatched Gufo needs shard 2; G0 fetches it and the BF16 projector into a scratch folder and deletes them after).
- A `gufo serve` load at 1M context (with `--enable-yarn`, expected, unless the native context is 1M)
  and the projector, at the largest session count that fits, reading per-session and shared
  state and the `event=ngram_table` placement line from its load log, with Gufo's
  `queue_budget` load line; the run records whether ComfyUI was up, so a second run with klein
  loaded from the PWA gives the klein-resident reading.
- One request longer than 262,144 tokens, and a needle at 1M, compared with today's engine's
  recorded long-context results (the probe has today's engine stopped).
- Gufo's `/slots` and `/props` fields, `/apply-template`, `/health` and `/ready`, and `prompt_progress` in a
  stream, against the readers in §4, and each sampler field we send.
- Resident memory measured directly (GTT with Gufo loaded, less the box idle): Gufo's own log
  puts stock UD-Q4_K_XL at 33.8 GiB resident without saying what it counts, against the 23 GiB
  §3 books, and its loader re-encodes the token embedding to Q8_0 and adds about 163 MiB of
  draft-vocabulary rows.
- The MTP head on the box's grafted shard 1: about 4 tokens accepted per step with the current
  head (Gufo measured 4.04 at 124.6 tok/s, against 2.70 and 103.4 for the old one), read from
  the decode timings, alongside the SHA-256 check.
- Decode with 8 and 14 users at once, since Gufo publishes nothing above 8 sessions, and with
  our real sampler settings and thinking on as well as greedy: Gufo's published speeds are
  greedy with thinking off (DFlash2 at one user measured 109 tok/s sampled with thinking on,
  against 135 greedy). Power limit and shader clocks are recorded with every bench.

**Exit:** prefill at least 2x ours at 32k, speculative decode at least 1.5x ours on short code with our sampler settings and thinking on,
the needle found at 1M, and the logged per-token and per-session state within 15% of §3.
Otherwise the plan stops here and records why.

### G1 — The patches and the image 🟡 (measured; P4 agreement open)
P1, P2, P3 and P4 (§3) with unit tests (P4's for its size arithmetic and the layout and snapshot identity) beside Gufo's own HIP-free tests (`gufo:tests/runtime/mem/`, where `ledger_test.cpp` covers `FitSessions`, and `gufo:tests/families/qwen/qwen4exp/weight_source_test.cpp`; the region and session-state tests are HIP-only, which is why G1's exit has an on-box greedy check),
carried in `deploy/patches/gufo/` with an apply-once script like `apply-llama-patches.sh`, and
`deploy/Dockerfile.gufo`, whose build stage applies them and runs those tests. CI checks the
patches apply to the pinned commit. A second, throwaway build with every extension (the default `*`) runs in G1 too, so a break in a model that shares the patched code shows up here. The one-shot gets shard 2 and the BF16 projector into a scratch folder
the way G0 did (deleted after), since the engine's own install arrives in G2. The G0 one-shot learns to build this image from the
box's checked-out source (the supervisor runs the build, as Ops → Rebuild does for engine images)
and to run it in place of the upstream one, including `gufo bench`. Offered upstream once the owner agrees. The PR gets the security-only review agent as well as the general one, because the build trusts Gufo's binary cache and its signing key and ships the whole Nix closure. **Exit**, from the debug
console: the image builds on the box with its tests passing, the G0 one-shot, pointed at our image, reports
the ROCm runtime library the running process loaded and it is the patched one; the patched engine loads 2M x 14 x 1M with the projector and the
Q8 engram, and serves a request; and, because P2's GPU-side edits are HIP code the HIP-free tests
cannot reach, greedy output (temperature 0) of the patched build matches the unpatched one token
for token, both reading shard 2's own IQ4_NL table (the patched one through `--ngram-table`, which also exercises P3's second reader), since the Q8 table gives different tokens by design, on fixed prompts that run past several pooled-key blocks, resume from a cache restore (both builds restored, never one restored against one cold, which Gufo measures at mean KL 0.12 apart on Q4),
cross a YaRN factor change, and include an image; a second start skips the full weight hash.
Those equality checks run with `--kv-type f16`. Then P4's checks, against that F16 run on the same
image: greedy output on the same fixed prompts agrees with F16 on at least the share llama.cpp's
own q8_0 cache agrees with its F16 one (measured in the same one-shot), the needle found at 128k,
512k and 1M, prefill and decode at 32k within 10% of F16, the needle and greedy agreement rerun
after several YaRN factor steps and a save/restore round trip at a factor above 1, and a 2M x 14
load whose logged pool is within 15% of G0's measured F16 K/V rate times 34/64 plus the F16
pooled-key rate. If P4 fails them, G2 ships on F16 with the gufo pool's default at 1M instead of 2M (§4 Pool shape, §6), and P4 is
reworked before the engine is made the default in G6.

**Landed so far (G1, first PR).** P1-P3 are `deploy/patches/gufo/0001-0003`, applied to the
commit in `deploy/patches/gufo/PIN` by `apply-gufo-patches.sh` (one commit, idempotent, refuses a
dirty tree or a patch that does not apply). `deploy/gufo/package.nix` builds the pinned flake's
default package with only the `qwen4_35b_a3b` extension and `deploy/gufo/tests.nix` builds the
HIP-free `mem` and `qwen4exp` tests plus `text_model_runner_test`; `deploy/Dockerfile.gufo` runs
the tests before the engine build, checks the wrapper points at the patched ROCm runtime, and copies
the Nix closure into a Debian runtime (user `gufo`, uid 10001, cache in `/home/gufo/.cache`, `gufo`
and llama-swap on `PATH`, no entrypoint). CI's `gufo-patches` job clones the pin and applies the
patches. Where the build differs from §3:
- P1's `--shared-state-tokens` is a provider option of the Qwen4 extension (`extension.json`) that
  sets a new `shared_state_cap_bytes` field on the runner's resource claim, not a Rust CLI flag; the
  server's fit check then refuses a cap that does not fit beside the sessions' fixed state.
- P2 drops the per-session vision term only when the cap is set, and only then do images charge
  the pool (Gufo's automatic shared fit, without the flag, still reserves image rows up front). A
  short pool first reclaims idle sessions' cached state, as admission does (keeping any a disk
  write still reads), and only then fails the image with the retryable `memory_pressure` error
  instead of queueing inside Gufo; an image larger than the whole pool is refused as permanent.
  Admission still counts only K/V, so a lone request whose K/V fills the pool can be told to retry
  an image no retry will fit: G2's client bounds its retries rather than looping. G1's on-box
  exit adds an image request against a pool already full of idle cached conversations.
- P3's `--ngram-table` is accepted by `serve`, `bench` and `prompt`, and folds the table's identity
  into the disk-cache fingerprint as planned.
- P4 (`0004-kv-q8.patch`) adds `--kv-type f16|q8_0` to `serve`, `bench` and `prompt` (F16 the
  default). A q8_0 row keeps its 32-value blocks' int8 codes first and their F16 scales after them
  (544 bytes for Qwen4's 512 values, against 1,024), for the trunk and the MTP draft. The stores,
  the fused preparation, decode and WMMA prefill attention, and YaRN re-rotation read and write
  that layout; decode dequantizes to F32, which holds code times scale exactly, and WMMA prefill
  stages each value as F16 and keeps its F16 math. The fused QKV projection does not quantize in
  its epilogue (the shuffles stopped its token loop from unrolling and spilled 544 bytes a lane):
  with q8_0 it leaves F32 rows that `StoreKv` quantizes, one extra launch per attention layer of a
  wide prefill. Every F16 kernel compiles to the same machine code as upstream's (compared kernel
  by kernel for gfx1151), and F16 snapshots and cache identities keep their bytes: q8_0 snapshots
  carry their own header magic, and the disk-cache identity gains a `kv_cache=q8_0` line only for
  q8_0. The engine refuses q8_0 for any attention shape but Qwen4 35B-A3B's whole model (16 query
  heads over 2 K/V heads), so Flash-Next and a TP=2 rank stay on F16. One cost to watch in G1: a
  q8_0 row does not divide a 2 MiB page, so a continuation restore copies K/V rows rather than
  adopting the cached pages. Another: re-rotation requantizes, so each dynamic-YaRN factor step
  (and a cache capture taken at a factor above 1) adds up to about one quantization step to the
  rotary dimensions of every cached key, which G1's checks after several factor steps measure. The HIP-free test (`qwen4exp_kv_type_test`) covers the row arithmetic,
  the option's spellings, the supported shapes, the layout's row sizes and the identity; the GPU
  checks are new cases in `gufo:tests/families/qwen/qwen4exp/attention_ops_test.cpp` (q8_0 stores
  against ggml's rounding, the fused preparation equal to `StoreKv`, decode within its FP64 limit
  over the dequantized cache, WMMA bit-equal to its F16 route over the staged tiles, and
  re-rotation), and the fused QKV projection's F32 rows rounding to exactly its F16 cache rows
  (`gufo:tests/families/qwen/qwen4exp/f16_projection_ops_test.cpp`), which G1's exit runs on the
  box beside the checks below.
- Patch 0005 (`0005-kv-q8-fit-mix.patch`, 2026-12-18) adds three more `--kv-type` values that
  keep q8_0's row (34 bytes per 32 values) and change what a block holds, after the owner asked
  whether q8_0's rounding could be improved. A read of both sources found Gufo's q8_0 and
  llama.cpp's `quantize_row_q8_0_ref` round identically, so the agreement gap below is not a
  rounding fault; these lower the noise 8 bits leave. **`q8_fit`** tries eight scales from
  max|x| / 127 up in 0.6% steps and stores the one whose codes land nearest the block (about
  8% less noise on Gaussian blocks; readers are unchanged). **`q8_mix`** stores a signed
  32-point Walsh-Hadamard transform of each block, which spreads a few large values over the
  block before they set its scale; attention mixes each query the same way (an orthogonal
  transform, so every score is kept) and unmixes the summed values before the output gate, two
  small launches a layer. On blocks with outliers it roughly halves the noise, and on evenly
  spread blocks it changes nothing, so its worth depends on the real K/V rows. **`q8_mix_fit`**
  does both. q8_0 and F16 rows keep their bytes; each type has its own snapshot magic and
  cache identity. Mixed rows are refused with YaRN (re-rotation would have to unmix every key),
  which this model does not use. All three are owner-selectable beside q8_0 and F16 at the same
  price as q8_0 (`local_catalog.GUFO_KV_Q8_VARIANTS`), on trial: q8_0 stays the default until
  the box measures them. Not run on a GPU before merging: the store logic was checked on the
  host by running the kernel's own lane code on 32 lock-stepped threads, the HIP-free test
  covers the names, modes and the transform, and the GPU cases (`CheckQ8Variant`: the stored
  blocks, the noise against q8_0 on spiky rows, decode and WMMA attention against FP64 over the
  values the rows stand for, and a last-tile launch) run with stage `p4` below.

**Built (G1, the on-box exit).** The exit runs as stage `g1` of the G0 one-shot
(`POST /llm/gufo-probe` `{"stage": "g1"}`, `deploy/gufo-probe-g1.sh`). It builds `jbrain2-gufo:local`
and a GPU-test image (`Dockerfile.gufo`'s `gputests` target: Gufo's own `checked` package with the
`qwen4exp` CTest label for gfx1151, packed by Gufo's `linux_artifact.py` and run by its
`ctest_bundle.py`, with no network). It then runs the checks above in that order, each a `RESULT`
line: `rocr` (the loaded `libhsa-runtime64` is the image's patched one), `restart` (two starts
with the disk cache on, the only path where Gufo hashes weights: the second reuses the saved
digests, judged by their files being left in place; load times are reported), `equal_stock_patched`, `agree_gufo_q8` and
`agree_llama_q8` (llama.cpp's own q8_0 vs F16 on the plain model's shard 1, from the flash-next
image as a locked-down service on the probe network; it runs no image, so P4's verdict compares
the prompts both ran: the three fixed text prompts (llama.cpp runs no image) plus 40 short varied ones (`_AGREE_PROMPTS`), since on the three alone one early near-tie scores a whole answer 0; stage `p4` reruns the GPU tests, this and the speed check, then serves and times patch 0005's three types (a type that fails to serve is logged, not judged, and the verdict is emitted again with them under `variants`). Without the plain model or that image the verdict fails, since G1's
exit needs llama.cpp's number), `agree_gufo_q8_fit`, `agree_gufo_q8_mix` and `agree_gufo_q8_mix_fit` (patch 0005's types against the same F16 answers), `bench_<type>` at 32k for F16 and every q8 type, `p4_verdict` (q8_0's agreement and 10%
speed checks, judged), `full_q8_0` and `full_f16` (14 sessions at 1M over a 2M pool with the Q8
engram and projector, the logged pool, needles at 128k, 512k and 1M on q8_0, each judged found),
`pool_image` (four 66k conversations overrun a 262,144-token pool, so the image can only be served
by reclaiming idle state; the pool's metrics before and after it are kept), and the
throwaway every-extension build when time allows. Two checks are read by hand from the results:
the pool against G0's F16 rate (15%), and that the third greedy prompt resumed from cache on both
builds (two sessions, so it should reuse the first prompt's cached document; the server log shows
it). The YaRN steps do not apply: G0 measured the Q8 file's native context at 1,048,576, so no
factor above 1 is used.

**Measured on the box (2026-12-18).** The first run stopped at the image build: the install check
read `gufo --version` through `head -n 1 | grep -q` under pipefail and failed with SIGPIPE (141).
That was fixed, and CI's `gufo-image` job now builds the image and the GPU-test image end to end
before the box does (about 40 min on a runner). A source sweep then found that the restart check
could never pass, since Gufo hashes weights only with the disk cache on, so it got its own pair of
starts. Run 2 passed every check except P4's agreement, and `pool_image` did not force a reclaim:
- Image built; Gufo's `qwen4exp` GPU tests passed 34 of 34; the running process maps the patched
  ROCm runtime (`rocm-runtime-10.1`).
- P1-P3 change no token: patched F16 equals stock on all four prompts (long document, code, cache
  restore, image), token for token. Whether the third prompt resumed from cache was not read from
  the server log separately. A second start reuses the weight digests (load 24.7 s, then 9.3 s).
- 32k speed, q8_0 against F16: prefill 3,114 against 3,139 tok/s (0.99), decode 58.8 against
  58.2 (1.01); the `p4` rerun gave 0.985 and 0.99.
- 14 sessions at 1M over a 2M pool with the Q8 engram and projector load on both caches. The
  logged pool is 24.8 GiB on q8_0 against 45.4 GiB on F16, matching the estimates of about 25
  and 45 GiB above (a ratio of 0.546 against 34/64 = 0.531), well within 15%. GTT was 42.6 GiB
  loaded on either, since the pool maps on demand, and 56.3 GiB after the q8_0 needles. Short
  decode on the full load: 118 tok/s q8_0, 111 F16.
- Needles on q8_0, all found: 128k in 46 s, 512k in 200 s, 1M (1,041,127 prompt tokens) in 466 s.
- An image after four filler conversations was answered correctly, but the 3.1 GiB pool was only
  80% charged when it arrived, so the reclaim path was not forced and no request was preempted
  or made to wait. A forced reclaim is still owed
  before G6.
- The every-extension build passed.
- **P4's agreement failed its bar.** Greedy tokens shared before the first difference, q8_0
  against F16, averaged over the 43 prompts both engines ran: Gufo 0.308, llama.cpp 0.399 (6 of
  them identical on each). Per prompt, Gufo's q8_0 held longer on 17 and llama.cpp's on 21 (5
  ties): a paired t of -2.06, p about 0.05. Every q8_0 answer read was correct; the differences
  are early wording forks between near-tied tokens. By the exit rule above, F16 with a 1M pool is
  the fallback. It is deliberately deferred: speed, needles and answers were fine and greedy
  prefix agreement across two engines is a coarse proxy, so G2's q8_0 default stays until the
  owner chooses, with a KL or perplexity comparison as the sharper measure.

**Pin bump to `50f23c7` (2026-12-18).** `PIN` moved from `f3ed1488` to Gufo main at `50f23c7`, 17
commits later, and the five patches were rebased onto it with no conflicts and regenerated; the
patched tree is the same as `git rebase` of the old series gives. The one upstream change that
meets ours is `gufo` #2151: every pass now pools the indexer blocks it completes, rather than only
once a session passes `indexer_top_k`. P2 maps pooled-key rows from the token frontier
(`EnsureKv`), so blocks pooled earlier stay inside the rows it backs. #2151 also bumps Qwen4's
snapshot payload version, so the first start on the new image discards the disk cache once. The
G1 probe is owed again on the box before this image is trusted like the last one.

**Pin bump to v0.44.0 (2026-12-21).** `PIN` moved from `50f23c7` to `6162ae2b`, the v0.44.0
release, 77 commits later, and the ten patches were rebased onto it and regenerated. Three needed
hands: 0004 and 0005 change the attention launchers beside block selection, which `gufo` #2250
moved to `kernels_select.hip.cpp` (our patches never edited selection, so they now simply do not
carry it), and 0009's parser tests sit beside #2185's. What meets our box: #2250 selects prompt
rows without the score matrix from 64k tokens of context, so every long chat takes it (upstream
measured +1.8% prefill at 256k, +13% at 512k and +32% at 1M on the Q8 build, with the same greedy
output); it reads the pooled keys patch 0002 maps, only as far as the live blocks; #2250 also takes about 33 MiB more at load; #2238 writes a prompt target
other requests share to disk as a branch point, so a primed prefix an earlier prompt shares is no
longer skipped by the disk tier's spacing; #2203 adds each running request's draft
acceptance to `/slots`. Owed on the box: the G1 probe with its GPU tests, and one
prompt past 64k read on q8_0 K/V.

**Pin bump past v0.44.0 (2026-12-23).** `PIN` moved from `6162ae2b` to Gufo main at `ae2856c3`, 76
commits later, and the twelve patches were rebased onto it and regenerated; 0013 is new. What meets
our box: `gufo` #2290 speeds up Qwen4's MTP verification and decoding on Strix Halo (its launches
serve every call; its longer solo drafts and shared logit rows only a greedy call decoding alone,
and our chats sample); #2277 screens the verify head on an in-place Q8_0 head; #2279 and #2357
make the RAM cache's log lines true about why it stopped growing and what it evicted; #2280 counts
cancellation polls as progress for the stall timeout. Neither #2290 nor #2277 states a figure we
can compare, so the gain is unknown until it is measured here. Upstream's tests moved to doctest
in split files, so 0010 to 0012 add theirs in
`component_text_cache_assignment_test.cpp`. Two patches needed hands. #2290 gives the attention
launchers a fused indexer-key path and applies the output gate inside the merge of the split
partials: 0004 carries the q8 rows through both, and 0005 keeps the gate a launch of its own for
the "mix" types (which the box runs), because their values come out mixed and only a whole block
unmixes. 0007's gate options sit beside #2290's solo-greedy rule and leave it alone.
The doctest move also renamed the cache suite's tests to one per case, which `deploy/gufo/tests.nix`
would have matched none of and still passed: it now runs each suite by name and fails on one that
matches nothing. It also runs `openai_chat_test`, which showed that 0009 streamed the name of a list
argument whose value is not a list, before the call failed; it now waits for the opening bracket.
Owed on the box: the G1 probe with its GPU tests, and decode speed before and after.

**Pin bump for the screened head (2026-12-23, later the same day).** `PIN` moved from `ae2856c3` to
Gufo main at `d033f30b`, 33 commits later, for `gufo` #2366: the output head computes only the
tokens that can still be chosen, and MTP ends each draft chain by its estimated survival instead of
fixed gates. Upstream measured UD-Q4_K_XL with MTP at its default sampling, which is ours, at
128.25 → 144.43 tok/s (+11.7% averaged over ten kinds of request), greedy +3 to +7% at 8k-111k
tokens, and the same greedy text. It takes about 143 MB more GPU memory. Upstream tests at about
120 W and this box runs at 85 W, so our gain may differ. The other patches rebased with only
neighboring include lines to merge. 0007 is dropped rather than carried: the survival rule replaces
the gates it exposed for sampled calls, and no setting of them had beaten the defaults (G5). The
numbers of the later patches stay. Baseline for the box check: 97 tok/s over ten answers of up to
3,000 tokens, box idle, on `ae2856c3` (2026-12-23). The owner chose to merge first and test after
the update, since the box builds only from main.

**Measured on the box (2026-12-23, `d033f30b`, 85 W, the same prompts, twenty answers in two
passes):** 102.7 tok/s against 97.5 (+5%), all output tokens over all decode time. The gain is on short
prompts, 106.9 against 97.4 (+10%, twelve answers against six); with 60k tokens of context there
was none, 96.7 against 97.5 (eight against four). One answer varies by about 10%, and live calls
overlapped three of the twenty. Reading from scratch is unchanged at about 2,800 tok/s. The primed
prefix restored from disk after the reload (chats are read again, §G4) and the log had no errors. Still owed: Gufo's GPU tests, which
take local replies down while they run.

**Patch 0013, a long chat's pictures (2026-12-23).** Traces of 30 hours showed chats past 256k
tokens waiting 2.6 s (median, 4.7 s at the 90th percentile) in the queue before every step, with
their session live and nothing to restore. Gufo prepares a prompt before it queues it: each picture
of the conversation goes through a 128 MiB LRU of decoded, resized pixels, in order. That holds
about 20 pictures at 1920x1080, and a chat with more misses on every one, every step. Benchmarked
off the box: 60 pictures took 4.3 s a step and take 7 ms once they fit, 140 took 10 s and take 14 ms.
Qwen4's and Flash-Next's cache is now 1 GiB, about 150 pictures, taken from host RAM only as
pictures arrive but booked whole in the ledger's host column (`picture_cache_gb`). Each picture is also hashed once, not at every step (0.35 s for 60), which
changes the image part of a cache identity: a checkpoint with pictures from before the bump is not
found again, and the primed prefixes hold none. Owed on the box: `queue_ms` past 256k.

**Pin bump to v0.45.0 (2026-12-25).** `PIN` moved from `d033f30b` to `3b440f24`, the v0.45.0
release, 62 commits later, and the twelve patches were rebased onto it and regenerated. What meets
our box: `gufo` #2426 speeds up Qwen4's and Flash-Next's prefill with new kernels whose output is
bit-exact (same logits, same text). Upstream measured Qwen4 Q4 prefill at +6.5% for 512 tokens,
+9.4% at 2,048 and +11.8% at 8,192, Q8 about the same, and Flash-Next +3-4%; prompts under 200
tokens barely change, and it takes 2 MiB more scratch. Upstream's Qwen4 table (Dec 18 against
Dec 24) also shows decode up about 7%, but most of that is #2290 and #2366, which our previous pin
already carried. #2432 keeps a prompt checkpoint when a decode pass is canceled, #2353 evicts only
checkpoints whose removal returns memory, and #2479 keeps the deepest grid checkpoint under a
small RAM budget. #2440 answers an image request with 503 `device_lost` when the GPU is lost.
Upstream moved every HTTP route and the CLI from C++ to Rust (#2419, #2441, #2454, #2460, #2470,
#2457); the `/slots`, `/props`, `/ready`, `/health` and `/tokenize` answers we read keep their
fields. The release's breaking changes are all in Loom packages and Qwen3-TTS, neither of which we
serve. Four patches needed hands. #2426 gives `AttentionF16Gemm` an input stride, so 0004 now
passes it beside its K/V type (the Q8_0 overload and the staging test take both). #2456 keeps a
tool call whose values do not fit their type when no grammar holds the model to them, so 0009
now streams a list or object early only under a grammar: without one, a list that never closes
arrives as text, which the streamed prefix would contradict. Qwen4 and Flash-Next bind one
whenever tools are offered, so our calls still stream. Upstream's
OpenAI decoder now reads `stop` itself, so 0010's `cache_sacrificial` and 0011's `cache_ram` sit
before it. #2353 adds `returns_memory` to the retention request beside 0011's `covered_only`, and #2479
adds `grid_reach` to the capture plan; a request kept out of the RAM cache still plans no grid
points. Upstream's C++ chat route is gone, so 0010's and 0011's API tests call the test helper
that replaced it, and their Rust tests decode a Responses body, the variant that replaced
`ResponseControls`. Measured below.

**Measured on the box (2026-12-26, v0.45.0, the patched tree `53337b2` on `3b440f24`, 85 W).**
Prompts with nothing cached, sent through the debug console, read at 3,220-3,390 tok/s at 7.6k
tokens and 3,230-3,240 at 30k (three runs each; a fourth 7.6k call, capped at 16 output tokens,
read 2,787). The box's own recurring calls, cold and alone, moved the same way: the daily agent
call at about 20k fresh tokens read 2,790 and 2,910 on the old pin and 3,025 on this one, and the
morning tool reviews (4k-24k) a median of about 2,900 on the old pin and 3,128 on this one. That
is about 2,800-2,900 before, as on Dec 23, and 3,000-3,400 now. Decode is unchanged: five prose
answers of up to 700 tokens with MTP read 84-109 tok/s and one code answer 159, against 106.9 on
short prompts on Dec 23 (102.7 over all twenty, counted as all output tokens over all decode time,
so the two are not exact matches). The `p4` probe passed its judged checks: Gufo's GPU tests 41 of
41, the patched ROCm runtime loaded, and q8_0 at 32k within 10% of F16 (prefill 3,271 against
3,298, decode 63.9 against 64.0). Greedy agreement with F16, which is reported and no longer ranked
against llama.cpp's 0.399, was 0.324 on q8_0 (0.308 at G1) and 0.33-0.36 on the other q8 types,
so the P4 agreement question stays open. The probe's `gufo bench` at 32k reads above live calls;
against G1's first run it shows +5% prefill and +9% decode without speculation. Still owed: one
prompt past 64k read on q8_0 K/V (the v0.44.0 bump's check), and `queue_ms` past 256k (patch 0013).

### G2 — The engine, with slot work off ✅
*Landed so far (2026-12-17):* the engine identity (`gufo` in `llm/engine.py`, kept out of
`engines.SELECTABLE`, so a switch onto it was a 409 until the rest of this wave landed), the
catalog entry with `weights_from`, `pins_slots=False` and its own `KvPool`, the K/V type
setting and its pricing (`local_catalog.kv_type`, `PUT /llm/local-models/{id}/kv-type`), the
unsaved pool priced at `n_ctx` (`LocalModel.default_window`), the `render()` branch and its
golden file, the gufo flag allowlist, the resolver and measured size for the linked layout,
and the effort migration. Then the pinning and slot-work gates: every slot-work path reads
`local_catalog.slot_pool_of` (None on Gufo) while the caps keep `pool_of`, the gateway refuses a
slot save, restore, erase or probe on an engine that does not pin, jcode's route admits a Gufo
call on the jcode cap alone, and `openai_slot_fit.strip_client_overrides` drops a relayed
request's speculation fields and a top-level `reasoning_effort` beside the template's own (the
G3 shaping our own adapter already met). Then the service: the `gufo` compose service (its own
profile, image and config, the `local-llm` alias, ROCm devices and memlock, every capability
dropped, a `gufo_cache` volume), `deploy/local-engine.sh` taking three engines (every other
engine released before one starts, each ready alternative created stopped, Gufo's image built
and dropped by its own catalog answer), the update's engine removal, the model sync's
`llama-swap.gufo.yaml` render and removal, the supervisor's `ENGINE_SERVICES` and Coder smoke
targets, and both squid deny lists. The service runs with a read-only root, and Gufo's disk
prompt cache is left off for now: it would persist every cached prompt, firewalled-domain and
knowledge-base chats included, past the rule `kv_conversation.cache_allowed` holds the standard
engine's disk cache to, so G4 brings it back only with a per-request "do not persist" that rule
drives (the RAM cache stays on). Uninstalling Gufo drops its image and its `gufo_cache` volume.
The weights sync and layout landed next: the gufo entry downloads only its own shard 2 and
projector, links q8e's shard 1 and engram in by relative symlink, installs q8e first when it is
missing (the disk check and the PWA's progress count only what the entry downloads itself,
`own_size_gb`), and keeps q8e from the prune while the entry is installed. Then the console
checks: every page-cache drop site resolves an entry's folders through
`local_catalog.served_folders`, so while Gufo is up its base keeps the Q8 engram's cache (the
rest of the base is dropped) and its unload drops both folders; a Gufo load waits on `/ready`
for as long as llama-swap does; the debug switch takes `fail_smoke`; and `GET
/llm/slot-pin-leaks` counts, from box events written where each request leaves for the engine,
any `id_slot` or slot action that reached a non-pinning engine. Then the PWA's three-engine
selector (mock C): the engine read lists `gufo_models` and prices every pool and K/V type of
each model (`load_choices`), and Ops → Engine's Sheet arms a switch to Gufo or a confirmed K/V or
pool change while it serves (`docs/reference/DESIGN.md`, "Ops Engine page"). Last, Gufo joined
`engines.SELECTABLE` (2026-12-18): a switch onto it now needs only its container and installed
weights, and once installed it gets a reasoning-levels card like the Pooled engine; `STRIX_HALO_SETUP.md`
gained the engine and `PROMPT_CACHE.md` the note that its layers stand down on Gufo. The code
of this wave is complete, and its exit was run on the box (below). The first switch on the box (2026-12-18) rolled back cleanly and showed the GGUF we pin is natively 1M (`qwen4exp.context_length` 1048576, not the 262,144 Gufo's source names), so Gufo refused `--enable-yarn`; the launch line no longer passes it, and §2's "expected `--enable-yarn`" is superseded. It also now passes `--max-request-bytes` 128 MiB, as G1's probe does, since Gufo's default body cap is below a 1M-token prompt. One deliberate narrowing: the
Gufo engine has one entry, so it has no selected-model setting yet (`local_catalog.gufo_model`
serves its first installed entry); G6's comparison sibling adds one.

The compose service, the third engine everywhere §4 lists it (identity, two-engine
assumptions, sole model and switch, deploy scripts, the effort migration), the `render()`
branch and its golden file, the gufo flag allowlist, the K/V type as its own owner setting
(default q8_0) that replaces the entry's default, the way `context_window` does, not a free-form
extra arg (the cost model never parses `extra_server_args`, `local_catalog.py`): `render()` emits
`--kv-type` from it, and `_kv_gb` (`local_catalog.py`), which every pricing function funnels
through, resolves the gufo entry's per-token K/V figure by model id from a module-level selection
(the lookups and `CATALOG` stay untouched), set the way `set_flash_selection` is: on every
effective-engine read (`settings_store.py`), before each render (`llama_swap_config.py`) and on
save, so the worker and every API process agree (with a test that a second process picks up a
change); `footprint_gb`, `declared_gb` (residency and the gateway's load charge),
`load_footprint_gb` (gateway and `api/engine.py`), `residency._footprint`, the smoke test, the
settings meter, the ledger and the pool picker then all price it, with a test that each prices
both types; the type is flipped from the PWA's model sheet or `PUT
/llm/local-models/{id}/kv-type`, the catalog entry with `weights_from`, its
own `KvPool` and `pins_slots=False`, its footprint, the Weights row (sync with `weights_from`
and the link, resolver, size, prune keep-set), the flags-read-off-the-entry row (speculation and
the page-cache keep rule), load readiness via `/ready`, the squid deny lists, the model-id lists, and every pinning
and slot-work gate from §4, all before the engine can be selected. Then the `fail_smoke` fault
injection, the debug count of pinned or slot-action requests (both in `DEBUG_ACCESS.md`), and
the three-engine PWA selector from its new mock; `STRIX_HALO_SETUP.md` gains the
engine, `SERVICES.md` a gufo service row, and `PROMPT_CACHE.md` the note that the slot and keeper cache layers do not apply on gufo. The PR gets the security-only review agent too, since it adds a service with `/dev/kfd` and unlimited memlock. **Exit**, from the PWA and the debug console: Ops → Engine switches to Gufo and back;
a forced smoke failure rolls back; while Gufo serves, the debug count of pinned or slot-action
requests stays at zero.

**Exit met on the box (2026-12-18, at `748c44f`), from the debug console (the PWA's Ops → Engine sheet sends the same switch route; it was not tapped that night):** the switch to Gufo loaded `qwen4-35b-a3b-q8e-gufo` (q8_0 K/V, 2M pool) in 19 s and passed the text, tool-call and image smoke; two real Jerv turns answered and every request to Gufo returned 200; `GET /llm/slot-pin-leaks` stayed at zero; a `fail_smoke` switch from Gufo to the Pooled engine rolled back to Gufo; and the switch back to the Pooled engine passed its smoke.

### G3 — Requests, errors and meters 🟡
**Landed (2026-12-21):** per-call prefill progress. Every adapter call to a Gufo model sends
`return_progress: true`, and its `prompt_progress` chunks feed the chat's prefill line and the
call's vitals row, instead of the first busy slot (`llm/prefill.py` `StreamedPrefill`). A relayed
client cannot ask for it (`openai_slot_fit`), since it says how much of a prompt was cached. The
rest of the wave is open.

The request-field shaping, the error mapping, per-call prefill progress from the stream, the
`max_prompt_tokens` check, and render admission from the ledger. Unit tests for each, plus an
owner-token debug probe that sends every request shape we build to the live engine and checks
behavior: effort changes the reasoning length, thinking off returns none, a JSON-schema answer
parses, a tool call round-trips (also with thinking off and no "No explanation." line, where Gufo's quality notes record an open case of the model answering in prose instead of a tool call), an image is described. **Exit:** a jerv chat, a plan run,
ingest, research and jcode complete on Gufo with no 4xx in the gateway log, and, with the pool
at 2M with the 16 GiB cache on q8_0 K/V (and, only if G1 left the engine on F16, at 1M and then
1.5M with an 8 GiB cache), a klein render beside a long chat fails neither and Gufo logs no `queue_budget_exceeded` (the result settles §3's estimate).

G3 also confirms Gufo never fetches an `image_url` itself (only inline images), since it sits
on the `internal` network, which has a route out, like the other two engines.

*Open: the Coder sandbox shares Gufo's prefix cache.* On llama-server a jcode call is pinned to
a slot of its own and never sent unpinned. On Gufo every call floats, and Gufo restores the
longest matching prefix into any session, so a hostile sandbox could time its first chunk to
test whether a guessed prefix (jerv's system prompt and a guessed turn) is cached. The route
already strips `timings` and every `usage` field but the three standard counts, which hides the
cache numbers but not the wall clock; G3 also makes the chunk's top level an allowlist, since
only llama-server's `timings` is dropped there today. G3 checks whether Gufo has a per-request cache namespace
to set on Coder calls; if it has none, the owner decides whether Coder runs on Gufo before the
engine becomes selectable.

### G4 — Cache and Ops 🟡
**Landed ahead of the rest (owner, 2026-12-21).** After the switch to Gufo raised prefill, the
owner chose: the RAM cache off for Qwen4 (`--cache-ram-bytes off`; its 16 GiB held about 1.2M
tokens of checkpoint copies), its memory given to the pool (choices now up to 2.5M and 3M), a
disk tier holding only prefixes (`--cache-disk` on the `gufo_cache` volume, 32 GiB; every request
but the keeper's primes sends `cache_persist: false`, so the "opt out" this wave waited for is
the default, and the firewall question goes away with conversations never written), and the
owner's chats keeping their live sessions ahead of automated work: patch 0010 adds a per-request
`cache_sacrificial`, which the box sends for scheduled tasks, background jobs and their
sub-agents and primes, and Gufo's cold pick and reclaim take empty and sacrificial sessions
before any holding a chat (`docs/reference/PROMPT_CACHE.md`, `llm/gufo_cache.py`). **Amended
2026-12-22:** the RAM cache is back at a size the owner picks (off, 5, 10 or 16 GiB, 10 by
default), because with none a Stop mid-answer re-read the whole chat. It holds checkpoints only
for the chats the owner replied in, latest first: patch 0011's `cache_ram: false` keeps every
other call out. That night a Stop in a 567k-token chat still read 503k again: patch 0004's q8
rows left 29% of the cache's 64 KiB pages empty, so 10 GiB refused the chat past 422k and
evicted what it had of it. Patch 0012 sizes the pages to the rows, which makes the lengths the
Engine page offers true, and keeps a chat's deepest checkpoint when a deeper one is well past
fitting. The
page counts the size in the box's memory: it is host RAM (11 GB resident with GTT unchanged),
not GTT. The keeper
primes every persona's prefix to the disk tier once per api start, once the owner has been
quiet ten minutes. Still owed here: the disk size as an owner setting and the exit
measurements below, which `GET /api/debug/llm/cache-trace` now reads per turn.

**Amended 2026-12-30: starting prompts only, written once.** The owner asked for the disk to hold
only the prompts that start a conversation, a tool run or a persona, without excessive writes,
and to be shown (the Context sheet's Disk cache tab, PR 3178). The box's call records showed the
primes writing about 26 GB a day: each resend that restored jerv from disk still queued its
prompt-end checkpoint (0.84 GB), and the full folder evicted the 4.6 GB rules persona, which was
then written again. Patch 0014 adds `cache_persist_prefix`: with `cache_persist: false` it
writes only the learned boundary at the end of the leading system turns and tools. Gufo writes
whatever that prefix holds, and some callers put a transcript, memories, a brief or a game's
state there, so only a chat's agent turn of a persona with a fixed prompt (jerv and the primed
personas) and the keeper's prime of it send it (`gufo_cache.starts_from_fixed_prompt`); Minecraft
Dave, the note persona and relays never do. What stays is about 2 GB for each new
version of jerv's prompt.

`--cache-ram-bytes` (landed) and `--cache-disk-bytes` as owner settings (the disk tier only once a
request can opt out of it, so a chat `kv_conversation.cache_allowed` keeps in RAM is never
written; G2 ships with the disk tier off; the disk one reuses the F4
conversation budget setting and its default), the pool size picker, and the shared-state and cache gauges
on the vitals and the pool sheet. **Exit:** after an engine restart
the owner's first turn reports `cache_n` close to its persona's primed prefix (a chat itself is
read again: the owner chose on 2026-12-21 not to write chats to disk), and the second turn of a long chat starts writing within
a few seconds; the startup log carries no `ram_budget_below_context` warning at the chosen size,
or the owner has accepted it.

### G5 — Speculation ◻️
**MTP tuning (patch 0007, landed ahead of the wave).** Gufo sets MTP's draft length per
model and ignores `--draft-tokens`: for Qwen4 and Flash-Next the ceiling is 7, and a
confidence gate ends each chain at its first draft below 0.85 (greedy, sharing the pass),
0.75 (greedy, alone), 0.95 on the proposal probability q (sampled, which is our traffic) or
drops a planned batch's last proposal below 0.6. Upstream swept those on its own prompts,
greedy with thinking off. Patch 0007 makes each a serve option (`--mtp-draft-max`,
`--mtp-gate`, `--mtp-alone-gate`, `--mtp-sampled-gate`, `--mtp-batch-drop`; unset keeps
upstream's value, so the shipped launch line is unchanged), and the Gufo allowlist takes them
as extra args, so a sweep runs from the debug console: set one, let the entry reload, and
compare decode tokens per second (not tokens per step) on the same prompts with our sampling
and thinking on. The sampled gate is the one most likely to move, since upstream's 0.95 was
chosen as "within noise" of 0.9-0.98. The disk cache's identity carries the ceiling, so each
`--mtp-draft-max` change misses every cached chat (a clean miss, not a bad restore) and the next
long chat re-prefills; sweep the gates first. Not reachable by the patch: the alone-drop
threshold (`traits().MtpAloneDropProbability()`), still a constant.

**Swept on the box (2026-12-22, before the v0.44.0 pin, q8_mix_fit, our sampling, 12 answers of 700 tokens
each on prompts up to 6k):** the defaults 91.6 and 91.7 tok/s (before and after), sampled gate
0.85 92.3, 0.70 91.4, 0.98 91.4, `--mtp-draft-max 4` 91.5. No setting beats the noise, so the
defaults stay. Not measured on long chats.

**Patch 0007 was dropped on 2026-12-23**, with the pin bump to `d033f30b`: upstream now ends a
sampled chain by its estimated survival, so these gates no longer decide our traffic. The
allowlist no longer takes the flags; a saved list that still has one is not applied at all, and the
reason is reported.

**DFlash2 is parked (2026-12-22):** its published gain is 2-10% on short prompts and code and a
loss on long ones, which is most of this box's traffic. What follows is the plan if that changes.

MTP is on from G2. This wave adds DFlash2: a second weight source on a catalog entry
(downloader, `resolve_weight`, `weights_size_gb`, the renderer), the drafter at its pinned
revision and its footprint, and an Ops switch between `mtp` and `dflash2`. **Exit:** both
measured on the box through the G0 one-shot's `gufo bench` on our image and through the debug
console's streaming `complete` on short code, prose, an 8k and a 32k prompt, summaries of 8k, 30k
and 56k documents, and four users at 32k, weighted by our own traffic. Gufo's own runs have MTP
ahead on long-document summaries (123 against 108 tok/s at 30k, 123 against 105 at 56k, and with
four users at 32k) and DFlash2 ahead by 8-10% on short prompts and 2-7% on code; ingest, page
rewrites and long chats are summary-heavy, so MTP may stay the default. The mode is
server-wide (Gufo rejects per-request draft fields). Switching it changes the disk cache's
identity (DFlash2 folds in the drafter's fingerprint), so the Ops switch says saved
conversations start cold after a change, and G4's restart test reruns under the mode that ships.

### G6 — Qualify, then make it the default ◻️
The quality checks from `../archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md` Q3 on Gufo against the llama.cpp
q8e reference: tool-call round trip, JSON schema, photo caption, screenshot OCR, token
agreement on fixed prompts (Gufo's own reports do not cover the Q8 engram pairing), needle in a
haystack at 128k, 512k and 1M, the evals that exist today (`backend/evals/box`, the
disambiguation layer; `evals/shape_probe.py`; `POST /api/debug/tool-eval`), and a
60-minute soak with klein renders interleaved. The UD-Q8_K_XL sibling (§2), installed only for this, runs the same quality checks and benches beside Q4 at a 1M pool and without klein beside it (at 2M it leaves no klein room, and at 1M the klein soak is not run, to keep the comparison about the weights), so the owner sees whether its quality is worth the slower decode; Q4 weights with the Q8 engram and q8_0 K/V stay the target. **Exit:** quality within noise of the reference, where noise is Gufo's own published gap to llama.cpp on the same weights (mean KL 0.019, 97.2% top-1 agreement, falling to 88.5% at 7.5k tokens) rather than exact token match, and a restored history is compared with a restored one, since decoding a history and prefilling it differ by mean KL 0.10-0.12 on any quant,
no crash in the soak, and the owner picks Gufo as the default engine for Qwen4. (The owner made
Gufo the only engine on 2026-12-22, so there is no llama.cpp engine left to fall back to, and the
llama.cpp q8e reference can no longer be run on the box: compare against Gufo's own published gap
and earlier recorded llama.cpp results.)

### G7 — More models on Gufo 🟡 (built; box probe owed)
The owner asked on 2026-12-18 for four choices on this engine (a fifth, Qwen4 v3.5, joined on 2026-12-28), with Flash-Next on "much less
kvpool", the pool "by model/quant" and "settable before switch". What upstream supports decided
the four (Gufo at `50f23c7`, Unsloth's repos at the revisions below):

| Choice | Catalog id | Files | Resident (GiB) | Pool | K/V |
|---|---|---|---|---|---|
| Qwen4 Q4 + Q8 engram (G2's) | `qwen4-35b-a3b-q8e-gufo` | q8e's, plus shard 2 and the projector | ~24 | 1M / 1.5M / **2M** | q8_0 (owner-set) |
| Qwen4 Q8 | `qwen4-35b-a3b-q8-gufo` | UD-Q8_K_XL at `400b9113`, its own folder, 58.9 GiB | ~38.6 | 1M / 1.5M / **2M** | q8_0 (owner-set) |
| Qwen4 Q4 v3.5 (added 2026-12-28) | `qwen4-35b-a3b-v35-gufo` | UD-Q4_K_XL at `b068eecc` (both shards, 34.9 GiB of its own) and the BF16 projector; q8e's Q8 engram | ~24.2 | 1M / 1.5M / **2M** | q8_0 (owner-set) |
| Flash-Next Q4 | `qwen3.8-flash-next-gufo` | UD-Q4_K_XL at `d9620119` (the revision Gufo's lock pins), the shared Q8_0 MTP head and the BF16 projector, 107.1 GiB | ~80.3 | **256k** / 384k / 512k | F16 only |
| Flash-Next Q4 + Q8 engram | `qwen3.8-flash-next-q8e-gufo` | the Q8_0 engram file alone (50.7 GiB); everything else from the Flash-Next Q4 folder | ~80.3 | **256k** / 384k / 512k | F16 only |

- **Unsloth's Dynamic v3.5 (owner, 2026-12-28).** Unsloth re-uploaded the Qwen4 quants on
  2026-12-28 with a new recipe and imatrix, claiming the best Terminal Bench 4.1 and DeepSWE scores
  of any GGUF and 10-20% shorter reasoning (their own benchmarks; none independent yet). Read over
  HTTP, UD-Q4_K_XL changed only in shard 1: `token_embd.weight` IQ4_NL to Q8_0 and `output.weight`
  Q6_K to Q8_0 (+0.38 GB), the MTP layer kept; shard 2, the Q8_0 engram, the MTP files and the
  projectors are byte-identical. It is a fifth choice rather than a pin bump so the owner could switch
  between the two and compare speed and quality on the box first (G8 has the result). Gufo's lock still pins
  `400b9113`, so upstream has not run this file. Its loader re-encodes the embedding to Q8_0
  either way, and a Q8_0 head takes the planar and screened Q8_0 routes instead of the Q6_K ones,
  reading about 30% more bytes for the head. With MTP on, a Q6_K head today is held twice (the
  Q6_K copy for the target and a Q8_0 copy for the drafts), so the v3.5 build holds about 0.4 GiB
  less. Both shards are the entry's own, because a `weights_from` entry links only the shards it
  lacks and q8e's shard 1 is the old one; it reads q8e's engram as G2's entry does.
- **No Flash-Next Q8.** Unsloth ships no UD-Q8_K_XL for Flash-Next, and its plain Q8_0 holds
  about 125 GiB beside its table, past the ~108 GiB the GPU maps. Gufo's model page documents
  only UD-Q4_K_XL. The owner took the Q8_0 engram table in its place (the decision card,
  2026-12-18), as Qwen4's q8e does: the table is read from the SSD, so GPU memory is unchanged.
  Its header was read over HTTP: `per_layer_token_embd.weight`, (160, 320,001,536), Q8_0, the
  shape of shard 4's IQ4_NL table.
- **Flash-Next's own download.** The Pooled engine's UD-IQ4_XS is not a quant Gufo serves (its
  maintainers declined it), so the Q4 entry downloads its own shards. Its shard 4 (the IQ4_NL
  table) is byte-identical to the IQ4_XS build's, but linking it in is left for later: the
  Pooled entry pins no revision.
- **Patch 0006.** Flash-Next's extension runs on the same qwen4exp runner as Qwen4, which already
  reads `--shared-state-tokens` (0001) and `--ngram-table` (0003) from its provider options; 0006
  only declares both for Flash-Next's provider, which Gufo otherwise refuses as unknown. P2's
  per-image reservation, in the shared engine, applies once the cap is set. `--kv-type` stays
  Qwen4's: 0004 refuses q8_0 on Flash-Next's shape, so its entries take no K/V choice and their
  launch line carries no `--kv-type`. G1's every-extension build already compiled Flash-Next
  against the patched engine; the image now ships `qwen4_35b_a3b;qwen38_flash_next` and its
  install check requires both.
- **Pool and memory.** Flash-Next keeps the Pooled engine's roles, caps and eleven sessions at its
  native 262,144 context (no YaRN). Its pool's floor is one full context (0001 refuses less).
  K/V is Gufo's published 27.5 KiB a token at F16 with MTP (3.44 GiB per 128k); fixed state and
  scratch are booked at Qwen4's derived 4 GiB, and the RAM cache at 4 GiB, a quarter of Qwen4's.
  Load bookings: 91.2 / 94.6 / 98.1 GiB at 256k / 384k / 512k. Image and music cannot run beside
  it, and on a kernel without the eviction fixes the render pause (§3) makes every render on Gufo need the model lent away anyway.
  Qwen4 Q8 books 55.0 / 61.2 / 67.4 GiB at 1M / 1.5M / 2M on q8_0 K/V.
- **Selection.** Gufo gained `llm_local_gufo_model`, kept like the Pooled engine's
  `llm_local_flash_model`: the render, the remap, the switch's preflight, model change and
  rollback, and the engine read (`gufo_model`) all go through `local_catalog.served_gufo_model`.
  The pool (the per-model window override) and the K/V type were already per catalog id, so each
  choice keeps its own. Ops → Engine's Sheet lists Gufo's models the way it lists the Pooled
  engine's (mock C's model list, reused rather than a new surface): pick one, set its pool (and
  K/V, for Qwen4) and Continue; settings for an engine that is not serving are saved at once, and
  a model change on a running Gufo goes through the same drain, load, smoke and rollback.
- **Page cache.** A Gufo entry that reads its table from a file of its own (`engram_include`, or an
  overlay's table) keeps that file's cache through every drop while it serves; G2's base-folder
  rule still covers Qwen4 q8e.

**Box probe, tonight** (PWA and debug console only):
1. Ops → Update, so the image rebuilds with Flash-Next; the update log shows the install check
   passing for both extensions.
2. On-box models: install Qwen4 Q8 (Gufo), then Flash-Next (Gufo), then Flash-Next Q8 engram
   (Gufo). The disk check refuses any that will not fit; Flash-Next's Q4 alone is ~107 GiB.
3. Ops → Engine → Gufo: pick Qwen4 Q8 at 2M, Continue, Switch. Expect a pass of the text, tool and
   image smoke; then `GET /llm/engine` for the switch record and the GTT reading against the
   55-67 GiB booked.
4. In the same Sheet, pick Flash-Next at 256k and serve it (a model change on the running
   engine). Then `GET /llm/upstream-logs`: the load line names `--shared-state-tokens 262144`
   and `--mtp-model`, and no `--kv-type`. `GET /llm/engine`'s GTT against the 91 GiB booked.
   One `POST /complete` with a short code prompt reports the decode rate.
5. Repeat 4 with Flash-Next Q8 engram: the load log carries `--ngram-table` and no error binding
   the table. Compare its answer on the same prompt with step 4's.
6. Resize Flash-Next to 512k from the Sheet while it serves, and confirm it loads (98 GiB booked).
   If it is refused for memory, 384k is the ceiling and the 512k choice comes out.
7. `GET /llm/slot-pin-leaks` stays at zero throughout; then switch back to Qwen4 q8e at 2M.

**Exit:** each of the four loads, passes the smoke and answers a chat turn; Flash-Next's measured
GTT is within 15% of its booking (else the overhead and cache figures move to the reading).

### G8 — Upstream's latest Gufo, compared on the box ✅ (2026-12-28)
The owner asked for upstream's latest Gufo, first as a second engine to compare with through the
debug token (PR 3048: one image, two programs, a build switch), and then, with the results in, for
the old one to go. `PIN` is upstream's main at `c887aed9`, 114 commits past v0.45.0, with the same
twelve patches ported. Going back is a revert of this change.

- **What the port changed.** Upstream moved the text scheduler from C++ to Rust, so 0010 and 0011
  carry their two request flags through its new lanes. It also folded the two frames of a video pair
  into one weight, so 0008 brings the second frame's weight back in its own kernel. The rest moved
  with their files.
- **Engine against engine**, same weights and settings, 85 W: decode averaged 110.7 tok/s against
  106.4 over four prompts and two rounds each (ahead by 5.6% and 2.5%); first token about 0.14 s
  against 0.15; four requests at once 185 tok/s against 187. 48 greedy answers were compared and all
  had the same final answer and token count. Tools, pictures and a video passed.
- **v3.5 against G2's weights** (G7's fifth choice), both on `q8_mix_fit` K/V: 105 of 128 each on
  generated questions with one right answer (program output, ordering puzzles, table totals, string
  edits, long lookups), seven right only for each, and 63 of 64 each on a further set. v3.5 used 12%
  fewer tokens on the 128 (110,788 against 125,780) at 109 tok/s. The gain Unsloth claims for coding
  agents was not measured.
- **The owner's box** serves `qwen4-35b-a3b-v35-gufo` from 2026-12-28. On 2026-12-30 it became the
  only Gufo model (owner: "reduce engines and models all to our current"): G2's build, the Q8
  weights and both Flash-Next builds are retired (`GUFO_ONLY_ENGINE_PLAN.md` §1), so the table above is the history of the choice.

### G9 — Upstream's main again, past v0.46.0, compared on the box ✅ (2027-01-01)
The owner asked on 2027-01-01 what upstream had done past our pin that was worth having, and then
for it to be built. Upstream's main at `69aac66a` is 74 commits past `c887aed9` (v0.46.0 and a
day). For Qwen4 on this box it brings:

- **Decode** (gufo #2701, on #2662's step reader): the routed experts of a K-quant file run in
  one launch, a side launch reads each decode step's weights ahead into the 32 MiB cache, and the
  launches behind it load nontemporally. Upstream's numbers on our exact file (UD-Q4_K_XL at
  `b068eecc`, F16 K/V, no power cap): tg256 70.9 → 78.7 tok/s, served with MTP 138.1 → 142.6. Ours
  run q8 K/V at 85 W, so the comparison below is what counts.
- **Host pressure** (#2756): below a reserve of max(CmaFree, 4 GiB) free, idle sessions, the page
  pool and the RAM cache give memory back, which is the case whenever ComfyUI, music or TTS load
  beside Gufo.
- **Fixes**: a freed session buffer no longer shares a huge page with a neighbor, whose remap
  could stop a GPU queue for good (#2725); live frontiers stay in the cache without a stable
  fallback checkpoint (#2757); idle connections outlive the clients' own keep-alive (#2728); a
  disk restore logs its checkpoint id (#2699).

Nothing upstream replaces one of our patches. Twelve of the thirteen applied with at most a
three-way merge; upstream moved the acquire log line into `LogAcquireResult`, so 0010 and 0011
pass their `sacrificial` and `keep_ram` fields to it. Upstream's docs now show the Q8 engram by a
symlink, but it edits the table file in place, so 0003 stays. The same nixpkgs and ROCm 10.1 as the
pin (`flake.lock` unchanged), so most of the second engine's closure is shared.

It was built the way G8's was (PR 3048's image, switch and marker file, brought back in PR 3362):
the image held `gufo` at `PIN` and `gufo-next` beside it, and the debug console's
`POST /api/debug/llm/engine` `{"engine": "gufo", "build": "next"}` switched through the usual
drain, load, smoke and rollback. While the image held both, an update that rebuilt the engine
compiled two, each under its own time limit.

**On the box** (2027-01-01, debug console, same model and settings, the Minecraft bot paused):
- **Decode** averaged 132.5 tok/s on the next build against 123.7 on the pinned one over the same
  six streamed prompts (+7%; two later runs on the pinned build at about 70 tok/s were left out as
  disturbed, the next build's matching runs held 128-138). First token about 0.15 s on both; four
  requests at once 193 against 189 tok/s.
- **Answers:** 20 greedy answers, the same text and token count on both.
- **A render beside a chat** (klein, 11-24 s) did not stall the new expert launch: decode fell to
  82 tok/s while it ran and was back at 133 the request after.
- **Smoke** (text, tool, picture) passed on a switch to each build. A video was not sent.
- **Two surprises.** The stored build choice from G8 (`next`) outlived #3076, so the first update
  with both builds started the next one before any smoke test; and that update ran the old
  `update-inner.sh` against the new `local-engine.sh`, which no longer had
  `local_engine_drop_next`, so it stopped at its last steps (the engine came back; a second update
  finished clean). The box still stores `next` as that choice, read by nothing now: a later
  comparison that brings the switch back must reset it first.

The owner then asked for it to be the only engine: `PIN` and the patches are now those built as
`gufo-next`, and the second build, its switch and its marker are removed again, as in G8. The next
build's disk tier (`prompt-next/`) is swept by every sync now, and the engine's start rewrites launch
lines that still name `gufo-next`, so the update that lands it needs neither step of the old script. Going back is a
revert of that change.

## 6. Risks

- **GPU compute queues.** gfx1151 has 8 compute queues across every process, `serve llm` keeps 3, and past the limit the firmware time-slices them even when idle (about 26 W more, Gufo's internal server notes). Today's engine is Vulkan; on ROCm it shares that budget with ComfyUI's ROCm processes. G0 records the queue budget with klein resident and G3 requires no `queue_budget_exceeded`.
- **At F16 the 2M pool crowds ComfyUI out.** About 89 GiB with a 16 GiB cache. That is the
  fallback if P4 fails G1's checks; the gufo pool then defaults to 1M, and the owner can choose 1.5M
  with a small cache or 2M without klein.
- **P4 is the riskiest patch.** It rewrites the attention kernels' reads, which is where speed
  and long-context quality live. If G1's P4 checks fail, the engine runs F16 with the pool sizes
  above, and nothing earlier depends on it. (G1 failed P4's agreement by a borderline margin;
  the owner was given that fallback to choose, and q8_0 stays meanwhile.) Carrying it costs a
  rebase of HIP kernels on every pin bump; it is offered upstream once the owner agrees.
- **1M most likely needs YaRN on Gufo**, at factor 4, which Gufo has not measured on any model.
  If the 1M needle fails, the context drops to what passes and the chat role's cap with it,
  which is an owner decision.
- **P2 is real engine work.** If it does not hold Gufo's quality bar, the fallback is P1 with a
  smaller per-session context or fewer sessions (G0 measures which shapes load), or images off (leaving `--mmproj` out; the projector's subfolder keeps Gufo from finding it on its own).
- **Cache lending is off with our GTT.** Checkpoints are copies, so the cache costs its full
  size. Raising the GTT is a host step the PWA cannot do; G0 reports it to the owner as a gap
  rather than working around it.
- **Pre-1.0 churn and carried patches.** Gufo ships often and may break flags in a minor
  release, and every pin bump rebases every patch. We pin a commit; the CI apply check, the
  render golden file and the switch's smoke test catch a break before the owner sees it.
- **ROCm on this box.** G0's `gufo diagnose` and the G6 soak are the checks, and the llama.cpp
  engine is one switch away.
- **Per-role slot pinning** goes away on this engine; it is a cache strategy that Gufo's own
  cache replaces.
- **Video input needs our patch.** Our llama.cpp engine serves Qwen4 short clips natively
  (`_qwen4` sets `supports_video`, a 13 s clip served on the box on 2026-12-16); stock Gufo's
  chat endpoint takes text and image parts only (`gufo:src/protocol/chat_request/src/content.rs`,
  read at the pin on 2026-12-19). The owner asked that day for a patch, and **patch 0008**
  adds an `input_video` part: `{"frames": [image URL, ...], "fps": 1}`, the video as its
  frames. Gufo decodes no container and needs no ffmpeg. It writes what llama.cpp's mtmd
  writes for Qwen's vision tower at our llama.cpp pin: before each two consecutive frames
  their time as text (`<0.5 seconds>`, the pair's midpoint), then the pair as one image whose
  patches hold the earlier frame in the first temporal slot and the later in the second (an
  image still fills both with itself, so image requests are unchanged). A part holds at most
  256 frames, and a pair must be one size.
  - *JBrain's side.* The gufo entries set `supports_video` and `video_as_frames`. Every
    native clip is already Motion-JPEG in Matroska, so the adapter reads the JPEGs out of the
    container (`llm/mkv_frames.py`, no decode, no ffmpeg run) and sends them as the part's
    frames at `slot_roles.VIDEO_FPS`. The charge is a clip's (`video_tokens_charge`, one
    image per pair), so `watch_video`, an attached clip and an ingested one take the paths
    they take on the Pooled engine. Nothing is switched on: the update builds the patch into
    the image.
  - *If the engine image is older than the patch* (an update whose Gufo build failed keeps
    the previous image), Gufo refuses the part with its old wording. The adapter then sends
    the same call once more with the first frame of each pair as a picture after the same
    time text (one picture per pair, so the call stays inside its charge), and records the
    refusal for that served model (`local_catalog.refuse_video`, in memory, for 15 minutes
    at a time, so an engine rebuilt from Ops is asked again without a restart). While it
    stands `supports_video` is false for it and the entries' `watches_stills` applies: `watch_video` sends the span as the clip's pictures (`HTML_VIDEO_PLAN.md` §5).
  - *Checked.* The parser's Rust and C++ tests, and Gufo's HIP-free `mem`, `qwen4exp` and
    runner tests, pass on the patched tree; `chat_request_test` now runs in the image build
    (`deploy/gufo/tests.nix`). *Not checked:* the encoder's HIP (`encoder.hip`,
    `device_input.hip`) compiles and runs only on the box. **Box check owed:** after an
    update, have Jerv watch a span of a video with visible motion on Gufo and on the Pooled
    engine and compare what each reports; `llm.video_refused` in the api log means the image
    did not take the patch.

- **A long list argument used to stream nothing until it closed.** Stock Gufo streams a native
  Qwen parameter only when its schema admits nothing but text
  (`gufo:src/serving/text/generation_parse/src/markup/qwen.rs`, read at the pin on
  2026-12-20). A `canvas` call keeps its page's markup in `ops`, an array, so the PWA's
  "Writing canvas" block sat at "1 chars" (the `{`) for the whole page, a minute or more,
  and then the call landed at once (owner 2026-12-20: "pauses when writing a tool at the
  first character"); `check_video` and `pad_edit` `edits` and `plan` `tasks` waited the same
  way. **Patch 0009** streams a parameter whose schema admits only arrays or only objects as
  the finished value will be spelled: whitespace dropped, strings re-escaped, and a number,
  literal or escape held until the byte after it, so the deltas only grow and add up to the
  final arguments. A byte it cannot place (a Python `True` the final parse rewrites) stops the
  prefix there. *Checked:* the parser's Rust tests (a canvas-shaped call fed a byte at a time
  and split at every byte) and the C++ corpus with the real Qwen scanner and grammar pass on
  the patched tree; the corpus's assembled arguments are unchanged and only where its deltas
  split moves, and the corpus now runs in the image build (`deploy/gufo/tests.nix`). *Not
  checked:* the llama.cpp engines, whose own Qwen parser this does not touch. **Box check
  owed:** after an update, a canvas card on Gufo should count its characters up as it writes.

## 7. Not in this plan

Flash-Next at Q8 weights (G7 says why), Gufo's other services (speech, image, embeddings, reranking), two machines
over USB4, text LoRA adapters, and K/V types below q8_0. Each is a later decision once
Qwen4 runs well here.
