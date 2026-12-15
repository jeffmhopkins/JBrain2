# One figure tool: `canvas` absorbs `render_html` and `show_canvas`

> **Status:** In progress · **Last verified:** 2026-12-15 · **Waves:** F0⏭️ F1✅ F2✅ F3✅ F4◻️

On 2026-12-14 the owner decided to merge Jerv's two figure tools into one that does what
both do now: "best of all the worlds". A figure is made of components, each with an id,
that Jerv can nudge, restyle or swap with a small call. The figure is shown to the owner
when it is ready, and it works for every model that has the tool today.

This plan reuses the canvas scene, both of today's render paths and the `htmlrender`
sidecar (`AGENT_CANVAS_PLAN.md` §3, §3b, §4). It adds no new service, table, migration,
dependency or host step. Three cold reviews shaped this version. Their findings are folded
in, and §10 lists the designs they ruled out.

## 1. Why

A live "Pelican Image Request" chat took 7m 4s to lay a stat panel over a generated
photo. The trace (`agent_turns.reasoning` / `wire`, `model_calls`) shows that two of the
causes were not the tools: music was rendering at the same time and slowed decode to
about 27 tok/s against the usual 42, and a broken search wasted two rounds. The figure
step itself took 3m41s and 6.5k output tokens. In it, Jerv:

- spent about 1,500 characters deciding between `canvas` and `render_html`, because the
  owner said "canvas" and either tool could plausibly do it;
- converted positions between three frames it had to work out for itself;
- drafted the whole page in its thinking, then wrote 4.4 KB of HTML again in the call.

PR #2223 fixed the frames and the drafting through tool prose. Prose cannot fix the split
itself: the two tools divide one job along a line the model has to guess, and each lacks
what the other has.

| | `canvas` (+ `show_canvas`) | `render_html` |
|---|---|---|
| Unit of work | A retained scene. Each mark has an id, and `move` / `delete` edit one mark. | One page, rewritten in full on every fix. |
| Shown to the owner | Only on `show_canvas`, so drafts stay private. | On every call, so drafts appear in the chat. |
| Size | A fixed sheet (default 1024×768) or the photo's own size. | Width fixed, height measured to fit. |
| Rendering | PyMuPDF composite at 1x on white or the photo. `html` blocks are rendered transparent and pasted on (`draw/compose.py`). | One opaque page at 2x on the theme ground (`htmltools.py`). |
| Good at | Precise marks on a photo. | Designed pages: cards, tables, overlays. |
| Who | `CANVAS_MODELS` only (measured grounding). | Any model. |
| Fixing one thing | One op, about 30 tokens. | A full rewrite, 1–4k tokens (30–90 s at 42 tok/s). |
| Chats since 2026-10 | 4, all marking up the owner's photos. | 17, all cards and overlays. |

## 2. What we build

**One tool, still named `canvas`.** The owner says "canvas" for both jobs, and the
pelican request did too. A tool by that name ends the deliberation instead of causing it.
`render_html` and `show_canvas` stop being offered (§6).

**Three kinds of figure.** How a figure is opened decides its kind, and each kind keeps
the render path that is already right for it.

