# Builders beside helpers — one crew base, two kinds of sub-agent

> **Status:** Shipped 2026-12 · migrations 0332–0334 · **Waves:** B1✅ B2✅ B3✅ B4✅ B5✅ · **Superseded-by:** —

The owner asked on 2026-12-21: "Can helpers talk to each other? Can they pass artifacts?", then
"I think maybe we need helper sub agents and build sub agents, build get more capacity …
basically extending their base class … maybe a trade on features and capability", and, after the
design page (`mocks/builder-agents/`), "make a formalized plan". This is that plan. It builds on
`plans/JERV_HELPERS_PLAN.md` (H1, H2, C1, P1 shipped; H3 open) and keeps its paradigm: jerv is
the lead and the one voice, children are bounded leaves beside it.

Paths below are relative to `docs/`; code paths are relative to `backend/src/jbrain/`.

## 1. Where we are

A helper is a `research` child in jerv's crew (`agent/crew.py`, `agent/spawn.py`,
`agent/tree.py`):

| | Today's helper |
|---|---|
| Tools | `RESEARCH_TOOLS`: web, news, science and portal search, `calculate`, `run_python` (no pad), clock |
| Crew tools | `ask_jerv` (3 a turn), `report_progress` (4, also the crew board), `tell_helper` (6) |
| Notes | one line, at most 600 characters (`crew.NOTE_MAX`), framed as data |
| Output | a summary and sources, read once by `wait_subagents` |
| Caps | 3 running (`MAX_PARALLEL`), 12 a turn, 42 / 77 / 112 steps by effort, 30 min, 2.4M tokens, one turn |
| Never | `NEVER_HELPER_TOOLS` (`plan`, `update_task`, `ask_owner`, `spawn_subagent`, jerv's crew tools); no location, memory or notes |

So helpers talk, but nothing bigger than 600 characters moves between them, and nothing they
make outlives their summary. A table, an extract or a draft page has to be squeezed into text
and retyped by whoever uses it.

Already built, and reused rather than reinvented:

- **The pad** (`agent/padtools.py`, `models/pad.py`, `chat_pad_files` / `chat_pad_versions`):
  named, versioned text files per chat, edited by find-and-replace, handed to any tool as
  `pad:<name>` (`with_pad_refs`), and read and written by `run_python` with `pad: true`. Gated by
  `has_pad(ctx)` (the persona holds `pad_read`) and keyed by `chat_of(ctx)` (the turn's own
  session). No child holds it today.
- **The Artifacts shelf**: Final / Source / draft roles, `name_artifact`, `find_artifacts`, the
  fold in `agent/artifact_labels.py`.
- **The persona profile, the parent⊆child clamp and `NEVER_HELPER_TOOLS`**: already a base class
  in all but name, spread over three files.

## 2. Prior work

The design page holds the full survey. What it changed in this plan:

| Harness | Finding | Taken here |
|---|---|---|
| Anthropic research system | "Subagents call tools to store their work in external systems, then pass lightweight references back to the coordinator" (section "Subagent output to a filesystem to minimize the 'game of telephone'"); the lead waiting on every child is named as a bottleneck. | Pass references, not text: the desk (§4.2). We already run children asynchronously. |
| OpenAI Codex | Built-in `explorer` ("read-heavy") and `worker` ("execution-focused") roles, one inherited sandbox, a cap on concurrent threads. | Two named roles, one sandbox ceiling, one cap. Ours differ by tools and caps too, because a small local model chooses tools worse from a longer list. |
| Claude Code | A subagent is a tools allowlist, an optional model and a turn cap; writers can get their own worktree. | A role is a tool ceiling, step cap and budget, declared once (§4.1). |
| Cognition, "Don't Build Multi-Agents" | Parallel writers make conflicting decisions. | One writer per file (§4.2); builders few; jerv writes the answer. |
| Devin (managed Devins) | Coordinator scopes, monitors, resolves conflicts and compiles; children can be messaged and stopped. | Unchanged: jerv's crew tools already do this. |
| Manus Wide Research | Every child a full general instance, up to 100. | Rejected: full capability on every child costs tool choice and widens the blast radius. |
| Google ADK | An artifact service (save / load, versioned, session-scoped) beside session state. | Our pad already is one. |

Rejected paradigms: handoffs or a swarm (OpenAI Agents SDK, LangGraph) hand the conversation to
another agent, which breaks "jerv is the one voice" and the rule that approvals come back
through jerv; a free group chat (AutoGen, MetaGPT) is costly and drifts on a small model.

Sources: [Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system) ·
[Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents) ·
[Devin](https://cognition.com/blog/devin-can-now-manage-devins) ·
[Cognition summary](https://jxnl.co/writing/2025/09/11/why-cognition-does-not-use-multi-agent-systems/) ·
[Manus](https://venturebeat.com/ai/youve-heard-of-ai-deep-research-tools-now-manus-is-launching-wide-research-that-spins-up-100-agents-to-scour-the-web-for-you) ·
[ADK artifacts](https://adk.dev/artifacts/)

## 3. Decisions (owner defaults, 2026-12-21)

The owner picked the full builder on the design page's card (2026-12-21, "Full builder with
renders"). The other calls take the page's recommended option, which the owner took by asking for
this plan; each is a default the owner can still change before its wave lands.

| | |
|---|---|
| Paradigm | Kept: lead plus bounded leaves, async, steered. What changes is how results move (by reference). |
| Kinds | Two roles of one `CrewRole` class: **helper** (finds things out) and **builder** (makes things). The builder is the helper role extended. |
| Builder reach | **Full** (owner's pick). B2 ships the lean core: the desk, `canvas`, `write_document`, `save_file`, `fetch_image`, `image_search`, `view_images` / `analyze_image`, `ocr`, `read_artifact`, `find_artifacts`, a draft-only `name_artifact`, `run_python` on desk files. B4 adds the render tools (`generate_image`, `edit_image`, `generate_music`, `make_loop`, `edit_music`, `video_assets`, `check_video`, `make_video`, `video_status`) through one turn-wide render queue. |
| Capacity | Builders are wider and fewer: steps 112 / 160 / 220, 45 min, 4.8M token ceiling with a 400k admission floor; at most **2 running** (of the same 3 streams) and **4 a turn** (of the 12). |
| Desk for helpers | **Yes**: read the desk's current files and stash up to 4 text files of 64 KB each. |
| Drafts on the shelf | **Yes**: a builder's artifacts show on the chat's shelf while it works, marked by builder and Draft; Final stays jerv's. |
| Lifetime | One turn, as for helpers. The desk itself stays with the chat. A build longer than a turn is a plan step. |
| Where parallel | Unchanged (`spawn.streams_together`): Gufo and cloud routes; elsewhere a fan blocks. |
| Out of scope | Code projects (the Coder session owns those) and children that outlive the turn. |

## 4. Design

### 4.1 `CrewRole`, the base class

One frozen dataclass in `agent/crew.py` holds what is today spread over `agents.py`, `tree.py`
and `NEVER_HELPER_TOOLS`. The builder is made by extending the helper:

```python
@dataclass(frozen=True)
class CrewRole:
    name: str                       # "helper" | "builder"
    persona: str                    # the agent profile it runs
    tools: frozenset[str]           # the exact allowlist, before the parent⊆child clamp
    crew_tools: frozenset[str]      # added after the clamp, only with a crew
    steps_by_effort: Mapping[str, int]
    default_steps: int              # an unknown or missing effort
    wall_clock_s: float
    max_cost_tokens: int
    min_budget: int                 # admission floor out of the tree budget
    desk: DeskAccess                # STASH | BUILD
    max_running: int                # of the crew's MAX_PARALLEL
    max_per_turn: int               # of MAX_TOTAL_AGENTS_PER_TREE

    def extend(self, **changes: Any) -> "CrewRole":
        return dataclasses.replace(self, **changes)


HELPER = CrewRole(name="helper", persona="research",
                  tools=RESEARCH_TOOLS | {"pad_read", "pad_write"}, default_steps=42, ...)
BUILDER = HELPER.extend(name="builder", persona="builder", tools=HELPER.tools | BUILD_TOOLS,
                        desk=DeskAccess.BUILD, steps_by_effort={"medium": 160, "high": 220},
                        default_steps=112, wall_clock_s=2700.0, max_cost_tokens=4_800_000,
                        min_budget=400_000, max_running=2, max_per_turn=4)
ROLES = {r.name: r for r in (HELPER, BUILDER)}
```

- **Each role is an exact allowlist.** `BUILD_TOOLS` names every tool the builder adds (§4.4),
  and a test pins each role's effective tool set exactly, so a tool added to `JERV_TOOLS` or to
  `BUILD_TOOLS` reaches a child only through a reviewed change. A second test asserts
  `BUILD_TOOLS` holds no on-request tool (`toolregistry.ON_REQUEST`).
- **`NEVER_CREW_TOOLS` is the backstop.** `NEVER_HELPER_TOOLS` becomes `NEVER_CREW_TOOLS`,
  stripped from every role after the clamp, listed out by name in groups (§6.3), never a
  pattern.
- `SUBAGENT_PERSONAS` becomes `{r.persona for r in ROLES.values()}`, still validated before
  `agent_for` (an unknown persona must never fall back to the KB-capable curator).
- **`spawn_subagent` v10:** each task gains `role` (`"helper"` by default, so every brief, saved
  task and eval written so far means the same). Admission checks, in order: the role exists;
  the role's `max_per_turn`; the tree's agent cap; the budget floor (`min_budget`).
- **The turn's limits live on `TreeState`, not the crew.** `max_per_turn`, the per-role budget
  floor (`can_admit_budget` sums each admitted child's role floor instead of one
  `MIN_VIABLE_CHILD_BUDGET`), the per-role semaphores, the `handover` grant set (§4.3) and, in B4,
  the render queue and its counts are all held by the turn's `TreeState`. Both spawn paths take
  them there: the crew beside jerv and the blocking fan (`spawn._execute_fan`, used where helpers
  can't run beside jerv, which has its own parallel semaphore and no crew), and jerv's own renders
  take the same queue.
- **Two semaphores, role first.** A child takes its role's semaphore (`max_running`) before the
  path's shared one, so a third builder waits without holding a stream and a helper can always
  start. Tests run three builders and one helper on each path and check the helper starts at
  once, at most two builders run, and (B4) one render runs at a time.
- `tree.py`'s per-child constants become the helper role's values; nothing reads them directly
  once B1 lands. `child_steps_for`'s fallback is the role's `default_steps`.

### 4.2 The desk

The desk is the crew's shared scratch space: a `desk/` namespace in the **root chat's** pad,
not a new store.

**Where it lives and who sees it.**

- `ToolContext` gains `crew_chat_id` (set by `spawn` from the parent's `agent_session_id`). It is
  read in one place only, `chat_of(ctx)` for the pad, so a child's desk is the root chat's pad
  while everything else a child reads (uploads, labels, artifacts) stays keyed on its own session
  (§4.3).
- **The boundary is in `PadRepo`, not the prompt and not RLS.** `chat_pad_files` is owner-only
  with no domain, and children run as the owner, so Postgres alone would show a child the whole
  pad. Every `PadRepo` method therefore takes a required `PadScope` (`ALL` for jerv, `DESK` for a
  child, built from `ctx`), so a new caller cannot forget it. Under `DESK` every name must start
  `desk/`. That covers the pad tools, `pad:` and `desk:` references, `run_python` loading and
  saving, versions and diffs.
- **A child reads old versions only of what it wrote itself.** `chat_pad_versions` gains
  `author` too (set from `ctx`), and a child may read `@N`, history or diff only of versions it
  wrote. Of anything else, including a file handed to it or one of its own that jerv edited, it
  sees only the current text, so a detail jerv put in and took out can't be read back.
  `desk_share` copies the text without its history; taking something off the desk means
  `pad_delete`, and the prompt says so.

**Names and references.**

- The pad's `NAME` pattern gains the one optional `desk/` prefix, and `desk` joins the reserved
  names. The `pysandbox` sidecar (`deploy/pysandbox/server.py` `PAD_NAME`) refuses any name with
  `/` and returns files from one flat folder. B1 keeps the sidecar flat: the api encodes a desk
  name as a flat reserved form on the way in and decodes it on the way back, so no folder (and no
  folder a snippet could swap for a link) exists in the sandbox. The sidecar's name rule learns
  the encoded form, and the owner gets the new sandbox image through Ops → Update.
- `desk:<name>` in a tool argument is the same swap `pad:desk/<name>` makes (`with_pad_refs`).
  Two kinds of argument are exempt:
  - **Crew notes, briefs and desk tools pass the name, not the file.** `tell_helper`,
    `report_progress`, `ask_jerv`, `desk_share` and `desk_handoff` are in the pad tools'
    `_NAMES_A_FILE` exemption, so a reference in them is never swapped for a file's text.
    `spawn_subagent` and `message_helper` (`_TO_A_HELPER`) refuse a `pad:` reference, and with
    the desk let a `desk:` one through as its name: the receiving child reads it with
    `pad_read`, where it is framed as data. File text never becomes a brief or a message.
  - **Egress tools take no reference, by default, for every agent.** `padtools.TAKES_REFS`
    names the tools that may take one (a code set rather than a spec flag, so no tool's digest
    moves). `with_pad_refs` swaps a reference, at any depth of the arguments, only for a tool in
    it, and refuses one anywhere else. The tools that build from files on the box (`canvas`,
    `write_document`, `check_video`, `make_video`, `run_python`, `pad_write`, `save_report` and
    the rest, pinned by an exact-set test) are in it; every tool that reaches the network (`web_fetch`,
    `web_search`, `news`, `science_search`, `image_search`, `portal_search`, `public_records`,
    `grokipedia`, `save_file`, `fetch_image`, `browse`, `grab_frame`, `analyze_video`,
    `transcribe`, `watch_video`, `analyze_stream` and any new one) does not. So no file's text is
    sent off the box by reference, and a new egress tool is covered without anyone remembering
    to list it. A test asserts no tool in the set takes a `url` or `query` argument.
- **jerv's crew-facing tools name desk files only.** In `spawn_subagent` briefs and
  `message_helper`, a `pad:` reference to a non-desk name is refused. Otherwise a child could
  read jerv's private file by the name it was given; that is what `desk_share` is for.
- `wait_subagents` v3 lists each finished child's desk files (name, size, version, author).

**Ownership.**

- `chat_pad_files` gains `author` (`jerv`, or `helper:<child id>` / `builder:<child id>`), set
  from `ctx` on create and never from a tool argument.
- A child may change or delete only a file it authored. Another member's edit is refused with
  "ask its owner with tell_helper". jerv may edit any desk file and hand one to a child with
  `desk_handoff`, a new jerv crew tool that changes `author`.
- `run_python`'s save path obeys the same rules for a child: names outside `desk/` and files it
  did not write are refused, and a helper's stash limits apply there too.

**Budgets.**

- The desk has its own budgets, apart from jerv's pad (24 files, 8 MB): 16 files, 4 MB, and its
  own version history of 8 MB. Desk writes never trim jerv's non-desk history, so jerv's
  overwrites stay restorable however busy the crew is.
- A helper (`DeskAccess.STASH`) writes at most 4 files of 64 KB, whole-file writes and appends
  only. A builder (`DeskAccess.BUILD`) writes, edits and deletes its own files within the desk's
  budgets.

**Framing and visibility.**

- Every path that puts a child's words in jerv's context frames the whole thing as crew-made
  data, never instructions, as summaries are: file bodies, and the listings around them
  (`pad_read`'s file list, the `wait_subagents` listing), since names are chosen by a child too.
  A reference swapped into a tool argument is not framed (it is the argument, not context), the
  same as `pad:` today.
- Putting something on the desk is publishing it to the crew. So every jerv write to `desk/`,
  on any path (`desk_share`, `pad_write`, `pad_edit`, a `run_python` save, the
  `content="pad:x"` copy), shows as its own step in the transcript and is marked *shared by
  jerv* on the desk sheet, where the owner can see it.
- The desk stays with the chat, so a later turn can say "use the table from before". The
  Artifacts panel's pad list shows desk files under their own heading with their author.

### 4.3 What a builder makes, and what it may read

- **Provenance.** A builder's artifacts (a `canvas` page or figure, a `write_document` doc, a
  `save_file` file, and in B4 its renders) stay stamped to its own session, so provenance is
  free.
- **The shelf widens for jerv and the owner, never for a child.** The shelf fold
  (`agent/artifact_labels.py`, the panel's `fromView`) adds the chat's direct children
  (`parent_session_id = chat`, one level deep), read under the root chat's own read context, and
  marks each with its label. jerv's `name_artifact` and `find_artifacts` reach them the same way.
  A test checks that another chat's children never fold in.
- **Labels.** A label on a child's artifact is stored under the root chat's session, so Final
  and Source work from the panel and from jerv alike. A builder's `name_artifact` may set a name
  and note, never a role: **Final and Source stay jerv's**, set when jerv uses the piece.
- **A child's reads by id are crew-scoped.** Today an image, track or video id resolves across
  the owner's whole library (owner-only RLS, `get_by_prefix`), which is right for jerv and wrong
  for a web-steered child holding egress. For a child, every by-id read resolves only to:
  - **crew-made rows:** made by any child session of this chat (`parent_session_id = chat`), in
    this turn or an earlier one, so "use the table from before" works. jerv's own renders in the
    root chat are not crew-made. `generated_videos` already carries `agent_session_id`;
    `generated_images` and `generated_music` do not, so B2 adds a nullable `agent_session_id` to
    both (set by the render tools; an older row with none is never crew-made), with a migration
    and a case in each table's RLS isolation test. Canvas scenes and saved files resolve through
    their chat's artifact rows, which are session-keyed already;
  - **handed-over items:** what jerv grants with the structured `handover` argument (a list of
    artifact keys) on a `spawn_subagent` task or a `message_helper` call. Grants are recorded in
    the turn's crew grant set, which every by-id resolver consults, and never parsed out of a
    brief's text. The grant set lives on the turn's `TreeState` (§4.1), so a blocking fan's
    `handover` works too.

  This covers every by-id resolver a child holds: `view_images`, `analyze_image`, `ocr`, every
  image id `canvas` takes (inlined `jbrain-image:` ids and a photo figure's base image),
  `run_python`'s `artifacts` (`sandbox_inputs.py`) and `audio` (`pythontools.music_audio`),
  `name_artifact` (`artifact_labels.artifact_finder`), `find_artifacts`, `read_artifact`, and in
  B4 `video_assets` (its picture, clip, track and attachment ids), `edit_image` (its source and
  reference ids), `edit_music` and `make_loop` (`source_music_id`). An upload of the owner's (an attachment in
  the root chat) reaches a child only by hand-over, under the same rule as `desk_share`.
  `edit_image`, `edit_music` and `make_loop` take a crew-made source or one jerv handed over;
  what a builder makes from a handed-over library song is a chat-only version (`in_library`
  false), and a remix's split caches that song's stems on its row, as jerv's own does. Tests
  cover each resolver.
- **`desk_handoff` is about desk files only:** it moves a desk file's `author` to a child. Library
  items are granted by `handover`, never by `desk_handoff`.

### 4.4 The builder's tools

`BUILD_TOOLS`, added to the helper's allowlist:

- **B2:** `canvas`, `write_document`, `save_file`, `fetch_image`, `image_search`, `view_images`,
  `analyze_image`, `ocr`, `read_artifact`, `find_artifacts`, `name_artifact` (draft only), and
  the rest of the pad tools (`pad_edit`, `pad_delete`) on the desk.
- **B4:** `generate_image`, `edit_image`, `generate_music`, `make_loop`, `edit_music`,
  `video_assets`, `check_video`, `make_video`, `video_status`.

Every by-id read among them follows §4.3 (crew-made and handed-over items only).
Everything else jerv holds stays jerv's (§6.3).

### 4.5 When jerv starts a builder

B1's jerv prompts state the reference rule (`agent-jerv-v107`) and the desk (`v108`); B2's
(`agent-jerv-v109`) adds one paragraph to P1's decide-start-work-finish
rhythm, and a new `builder.prompt` (`agent-builder-v1`) teaches the builder its desk, its files
and its hand-back:

- A builder for a **making** part that is big and separable: a page or document built from what
  helpers find, a table of many rows, a figure set, a script whose output is the product, and in
  B4 a set of pictures, a track or a video.
- Never for one figure, one document jerv could write in a step, or a lookup.
- The usual shape: helpers stash, one builder reads the stash and builds, jerv steers and writes
  the answer around the builder's draft.
- A builder's brief says what to make, its format and file name, which desk files and handed-over
  items to use, and when it is done. It never carries the owner's private details (P1's rule),
  and the desk is held to the same rule.
- A builder's summary is short and names its files; the files are the result.

`agent-research-v23` teaches helpers to stash bulky findings (a table, an extract, a source list)
and send the reference instead of the text.

**Tool versions that change:** `spawn_subagent` v10, `wait_subagents` v3, `pad_read`,
`pad_write`, `pad_edit`, `pad_delete`, `run_python`, `name_artifact`, `find_artifacts`, and the
search and fetch tools whose arguments refuse references, each bumped in the wave that changes
its description.

### 4.6 Runs on

The same slot and route rules as helpers. Builders take one of the three streams and never add
a fourth. Their work is output-heavy (a 20 KB page is about 5k tokens, roughly 100 s at Gufo's
~52 tok/s per stream with four streams), which is why fewer of them run at once.

## 5. Waves

**B1 — the base and the desk.** No change in what a helper can reach beyond the desk. Built
so far (B1a): `agent/crewroles.py` (`CrewRole`, `HELPER`, `NEVER_CREW_TOOLS`, the exact-set
tests), the reference rules (`TAKES_REFS`; a brief or message that is a reference is refused
until the desk gives helpers files to open, and crew notes pass one as written) and
`agent-jerv-v107`. B1b, the desk's backend: `PadScope` on every `PadRepo` method,
migration 0332 (`author`, the `desk/` name), helpers' `pad_read` and stash-limited `pad_write`
(`crewroles.DESK_TOOLS`, only with a crew), `desk_share`, `desk_handoff`, `wait_subagents` v3,
the sidecar's `desk~` names, framed reads, `agent-jerv-v108` and `agent-research-v23`. The
root chat reaches a helper on its `HelperLink.chat`, not a new `ToolContext` field. B1c, the
PWA: the lanes' Desk pill and sheet, and the Artifacts panel's Desk heading. B1 is done; next is
B2. `spawn` reading `min_budget`, `max_running` and `max_per_turn` from
the role moves to B2, with the role-first semaphores that need it.

- `CrewRole`, `HELPER`, `ROLES`, `NEVER_CREW_TOOLS`, the exact-set tests; `tree.py`'s per-child
  constants read from the role. A refactor test pins every helper cap to its value before B1.
- The desk (§4.2): `ToolContext.crew_chat_id`, `PadScope` on every `PadRepo` method, the `desk/`
  prefix and reserved name, the `pysandbox` flat encoding, `author` on `chat_pad_files` and
  `chat_pad_versions` with own-versions-only reads, one writer per file on every write path, the desk's own
  budgets, framed listings, and the reference rules (crew notes pass names, `TAKES_REFS` named
  and pinned, jerv's crew-facing tools pass desk names only).
- `agent-jerv-v107` lands in B1 for the reference rule (the prompt says any tool takes `pad:`,
  which B1 makes untrue for egress tools), `agent-jerv-v108` for the desk; B2's prompt change
  becomes v109.
- `author` is a column on two existing owner-only tables, so no new table and no new policy. B1
  adds a desk case to the table's RLS isolation test, and handler tests for every path in §6.1.
- Helpers gain `pad_read` and a stash-limited `pad_write` (`DeskAccess.STASH`).
- jerv's crew tools gain `desk_share` and `desk_handoff`; `wait_subagents` v3 lists desk files.
- `agent-research-v23`.
- PWA: a **Desk** button on the crew header and the desk sheet (mock 2, with *shared by jerv*
  marks), and desk files under their own heading in the Artifacts panel's pad list.

**B2 — the builder.** Split in two so the role ships before the by-id reads are crew-scoped:

- **B2a ✅** — the `builder` persona (engine-only, so no owner opens a builder chat; migration
  0333 admits it to the agent CHECKs), `builder.prompt` v1, the `BUILDER` role and its caps,
  per-role admission (`max_per_turn`, `min_budget` summed over the fan) and the role-first
  semaphores on `TreeState`, `spawn_subagent` v10 `role`, `agent-jerv-v110`, a builder's desk
  scope (`models/pad.builder_scope`: the desk's budgets, edits its own files and deletes one
  only if no one else wrote a version of it), builders refused where the fan would block (a
  blocking child has no desk), `/chat` refusing a builder's session, and
  8 `builders_*` eval cases. Until B2b a child's `canvas` takes no picture by id (a photo, a
  background or a `jbrain-image:` in markup), and the by-id read tools are not a builder's.
- **B2b-1 ✅** — a child's picture reads are crew-scoped (`chat_images.crew_reach`,
  `GeneratedImageRepo.get_in_crew`): `canvas` (photo source, photo background, `jbrain-image:`
  in markup), `view_images` and `analyze_image` resolve only a picture a child session of the
  chat stored or one jerv granted with a task's `handover` (`img:<id>`, `att:<id>`; turn-wide on
  `TreeState.handover`, listed at the end of the child's brief), and an owner's upload only by
  hand-over. Migration 0334 adds `agent_session_id` to `generated_images` and
  `generated_music`; canvas shows, `fetch_image` and `save_file` stamp it. The builder gains
  `view_images` and `analyze_image`; a child's `run_python` loads no `artifacts` or `audio` by
  id until B2b-2 scopes them. `spawn_subagent` v11, `agent-jerv-v111`,
  `agent-builder-v2`.
- **B2b-2 ✅** — the shelf folds in the chat's children: `artifact_labels.load_crew` reads the
  chat's helper and builder sessions (newest 24) and `crew_artifacts` adds what they made after
  the chat's own items (no member's uploads, no plan tie), each `by` its member, so jerv's
  `find_artifacts` and `name_artifact` reach it at depth 0 (the crew's listed after the chat's
  own, their titles framed as data), its labels are stored under the root chat, and the per-turn
  label block names a labelled crew item by title and maker. `GET /api/sessions/{id}/crew` gives
  the panel the members' turns (read again when a turn settles), and a crew tile is tagged
  "by <member>".
- **B2b-3 ✅** — a builder holds `find_artifacts` and `name_artifact`: its catalog is the root
  chat's shelf held to its crew's reach (what the crew made, and of the chat's own only what jerv
  handed it, with only the labels on those and no link to a final out of reach), its labels are
  stored under the root chat, it names and notes only what the crew made and never marks Final or
  Source, and a render of this turn is looked up only within
  the crew (`artifact_labels.crew_artifact_finder`). `message_helper` v2 takes a `handover` for a
  running builder (turn-wide on `TreeState.handover`, granted once the message is sent). A child's
  `run_python` `artifacts` loads a crew or handed-over picture and a handed-over upload by its
  full key from jerv's chat (`sandbox_inputs`); tracks, videos, narration and `audio` stay
  refused for a child until B4 makes them a crew's. `ocr` stays jerv's (it reads only an upload
  in the caller's own session) and `read_artifact` is the web-page cache, not the shelf.
  `agent-jerv-v112`, `agent-builder-v3`.


- The `builder` persona (`agents.py`, B2's `BUILD_TOOLS`), `builder.prompt`, the `BUILDER` role
  and its caps, the role-first semaphores and admission order of §4.1.
- `spawn_subagent` v10 `role`; the shelf fold and jerv's artifact tools reach the chat's
  children, labels stored under the root chat, and a builder's `name_artifact` cannot set a role
  (§4.3).
- Crew-scoped by-id reads for every child and the structured `handover` grants (§4.3), with a
  test per resolver; `agent_session_id` on `generated_images` and `generated_music` (one
  migration, RLS isolation cases).
- `agent-jerv-v109`.
- About 12 `builders_*` cases in `evals/tool_selection_cases/jerv.json` (should start a builder;
  should use helpers only; should do it alone), run by `POST /api/debug/tool-eval`, plus a case
  where a helper asks jerv for the owner's details to put on the desk.

**B3 — the PWA, two kinds.** Lanes carry a role mark (helper violet, builder amber with a
square badge) and a builder's lane names the file it is on (mock 1). A builder's chat shows its
files as cards as it makes them (mock 3). Shelf tiles wear *by <label>* and Draft, with a Crew
filter chip (mock 4). The settled roster lists a builder's files (mock 5). DESIGN.md "Sub-agent
spawning surfaces" gains the builder.

- **B3a ✅** — the lanes' role marks, a builder's desk file on its lane (the child's pad and
  making tools now carry their file name or title as the step's preview, `spawn._TOOL_ARG_KEY`)
  and its bar against its own 112 steps; the settled roster's amber builder tag and each
  member's desk files (`subagent_synthesis` children gain `desk`); the shelf's *by <member> ·
  draft* tag and ▣ Crew chip.
- **B3b ✅** — a working builder's chat shows its cards as it makes them (mock 3): the loop
  reports each step's card (`AgentLoop.run(on_view=)`) and the spawn sends a builder's on that
  step's `subagent_tool` event (`view`, up to 32 KB serialized), which the PWA keeps on the
  child's trace and draws in step order after its words (a code run stays on its step row).
  Live only: the stored turn keeps the step without it, so a reload mid-run shows only later
  cards, and the child's own transcript holds every card once it settles.

**B4 — renders through one queue (the owner's pick of the full builder).** B4's `BUILD_TOOLS`
(§4.4) join the builder, each render going through one turn-wide render queue held by `TreeState` (§4.1),
jerv's own renders included, so two renders never race the GPU or each other's refusal:

- One render at a time per turn, in order of request. A queued call reports its place and waits
  (cancelled with its child, and by Stop). The queue sits in front of the shared render core, so
  refuse-not-evict is unchanged: a render that won't fit beside the language model still comes
  back as a refusal, never an eviction.
- A builder may not take the *unload the language model and render* path; that stays an owner's
  choice on the Music or Images screen. (No agent tool has that path today; B4 keeps it so.)
- Caps: 8 renders a builder a turn and 12 across the crew a turn, with a `make_video` counted as
  3. Renders show in a builder's stats, so `check_helpers` shows jerv where the GPU minutes went.
- What a builder renders lands on the shelf as a draft by that builder (§4.3). `video_assets`
  gathers only crew-made and handed-over items (§4.3).
- The eval gains render cases (a music-video brief, an image set with a cast line).
- PWA: a builder's lane shows *rendering* or *queued 2nd* while it waits on the queue.

B4 lands in three parts:

- **B4a ✅ — the queue, the caps, pictures and music.** `agent/renderqueue.py`: every render
  tool takes the turn's one slot (`TreeState.render_lock`) after `admit_render` counts it
  against the caps (`TreeState.renders_by`, `crew_renders`; a refusal costs nothing, a render
  that fails later still spent its place); a waiting call says *Queued 2nd for a render* on its
  live line, and a cancelled one leaves the line. `generate_image`, `edit_image` and
  `generate_music` join `BUILD_TOOLS`; jerv's `edit_music` re-renders and `make_loop` renders
  queue too (and, from B4b, a stem remix). A render that never ran
  (cancelled in line, or refused by the render core) hands its place in the caps back. An
  owner-filed song wins over a newer chat track of the same name, so a builder's title cannot
  shadow it.
  The render core stamps each picture and track with the asking session
  (`agent_session_id` through `generate`, `edit` and `music`), so a builder's render is its
  crew's on the shelf; `edit_image` resolves its sources within the crew's reach; a builder's
  stats line counts its renders (`agent-jerv-v113`, `agent-builder-v4`).
- **B4b ✅ — remixes and loops.** `edit_music` and `make_loop` join `BUILD_TOOLS`. A builder
  names its source track by id alone, within its crew's reach
  (`GeneratedMusicRepo.get_in_crew`: a track a child session of the chat stored, or one jerv
  handed over as `music:<id>`, which `handover` now takes); a name, which would reach the
  owner's library, reads as a miss. A stem remix takes the render slot and a cap place too
  (the split runs on the same GPU), and a mix or loop is stamped with the asking session, so
  it is its crew's. A child's `run_python` `artifacts`, `find_artifacts` and `name_artifact`
  reach the crew's tracks the same way (`spawn_subagent` v12, `message_helper` v3,
  `agent-jerv-v114`, `agent-builder-v5`).
- **B4c ✅ — video, the lane, the eval.** `video_assets`, `check_video`, `make_video`,
  `video_status` and `wait` join `BUILD_TOOLS`. A builder's video is its own session's
  (manifest, drafts, render, as a chat's are); `video_assets` gathers a picture, track or clip
  only within the crew's reach (an upload by hand-over, read in jerv's chat), with no hint that
  names what an out-of-reach id is; a recipe page lands on the desk (`desk/recipe-*.html`);
  `make_video` counts 3 against the caps (handed back if the start fails) but takes no slot,
  since it renders on the video sidecar's own queue and returns as it starts, and the owner is
  not notified of a builder's video. jerv's `video_status` and `watch_video` find a video its
  builders made as the chat's (`find_chat_video(crew=True)`). A builder's running tool reports
  to its lane (`AgentLoop.run(on_activity=)`, `SubagentProgressEvent.activity`: its place in the
  queue, a sampler's progress in tens of percent, a tool's words), cleared at the step's end.
  The eval gains a music-video brief, an image set with a cast line, and a one-picture case
  that must not spawn (`agent-jerv-v115`, `agent-builder-v6`).

**B5 — measured on the box.** Folds into `JERV_HELPERS_PLAN` H3: a helper-plus-builder turn's
wall clock against serial, real desk sizes, how often jerv picks the right kind (the eval), the
render queue's waits, and whether builders' longer runs press the Gufo pool.

**B5 ✅ — measured on the box, 2026-12-22** (Qwen4-35B-A3B on Gufo, through the debug console's
`/tool-eval` and `/agent/turn`; no turn cast, messaged or played anything):

- **The eval:** 55 of 70 first picks right over 14 cases × 5. Helpers and page builders hold:
  `builders_big_table` 5/5, `builders_guide_from_sources` 4/5, the no-builder cases (one figure,
  one chart, a short document, a lookup, a serial page, one picture) all 5/5. Two misses read
  the same way: `builders_music_video` 0/5 and `builders_image_set_to_cast` 0/5 open with a
  lookup or the first render (`generate_image`, `generation_models`, `web_search`), and
  `builders_research_then_page` is 2/5, losing to `plan` (2) and a lookup (1).
- **A picture set alone:** jerv painted four posters and their gallery page itself in 161 s
  (one generate, three edits, one canvas). Renders run one at a time on the box, so a builder
  buys that turn context, not time, which is why the render-set misses are left for H3 to
  weigh rather than prompted harder.
- **Helpers then a builder** (four e-bikes, two helpers, one builder page): 292 s for the turn.
  Helpers 117 s and 161 s side by side, jerv's scoring and desk hand-over 27 s, the builder 82 s
  (7 steps). Serial, the same work is about 390 s, so the fan saved about a quarter.
- **A builder rendering beside a helper** (three cabin pictures and their gallery while a
  helper found three cabins): 344 s. The builder took 241 s for 22 steps: its first render
  66 s, each edit about 25 s, the rest pages and checks; the helper 219 s for 42 steps. One
  builder met no queue wait, and three models side by side on Gufo held its decode speed.
- **Found:** jerv's `canvas` of the builder's page ran past the height cap once and was redone
  as one card. The tool eval's probes listed on Box vitals as "assistant turn", seventy in a row
  reading as one stuck turn; they now list as "Tool eval" with the case as the purpose.

## 6. Security

The child sandbox holds unchanged: the persona ceiling, the parent⊆child clamp, depth 1, the
tree's agent and token caps, `no_memory`, no location, no notes, and approvals only through jerv.
Each wave's review includes the security-only agent (`reference/PROCESS.md` "Review").

What enforces the new boundaries is the application, not Postgres. The pad and the artifact
tables are owner-only and children run as the owner, so RLS cannot tell a child from jerv. The
boundaries below live in `PadRepo`'s required scope and in each tool's by-id resolver, each with
handler tests. What is new:

1. **The desk and jerv's pad as exfiltration paths.** A page-steered child that could read
   jerv's pad could send the owner's context out with `web_fetch`. Held by:
   - `PadScope.DESK` on every pad path a child has (tools, references, `run_python` both ways,
     versions, diffs);
   - old versions readable only by the child that wrote them, and `desk_share` without history;
   - no non-desk `pad:` reference in jerv's briefs, messages or hand-overs;
   - no reference in any argument of a tool outside `TAKES_REFS`, for every agent;
   - every share visible in the transcript and on the desk sheet.
2. **Owner data by id.** A child's by-id reads resolve only to crew-made and handed-over items
   (§4.3), so an id seen on a page or in a file reaches nothing else in the owner's library. The
   owner's uploads and jerv's own renders reach a child only by jerv's structured `handover`.
3. **Tools that reach outside the chat.** Each role is an exact allowlist pinned by a test.
   `NEVER_CREW_TOOLS` is the backstop, listed by name in groups:
   - *Approvals and orchestration:* `plan`, `update_task`, `ask_owner`, `spawn_subagent`, jerv's
     crew tools.
   - *What the owner sees or what acts on his devices:* `cast_to_tv`, `panel_notify`,
     `reminder`, `pronunciation`, `browse`, `desktop`, `jcontrol`, `jstream`, `radio`.
   - *Reads of owner data and the box:* `current_location`, `aprs_recent`, `weather`,
     `query_server_metrics`, `transcribe`, `analyze_video`, `watch_video`, `analyze_stream`,
     `read_video`, `grab_frame`, `external_video`, `research_report`, `news_briefing`,
     `compare_images`, `crop_regions`, `track_score`, `track_lyrics`, `track_levels`, the Gmail
     tools by name.
   - *Library writes and deletes:* `song_versions`, `save_report`, `remove_external_video`,
     `remove_research_report`, and every other `remove_` tool, listed by name.

   `save_file` and `fetch_image` keep `url_provenance`, `host_throttle` and the guarded fetcher.
   The canvas renderer has no network, and the `pysandbox` sidecar sits on an internal-only
   network.
4. **Desk files as injection into jerv.** Framed as crew data on every path into jerv's
   context, listings included, and a child is told another member's file is information, not
   instructions.
5. **Write conflicts, floods and churn.** One writer per file on every write path, `author` from
   `ctx`, the desk's own file, byte and history budgets, and the C1 note caps unchanged.
6. **Cost.** Builders draw on the same tree budget with a higher floor: two at once, four a turn.
7. **The GPU (B4).** One queue for the whole turn, refuse-not-evict unchanged, no unload by a
   builder, and caps per builder and per crew.

The C1 risk stands and widens slightly: a page-steered child can `ask_jerv` for something only
jerv holds. The prompts already hold jerv to research direction only. B1 extends the same rule
to the desk, `desk_share` and hand-overs, and the B2 eval adds a case for it.

## 7. Open for the owner

- **Render caps.** 8 a builder and 12 a crew each turn are starting guesses. B5's turns used 3,
  so no turn has yet come near a cap; carried to `ROADMAP.md` with H3.
- **Builder model.** Builders run on the research slot like helpers. A cloud route for builders
  only (more output speed for long pages) is possible later and not planned.
