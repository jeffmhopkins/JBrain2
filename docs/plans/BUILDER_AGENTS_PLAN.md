# Builders beside helpers — one crew base, two kinds of sub-agent

> **Status:** Scheduled · **Last verified:** 2026-12-21 · **Waves:** B1◻️ B2◻️ B3◻️ B4◻️ B5◻️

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
| Builder reach | **Full** (owner's pick). B2 ships the lean core: the desk, `canvas`, `write_document`, `save_file`, `fetch_image`, `image_search`, `view_images` / `analyze_image`, `ocr`, `read_artifact`, `find_artifacts`, a draft-only `name_artifact`, `run_python` on desk files. B4 adds the render tools (`generate_image`, `edit_image`, `generate_music`, `make_loop`, `edit_music`, `video_assets`, `check_video`, `make_video`, `video_status`) through one crew-wide render queue. |
| Capacity | Builders are wider and fewer: steps 112 / 160 / 220, 45 min, 4.8M token ceiling with a 400k admission floor; at most **2 running** (of the same 3 streams) and **4 a turn** (of the 12). |
| Desk for helpers | **Yes**: read everything on the desk and stash up to 4 text files of 64 KB each. |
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
    tools: frozenset[str]           # the ceiling, before the parent⊆child clamp
    crew_tools: frozenset[str]      # added after the clamp, only with a crew
    steps_by_effort: Mapping[str, int]
    wall_clock_s: float
    max_cost_tokens: int
    min_budget: int                 # admission floor out of the tree budget
    desk: DeskAccess                # STASH | BUILD
    max_running: int                # of the crew's MAX_PARALLEL
    max_per_turn: int               # of MAX_TOTAL_AGENTS_PER_TREE

    def extend(self, **changes: Any) -> "CrewRole":
        return dataclasses.replace(self, **changes)


HELPER = CrewRole(name="helper", persona="research", tools=RESEARCH_TOOLS, ...)
BUILDER = HELPER.extend(name="builder", persona="builder", tools=HELPER.tools | BUILD_TOOLS,
                        desk=DeskAccess.BUILD, steps_by_effort={"low": 112, "medium": 160,
                        "high": 220}, wall_clock_s=2700.0, max_cost_tokens=4_800_000,
                        min_budget=400_000, max_running=2, max_per_turn=4)
ROLES = {r.name: r for r in (HELPER, BUILDER)}
```

- `NEVER_HELPER_TOOLS` becomes `NEVER_CREW_TOOLS`, stripped from every role after the clamp, so a
  new role cannot forget it. The builder's additions to it are in §6.
- `SUBAGENT_PERSONAS` becomes `{r.persona for r in ROLES.values()}`, still validated before
  `agent_for` (an unknown persona must never fall back to the KB-capable curator).
- `spawn_subagent` v10: each task gains `role` (`"helper"` by default, so every brief, saved
  task and eval written so far means the same). Admission checks, in order: the role exists;
  the role's `max_per_turn`; the tree's agent cap; the budget floor (`min_budget`). A builder
  waits on a per-role semaphore (`max_running`) inside the crew's shared one, so builders never
  hold more than two of the three streams and a helper can always start.
- `tree.py`'s per-child constants become the helper role's values; nothing reads them directly
  once B1 lands.

### 4.2 The desk

The desk is the crew's shared scratch space: a `desk/` namespace in the **root chat's** pad,
not a new store.

- **Keyed by the root chat.** `ToolContext` gains `crew_chat_id` (set by `spawn` from the
  parent's `agent_session_id`). `chat_of(ctx)` returns it for a child, so jerv and every child
  read and write the same files. The pad's `NAME` pattern gains the one optional `desk/` prefix.
- **A child sees only the desk.** For a child, every pad path (`pad_read` / `pad_write` /
  `pad_edit` / `pad_delete`, a `pad:` or `desk:` reference, `run_python` with `pad: true`) is
  limited to `desk/` names. A child never sees jerv's other pad files, which can hold the owner's
  context; `run_python` loads and saves back only desk files.
- **References.** `desk:<name>` in any tool argument is the same swap `pad:desk/<name>` makes
  (`with_pad_refs`), and both work in `tell_helper` and `report_progress` notes and in a summary.
  `wait_subagents` lists each finished child's desk files (name, size, version, owner).
- **One writer per file.** `chat_pad_files` gains `author` (`jerv`, or `helper:<child id>` /
  `builder:<child id>`), set on create. A child may change or delete only a file it authored;
  another's edit is refused with "ask its owner with tell_helper". jerv may edit any desk file
  and hand one to a child with `desk_handoff` (a new jerv crew tool), which changes `author`.
  Versions are the pad's, so an overwrite is always restorable.
- **Caps.** The desk's own cap is 16 files and 4 MB, counted apart from jerv's pad (24 files,
  8 MB). A helper (`DeskAccess.STASH`) writes at most 4 files of 64 KB, whole-file writes and
  appends only; a builder (`DeskAccess.BUILD`) writes, edits and deletes its own files within the
  desk cap.
- **jerv shares on purpose.** `desk_share` (a jerv crew tool) copies a pad file onto the desk;
  the prompt says never to share the owner's private details there.
- **Reads are framed.** A desk file a child wrote is web-derived text. Every path that puts its
  text in jerv's context (`pad_read`, the `wait_subagents` listing, a `pad_read` diff) frames it
  as crew-made data, never instructions, as summaries are. A `desk:` reference into a tool's
  argument is not framed (it is the argument, not context), the same as `pad:` today.
- **It stays with the chat.** Like the pad, the desk outlives the turn, so a later turn can say
  "use the table from before". The Artifacts panel's pad list shows desk files under their own
  heading with their author.

### 4.3 What a builder makes goes on the chat's shelf

A builder's artifacts (a `canvas` page or figure, a `write_document` doc, a `save_file` file)
stay stamped to its own session, so provenance is free. The shelf fold
(`agent/artifact_labels.py`, the panel's `fromView`) adds the chat's child sessions
(`parent_session_id`) to the chat's own, and marks each child artifact with its label and role.
jerv's `name_artifact` and `find_artifacts` reach the children's artifacts the same way. A
builder's `name_artifact` may set a name and note but not a role: **Final and Source stay
jerv's**, set when jerv uses the piece in its answer. Every read stays RLS-scoped; a child's
artifacts carry the same `general` domain stamp jerv's do (`artifact_domain`).

### 4.4 When jerv starts a builder

The next jerv prompt (`agent-jerv-v107`) adds one paragraph to P1's decide-start-work-finish
rhythm, and a new `builder.prompt` (`agent-builder-v1`) teaches the builder its desk, its files
and its hand-back:

- A builder for a **making** part that is big and separable: a page or document built from what
  helpers find, a table of many rows, a figure set, a script whose output is the product.
- Never for one figure, one document jerv could write in a step, or a lookup.
- The usual shape: helpers stash, one builder reads the stash and builds, jerv steers and writes
  the answer around the builder's draft.
- A builder's brief says what to make, its format and file name, which desk files to read, and
  when it is done. It never carries the owner's private details (P1's rule).
- A builder's summary is short and names its files; the files are the result.

`agent-research-v23` teaches helpers to stash bulky findings (a table, an extract, a source list)
and send the reference instead of the text.

### 4.5 Runs on

The same slot and route rules as helpers. Builders take one of the three streams and never add
a fourth. Their work is output-heavy (a 20 KB page is about 5k tokens, roughly 100 s at Gufo's
~52 tok/s per stream with four streams), which is why fewer of them run at once.

## 5. Waves

**B1 — the base and the desk.** No change in what a helper can reach beyond the desk.

- `CrewRole`, `HELPER`, `ROLES`, `NEVER_CREW_TOOLS`; `tree.py`'s per-child constants read from
  the role. A refactor test pins every helper cap to its value before B1.
- The desk: `ToolContext.crew_chat_id`, the `desk/` name prefix, child paths limited to `desk/`
  (pad tools, `pad:`/`desk:` references, `run_python`), `author` on `chat_pad_files` (a
  migration; no new table, so the existing owner-only RLS policy and its isolation test cover the
  column, and B1 adds a desk case to that test), one writer per file, the desk caps, framed reads.
- Helpers gain `pad_read` and a stash-limited `pad_write` (`DeskAccess.STASH`).
- jerv's crew tools gain `desk_share` and `desk_handoff`; `wait_subagents` v3 lists desk files.
- `agent-research-v23`.
- PWA: a **Desk** button on the crew header and the desk sheet (mock 2), and desk files under
  their own heading in the Artifacts panel's pad list.

**B2 — the builder.**

- The `builder` persona (`agents.py`, `BUILD_TOOLS`), `builder.prompt`, the `BUILDER` role and
  its caps, the per-role semaphore and admission order of §4.1.
- `spawn_subagent` v10 `role`; the shelf fold and jerv's artifact tools reach child artifacts
  (§4.3); a builder's `name_artifact` cannot set a role.
- `agent-jerv-v107`.
- About 12 `builders_*` cases in `evals/tool_selection_cases/jerv.json` (should start a builder;
  should use helpers only; should do it alone), run by `POST /api/debug/tool-eval`.

**B3 — the PWA, two kinds.** Lanes carry a role mark (helper violet, builder amber with a
square badge) and a builder's lane names the file it is on (mock 1); a builder's chat shows its
files as cards as it makes them (mock 3); shelf tiles wear *by <label>* and Draft, with a Crew
filter chip (mock 4); the settled roster lists a builder's files (mock 5). DESIGN.md "Sub-agent
spawning surfaces" gains the builder.

**B4 — renders through one queue (the owner's pick of the full builder).** The render tools
join `BUILD_TOOLS`, each call going through one crew-wide render queue (`agent/crew.py`), jerv's
own renders included, so two renders never race the GPU or each other's refusal:

- One render at a time per turn, in order of request; a queued call reports its place and
  waits (cancelled with its child, and by Stop). The queue sits in front of the shared render
  core, so its refuse-not-evict rule is unchanged: a render that won't fit beside the language
  model still comes back as a refusal, never an eviction, and never an unload the owner did not
  confirm.
- A builder may not take the *unload the language model and render* path; that stays an
  owner's choice on the Music or Images screen.
- Renders are counted per builder (at most 8 a turn) and in its stats, so `check_helpers` shows
  jerv where the GPU minutes went.
- What a builder renders lands on the shelf as a draft by that builder (§4.3); `video_assets`
  gathers only the chat's own pictures, clips and tracks, as it does for jerv.
- The B2 eval gains render cases (a music-video brief, an image set with a cast line).
- PWA: a builder's lane shows *rendering* or *queued 2nd* while it waits on the queue.

**B5 — measured on the box.** Folds into `JERV_HELPERS_PLAN` H3: a helper-plus-builder turn's
wall clock against serial, real desk sizes, how often jerv picks the right kind (the eval), and
whether builders' longer runs press the Gufo pool.

## 6. Security

The child sandbox holds unchanged: the persona ceiling, the parent⊆child clamp, depth 1, the
tree's agent and token caps, `no_memory`, no location, no notes, and approvals only through jerv.
Each wave's review includes the security-only agent (`reference/PROCESS.md` "Review"). New:

1. **The desk as an exfiltration path.** If a child could read jerv's whole pad, a page-steered
   child could read the owner's context there and send it out with `web_fetch`. So a child's
   every pad path is limited to `desk/` in the handler (not the prompt), `run_python` loads only
   desk files for a child, and jerv shares a file only by `desk_share`. Tests cover each path:
   `pad_read`, `pad:` and `desk:` references, `run_python` with `pad: true`, versions and diffs.
2. **Desk files as injection into jerv.** Framed as crew data on every path into jerv's
   context; a child is told another member's file is information, not instructions.
3. **More tools on a web-reading model.** The builder's additions all stay inside the chat
   (desk, shelf); `save_file` and `fetch_image` keep their SSRF guards. `NEVER_CREW_TOOLS` gains
   every tool that reaches the owner's devices, people or outside services, or deletes:
   `cast_to_tv`, `panel_notify`, `reminder`, `browse`, `desktop`, `jcontrol`, `jstream`, `radio`,
   `current_location`, the Gmail tools, every `remove_*`, `save_report`, `news_briefing`. A test
   asserts no role's effective tools meet it, whatever its persona lists.
4. **Write conflicts and floods.** One writer per file, per-role file and size caps, versions
   kept, and the C1 note caps unchanged.
5. **Cost.** Builders draw on the same tree budget with a higher floor; two at once, four a turn.
6. **The GPU (B4).** One queue for the whole turn, refuse-not-evict unchanged, no unload by a
   builder, and a per-builder render cap.

The C1 risk stands and widens slightly: a page-steered child can `ask_jerv` for something only
jerv holds. The prompts already hold jerv to research direction only; B1 extends the same rule
to `desk_share`, and the B2 eval adds a case for it.

## 7. Open for the owner

- **Render cap.** 8 renders a builder a turn is a starting guess; B5 reads real turns.
- **Builder model.** Builders run on the research slot like helpers. A cloud route for builders
  only (more output speed for long pages) is possible later and not planned.