1. **Page** — opened blank (`width`, optional `height`, `theme`, `pad`). This is the
   `render_html` job, rendered as ONE opaque HTML document at 2x through
   `HtmlRenderClient.render`, exactly as `render_html` is rendered today. It comes in
   two shapes:
   - **Flowing page** (no `height`). Components are `html` only, stacked top to bottom
     in insertion order, and the sidecar measures the height, as it measures a `render_html`
     page now. A flowing page has no coordinates. `x`, `y`, `move`, shape marks and
     `norm1000` are refused with one line: "give the page a height to place things".
     That is what makes measurement sound: the sidecar's `_MEASURE`
     (`deploy/htmlrender/server.py`) reads the body's own box, which flowed content
     fills and positioned content does not.
   - **Fixed page** (`height` given). Every component is placed at `x`, `y`, `w`, `h`
     in CSS pixels, or 0-1000 with `units: "norm1000"`, both measured in the content box below. Components can
     be `html` blocks or marks. This is the overlay shape #2223 already teaches: the
     page is the picture's shape, the picture is an `html` component filling it, and
     panels and marks are placed on top.
     - The coordinate frame is the page's content box: `width − 2·pad` by
       `height − 2·pad`, with `pad` defaulting to 0 on a fixed page. The page renderer
       wraps every component in its own wrapper of exactly that size, with
       `position: relative`, inside the padded body. The sidecar's body is not
       positioned, and an absolute child of a positioned body would sit in its padding
       box, so the wrapper is what makes `pad` inset placed components. Pixel and
       norm1000 coordinates are both fractions of this content box.
     - Each placed host clips to its rect (`overflow: hidden`), as photo blocks clip
       today.
     - A `height` above `max_css_height(width, 2)` is refused with the limit, not
       clamped, because clamping would shift every norm1000 position.
     - A fixed page is never `clipped`. Only a flowing page, which is measured, can be.
   - A flowing page's `pad` defaults to 28, `render_html`'s gutter, so a card looks the
     same.
2. **Photo** — opened on a picture (`on_attachment_id` / `on_image_id`). This is today's
   canvas, unchanged: fractions of the photo's EXIF-upright size, the PyMuPDF composite,
   transparent `html` blocks, the 8,000-character cap per block, and the photo never
   sent to the sidecar.
3. **Legacy sketch** — a stored `v: 1` blank sheet. It keeps rendering and editing
   exactly as today (fractions, PyMuPDF on white, up to 4096 px). New blank opens are
   pages, so no new sketches are made.

**Inside a page document.** Each component renders in its own declarative shadow root
(`<div style="position:…"><template shadowrootmode="open">…markup…</template></div>`).
That way two components' `<style>` rules and `id`s cannot collide, and each keeps the
isolation photo blocks get today from rendering one at a time.

- Every shadow root opens with the page's own reset
  (`*, *::before, *::after { box-sizing: border-box }`) and `:host { display: block }`.
  Without them, a `width:100%; padding:…` card measured 150 px for a 100 px box in a
  real-Chromium check, and layout would drift from `render_html`'s.
- A third cold review confirmed in headless Chromium that declarative shadow roots
  attach through the sidecar's `page.set_content`, and that `_MEASURE` counts their
  content.
- Markup containing `</template>` can break its own component's isolation. That
  affects pixels only, since nothing executes and the page has no network. Components are emitted in
id order, so z-order is the order they were added (as on the canvas today). Each mark is
its own absolutely positioned inline SVG in that same order, not one shared layer.

**Marks on a page** are drawn for a dark or light ground, not a photo:

- `auto` ink is the theme's ink: light on `dark`, dark on `light`.
- The tones map to the same palette as today.
- Every page mark gets a halo and a label plate, because the server cannot know whether
  a picture is underneath. Both follow the theme so they always contrast with the ink:
  - `dark`: a dark plate (`--surface`) behind light ink, with a dark halo.
  - `light`: a light plate behind dark ink, with a light halo.

The same mark therefore reads on a bare page and on a photo inside one. It will not look
pixel-identical to a PyMuPDF mark, and it is not meant to.

**Edits by id, on every kind.** `move`, `delete` and `clear` are unchanged. On a
flowing page `move` is refused, as above. Three ops are new:

- **`set`** replaces one of an element's fields: `html`, `text`, `tone`, `size` or
  `fill`.
- **`resize`** sets `w` / `h` on a placed element.
- **`edit`** is an exact find-and-replace inside one `html` element. `find` must occur
  exactly once, or the op fails with the match count while the call's other ops still
  apply. The result must stay within the figure kind's cap: 8,000 characters per block on a
  photo or sketch, and `MAX_MARKUP_BYTES` (512 KB) for a page's whole markup. `edit` runs on the
  STORED markup, where pictures are still `jbrain-image:` refs, so inlining and its RLS
  lookup always happen at render.

**Components inside a component.** An `html` element may give its own parts `id="…"`.
Each result lists every element's inner ids beside its own id, so Jerv can aim an `edit`
without re-reading the markup. A nudge is an `edit` of style text (`left:4%` →
`left:6%`); a correction is an `edit` of a cell. The shadow roots keep inner ids private
to their component. There are no selectors and no DOM model.

**Showing** is decision 3 in §8. The recommendation is a `show: true` flag with an
optional `caption` on any call. It renders after that call's ops land (a failed op is
noted, and what landed is shown) and posts the card. A figure with no components is
refused, as `show_canvas` refuses one today. A page is stored with provenance `html` and
a photo or sketch with `canvas`, so cards and their PWA wording stay as they are. Every
unshown result keeps today's line saying the owner has seen nothing yet. A shown figure
stays editable, and showing it again posts the corrected card.

**Every call returns the figure to a model that can see**, as `canvas` does today. A
blind model asks `look`. A shown page's result names its image size and the CSS size
behind it, as `render_html`'s has since #2223.

**Example — a one-shot card (a flowing page):**

```
{width: 900, ops: [{op: "html", html: "<h2>Plans</h2><table>…</table>"}], show: true}
```

**Example — the pelican overlay (a fixed page):**

```
{width: 1200, height: 900, pad: 0, units: "norm1000", ops: [
  {op: "html", x: 0, y: 0, w: 1000, h: 1000, html: "<img src='jbrain-image:…' style='width:100%;height:100%;object-fit:cover'>"},
  {op: "html", x: 40, y: 60, w: 300, h: 640, html: "<div id='stats'>…</div>"}]}
```

## 3. Rendering costs

A page is one sidecar render per call, the same cost as `render_html` today (1.7 s for
the pelican page). A photo figure re-renders its blocks per call, as now. There is no
overlay cache: the trace shows the cost was model tokens, and a cache that is correct
across api workers and RLS-safe is not worth it.

## 4. Who gets it, and what each model may do

| Box / model | Today | After |
|---|---|---|
| Sidecar configured, model in `CANVAS_MODELS` | `canvas` + `show_canvas` + `render_html` | `canvas`: pages, photos, sketches, marks everywhere |
| Sidecar configured, other model | `render_html` | `canvas`: pages with `html` components only |
| No sidecar, model in `CANVAS_MODELS` | `canvas` + `show_canvas` (no `html` blocks) | `canvas`: photos and sketches; pages refused ("no HTML renderer on this box") |
| No sidecar, other model | nothing | `canvas` offered, every call refused with that reason (a box without the sidecar is not one this project runs) |

**How the gate is applied.** It lives in the handler, not in the tool list. So the
`canvas` entry in every tool list becomes a function of the box alone, and
`crop_regions` stays model-gated exactly as today:

- Priming, spawn and the task runner keep agreeing with chat turns, as
  `tasks/runner.py` requires for the warmed prefix.
- `canvas_hidden_for_model` stops hiding `canvas` and `show_canvas`, and keeps hiding
  `crop_regions`, which grounds regions itself.
- The handler resolves the turn's served model with the `router.effective_spec` lookup
  `canvas_hidden_tools` uses today (`ctx.model_override`), and fails closed.
- It caches the answer for the turn in a new mutable `ToolContext` field
  (`figure_gate`, a `default_factory` holder like `failed_fetches`; not `read_memo`,
  which writes clear). `ToolContext` is frozen, so this is a new field, not an
  attribute.
- Callers of `AgentLoop` don't change. `AgentLoop`'s three `ToolContext` construction
  sites set the new fields (this one and the show budget in §5). Both have defaults, so
  other builders such as `minecraft/door.py` are unaffected.

**What an unqualified model may do** is exactly what `render_html` lets it do today: pages
whose components are `html`, including an `<img>` of a chat picture or attached photo.
It may not:

- open a photo figure, or continue one by `canvas_id` after a model switch;
- open or edit a legacy sketch;
- use shape marks (`text`, `rect`, `line`, `arrow`, `callout`, `label_box`) on any
  figure.

- `move`, `resize` or `set` a mark already on a page, for example one drawn before a
  switch to this model. It may still `delete` one.

The mark rules are what keep a model with an unmeasured grounding base from putting
first-class boxes and arrows over a photo placed inside a page
(`readtools.canvas_hidden_for_model`'s reason).

How refusals are applied:

- **In the fold, per op.** `apply_ops` gains a `marks_allowed` argument. A refused mark
  op is a per-op failure with a note, so the call's other ops still land, as with any
  malformed op.
- **In the handler, for the whole call.** Opening or continuing a photo figure or a
  sketch is refused for the whole call, and that refused call is not charged against the
  budget.
`crop_regions` keeps its own gate. The description is static, so the prompt cache is
unaffected.

## 5. Budgets

Per turn, enforced by the engine (a `/chat` turn is supervised with a 500-step cap):

- **Calls: 12.** Today the caps are 10 canvas calls and 6 renders, and no chat since
  October has used more than 6. A refused call is free.
- **Shows: 6.** This is new; `show_canvas` has had no cap. A show persists an image row
  and posts a card. It is a new `ToolCallBudget` field on `ToolContext`, set at the
  three construction sites in `loop.py`.
- **Looks: 6, for blind models.** The canvas allows 3 today, but `render_html` allowed
  one per render, up to 6. Six keeps a blind model's checks where they are.

## 6. Retiring the two old tools

- **No aliases.** The loop refuses any tool name the turn did not offer
  (`loop._dispatch`), and that allowlist is the anti-injection boundary. It stays
  untouched. A local model replaying exact history (`history_replay.py`) can still see
  an old `render_html` call, or an old "call show_canvas again" result, and try one. It
  then gets the loop's ordinary refusal and uses `canvas`. That costs one round in a rare
  case and no new security surface. F2 tests it with a stored `render_html` turn.
- **Live text naming the old tools moves to `canvas`:**
  - `imagemaketools.py` (the generate result's hint);
  - `generate_image.tool` and `edit_image.tool`;
  - the inline-miss message in `htmltools.inline_image_refs`;
  - the `render_html.tool` citations in `generate_music.tool` and `make_loop.tool`;
  - `jerv.prompt`'s image bullets (a new prompt version).
- **Docstrings that stop being true.** `htmlrender.py` and `deploy/htmlrender/server.py`
  say the renderer never sees owner images, which has been untrue since #2223 placed
  attached photos as `<img>`. They are corrected, and F2's security review checks the
  claim.
- **Labels and cards.** The `render_html` / `show_canvas` labels stay in
  `api/panel_labels.py` and `frontend/src/agent/toolSummary.ts`. Cards are
  `generated_image` views keyed by provenance and keep rendering.
- **Remembered pages.** `api/agent.py`'s cross-turn block lists `turn_tool_artifacts`
  through `list_for_session(limit=8)`, with no kind filter, as "Remembered pages…
  call read_artifact". With every card a `canvas` row, figures would push real pages
  out. This already happens today, with canvas rows. F2 adds a kind filter **in the
  query** (`.where(kind…)` before `.limit()` in `tool_artifacts.list_for_session`),
  because filtering in Python after the limit would be too late.
- **Loading a figure.** `drawtools._load` scans the latest 50 artifacts of any kind. F2
  loads by `source_url` (`canvas://<id>`), which is unique per session, so an old figure
  stays reachable in a long chat.
- **Prompt cache and size.** The tool list changes once, at the release. Size is
  measured as the tool's wire form, its JSON schema plus description as the router sends
  it.
  - Today that is about 9.4 KB for `canvas`, 6.8 KB for `render_html` and 0.9 KB for
    `show_canvas`: about 17 KB for a qualified model.
  - F2's test bounds the merged tool below 17 KB, and records the actual figure here.
  - A qualified model's prefix shrinks. An unqualified one grows from 6.8 KB to the
    merged size, a stated cost of one tool for every model.

## 7. Waves

### F0 — Baseline on the current build (read-only) ⏭️

**Skipped.** On 2026-12-14 the owner chose to make the merged tool the standard without a
baseline ("if we do have a problem, we can always revert"). The debug route built for it
(`POST /api/debug/agent/turn`, #2232) remains, so F4 can still measure the new tool against
the definitions below; the before/after token comparison in F4 has no F0 median to beat.

Run the four reference prompts (F4) **three times each** on the #2223 build, at quiet
times (no other generation in `model_calls`). Per run, record:

- figure calls
- figure-step output tokens
- decode seconds
- cards posted
- full rewrites

A **full rewrite** is any call, other than the one that creates the figure, whose new
HTML payload is at least half the figure's total markup. A turn's first `render_html`
call counts as the one that creates the figure. The payload counted is:

- a `render_html` `html` argument;
- an `html` op's markup;
- a `set` that replaces `html`;
- an `edit`'s replacement text.

**Figure-step output tokens** are the summed `output_tokens` of the turn's model calls
whose round emitted a figure call (`render_html`, `canvas` or `show_canvas`).

`model_calls` has no turn key, so calls are matched to rounds like this:

1. Take the turn's calls: the same `ref` (`chat:<session id>`), `task = 'agent.turn'`,
   and a `started_at` between the user row's and the assistant row's `created_at`.
2. Drop calls whose `status` is not `ok`. A retried call's failed attempt carries no
   round.
3. Order the rest by `started_at` and map them one-to-one onto `wire.rounds`, then onto
   the final round.

If the counts don't match, or `wire` is null, that run is excluded and re-run, never
guessed. Spawned children and Reflexion reruns also log as `agent.turn` under the same
`ref`. A run with either is excluded and noted rather than re-run, and the reference
prompts are worded so they don't spawn. The measuring query lives in the plan beside the table, so F4 reruns exactly
it. F0 and F4 use the same definitions. Read through the
debug API's `POST /sql`, and file the medians here.

### F1 — Scene model (pure) ✅

**Shipped.** `draw/scene.py` carries page scenes (`v: 2`, `Background(kind="page")` with `pad`
and `theme`), `Scene.kind` / `flowing` / `frame_size`, the `set` / `resize` / `edit` ops,
`apply_ops(…, marks_allowed=)` and the inner-id listing. The page markup cap is pinned equal
to `htmlrender.MAX_MARKUP_BYTES` by a test. Nothing opens a page yet: that is F2, and the
compositor refuses a page scene until then. The new ops are already accepted on today's
photo and sketch canvases, though `canvas.tool` describes them only from F2.

In `draw/scene.py`, with the scene format moving to `v: 2`:

- **Kinds:** page (flowing or fixed), photo, and legacy sketch, with every stored `v: 1`
  scene reading as a photo or a sketch.
- **Page storage:**
  - `Background(kind="page")`, with `height` 0 for a flowing page.
  - A page element's `at` holds CSS pixels, not 0..1 fractions. The `_clamp01` and
    `_move` paths branch on the kind: on a page, `x` and `w` are bounded by the width,
    and `y` and `h` by the height only when it is fixed.
- **Refusals on flowing pages** for coordinates and marks.
- **New ops:** `set`, `resize` and `edit`, with exactly-once matching and the cap
  checked after a replace.
- **`apply_ops(…, marks_allowed=)`:** the §4 mark refusals, per op.
- **Inner-id listing.**

Tests cover each op, partial application, `edit`'s count errors and cap, v1 scenes
reading and rendering unchanged, the flowing-page refusals, and every mark refusal with
`marks_allowed=False`: drawing a new mark, and `move`, `resize` or `set` on an existing
one, while `delete` still works.

### F2 — Page renderer, tool surface, retirement ✅

**Shipped.** `draw/page.py` writes a page as one document (a shadow root per component, an
inline SVG per mark) and `drawtools` renders it through `htmlrender` at 2x; `canvas.tool` v11
carries `show`, `caption`, `theme` and `pad`; the handler resolves the served model once per
turn (`ToolContext.figure_gate`, closed on failure), refuses photo figures and marks for an
unqualified model for free, and loads figures by `source_url`. `render_html` and
`show_canvas` are gone from Jerv (`jerv.prompt` v77); the remembered-pages block excludes
`canvas` rows in the query. The merged tool's wire size is 11,361 bytes, against about 20 KB
for the three it replaced (pinned below 17 KB). The Chromium measurement check ran once in the
dev container rather than as a CI test (CI stubs Playwright): one card's markup measured
identically wrapped and unwrapped (342/322/302 px at 400/900/1400 wide), and two stacked
components matched the plain markup too (378/358/338), so margins collapse across components
as they would in one document. The on-box check stays in F4. Tests: `test_canvas_pages.py`
(the ported `render_html` behaviors, the gate, the replay refusal, the wire bound),
`test_drawtools.py`, and the real-Postgres filter-and-RLS case in
`test_turn_tool_artifacts_rls.py`.

- **Page renderer:**
  - The scene becomes one document: shadow-root components and per-mark SVGs, emitted
    in insertion order.
  - It goes through `HtmlRenderClient.render` at `scale=2`, with the theme and pad.
  - Parity is tested at the request level: a flowing page holding one `html` component
    sends the sidecar the same width, scale, theme, pad and measure mode `render_html`
    sends. Its markup differs only by the shadow-root wrapper.
  - The measurement check needs a real browser, and CI's sidecar tests stub Playwright.
    So it has two homes:
    - a test in `tests/unit/test_htmlrender_server.py` that runs only where Chromium is
      installed (the dev container has it; skipped elsewhere, which is stated in the
      test). It checks that a flowing page with shadow-root content, the reset included,
      measures within 1 px of the same markup unwrapped, at three widths.
    - an on-box check in F4.
- **`canvas.tool` v11:**
  - parameters `show`, `caption`, `theme` and `pad`;
  - blank `height` omitted means a flowing page;
  - the new ops;
  - one description covering cards, overlays and photo markup in that order, carrying
    #2223's guidance;
  - `side_effecting: true`, as `render_html` and `show_canvas` are, since a show posts a
    card. Every canvas call then counts as mutating for the loop's Reflexion trigger
    (`loop.py`). That is accepted and noted in the tool's YAML.
- **Handler:**
  - the show flag and its rules (§2);
  - the §4 gate (served model resolved once per turn, failing closed);
  - the §5 budgets;
  - the shown-size note;
  - loading by `source_url`.
- **Retirement:**
  - remove `render_html` and `show_canvas` from `agents.py`, and fold
    `OPTIONAL_HTML_TOOL` into the canvas gate;
  - rewrite the §6 live text;
  - add the remembered-pages SQL filter;
  - `canvas_hidden_for_model` keeps hiding only `crop_regions`; priming, spawn and the
    runner need no other change, because the `canvas` entry no longer depends on the model;
  - ship a new `jerv.prompt` version.
- **Tests:**
  - every surviving `render_html` and `show_canvas` behavior, ported: clipping, the
    inline cap, attachments, a blind `look`, a seeing attach, the CSS-size note, and
    the empty-figure refusal;
  - each row of the §4 table, including continuing a photo figure after a switch and
    the mark refusal for an unqualified model;
  - the `canvas` entry of the tool block being byte-identical for an unqualified and a
    qualified model, in priming and in a chat turn (the block as a whole still differs
    by `crop_regions`, as today);
  - the replay refusal;
  - the wire-size bound;
  - the remembered-pages filter, with a real-Postgres test and an RLS case for figures
    in another chat's scope;
  - the sidecar pins.
- **Review:** a code review and a security review (the gate and the attachment path),
  per CLAUDE.md 12.

**After F2, on the box (2026-12-14):** an overlay turn posted six cards of one figure, passing
`show` with every resize, two with the card's text cut off. `canvas` v12 holds a seeing
model's show that carries unchecked changes on a placed figure (it checks the render, then
shows on a free no-ops call), caps one figure at two cards a turn, and stops inviting a
re-show; a missing `id` refusal now names the figure's ids.

### F3 — Labels and docs ✅

**Shipped, simpler than planned.** `stepLabel` takes only a tool name, so instead of
teaching both label maps to read arguments, a `canvas` step reads "Worked on a figure" and
the collapsed row shows its `caption` (the tool asks for one on the call that shows the
card), so a
shown figure reads "Worked on a figure · the caption". `panel_labels.py` matches. The docs
listed below are updated.

- **Labels** (as planned; not built, see the note above). A canvas call that showed reads "Made a figure" with its caption, and a
  draft reads "Drew on a canvas". `stepLabel` (`toolSummary.ts`) and
  `api/panel_labels.py` both learn to read `show` and `caption`, `canvas` leaves
  toolSummary's no-argument list, and the label parity test changes from a name map to
  a name-and-argument check.
- **Docs.**
  - `ASSISTANT.md`;
  - `DESIGN.md` (the card, and page marks' theme palette);
  - `AGENT_CANVAS_PLAN.md` (a pointer here, W7's tool marked retired, §10.1 marked
    reopened);
  - `plans/README.md`;
  - `ROADMAP.md`.

### F4 — On the box

After the owner's Ops → Update, run the four prompts three times each at quiet times:

1. "Render me an image of a pelican", then "put its species name and stats over the
   picture".
2. "Compare these three plans in a table" (with three plans pasted).
3. With a photo attached: "number the ornaments on this tree".
4. On (1)'s figure: "move the panel to the right and fix the weight to 2–5 kg".

Done means all of the following, on medians:

- (4) makes at most two figure calls and no full rewrite.
- (1) and (2) post exactly one card each.
- The figure-step output tokens on (1) are at least a third under F0's median.
- (3) stays within 15% of F0's median in calls and tokens: photo figures are unchanged,
  so this checks for regressions.
- The on-box check passes: a flowing page with shadow-root components renders at the
  measured height, with nothing clipped.
- The owner says the results look right.

## 8. Decisions (owner, 2026-12-14: all three as recommended)

1. **The name stays `canvas`.** A new name like `figure` reads more neutrally but
   orphans the word the owner uses. **Decided: keep `canvas`.**
2. **Unqualified models get `html`-only pages (§4).** No photo figures, no sketches and
   no shape marks: exactly `render_html`'s power today. The alternatives are:
   - hiding the whole tool from them, which loses cards on text-only picks;
   - allowing marks on pages, which lets an unmeasured model draw boxes over a photo it
     placed in the page.
   **Decided: `html`-only pages.**
3. **Show as a flag, which reopens `AGENT_CANVAS_PLAN.md` §10.1.** That decision kept a
   separate `show_canvas`, because a flag posts a card per draft or gets forgotten.
   - What changed: a seeing model gets the figure back on every call, so it no longer
     shows a draft to check it.
   - Every unshown result still says the owner has seen nothing.
   - A separate show costs a whole model round, 10–30 s, on every one-shot card.
   - The cap of 6 shows bounds the noise.
   **Decided: the flag.** The alternative keeps `show_canvas` as a second, ~0.9 KB
   tool and pays that round.

## 9. Risks

- **Shadow-root layout differences.** A component's CSS that relied on page-global
  rules (for example `body` styles) behaves differently inside a shadow root. The
  description says each component is its own little page; F2's request-level and
  sidecar tests cover measurement; F4's owner check covers the look.
- **Page marks look different from PyMuPDF marks.** That is intended: they are drawn for
  a themed ground. Photo figures keep today's marks exactly.
- **`edit` misses.** They fail cleanly with the count, and the other ops land.
- **Replayed calls to retired tools** cost one refused round. F2's replay test catches
  any template that fails harder than that.

## 10. Designs the cold reviews ruled out

- **Render every figure on the canvas compositor.** It paints a white sheet, renders
  blocks at 1x with no ink colour, and caps the long side at 2048, so it cannot match
  `render_html`.
- **One fitted page that also takes positioned components.** The sidecar measures the
  body's box, which positioned content does not fill. Percent positions on a height
  that depends on them are circular. Hence flowing pages carry no coordinates.
- **Hidden aliases for the old names.** They would cross the dispatch allowlist, the
  loop's anti-injection boundary.
- **A per-turn overlay cache.** It would miss on the follow-up turn, and a key over
  stored refs would skip the RLS lookup.
- **Keep `render_html` and give it a retained page and a draft flag.** This fixes the
  rewrites but keeps two tools and the choice between them, which is what the owner
  asked to remove.
