# Food and weight tracker: photo meals, weigh-ins, trends

> **Status:** In progress · **Last verified:** 2026-12-27 · **Waves:** F1✅ F2✅ F3◻️ (calories burned ✅)

The owner, 2026-12-26: *"Let's make a food and weight tracker. … I plan on using pictures to
estimate calories."* Picked from three directions (`../mocks/food-tracker/`): **B, the Today page,
with A's camera-first capture and fix-a-line sheet** ("B with a"). The owner also chose to let Jerv
read these two logs and nothing else in health (§6).

## 1. What it does

- **Food & weight** is a launcher card that opens on **Today**: the day's running calories, this
  morning's weight with its 7-day average, and the day's meals as photos (mock B). A camera button
  and a Weight button sit in the corner.
- **Camera** opens JBrain's own full-screen viewfinder straight away (`getUserMedia`, with zoom
  stops and Flip). It was first the system camera through `<input capture="environment">`, but
  Android opens that in a cramped 4:3 capture mode (owner, 2026-12-27), so the system camera is now
  a **Phone camera** button on the viewfinder and the fallback where a page can't open a camera.
  The shot is saved at once as a meal and appears on Today as *Estimating…*.
- The **estimate sheet** (mock A frame 2) shows the items, grams, calories and protein, carbs and
  fat once the box's vision model answers. It is already saved; nothing needs confirming.
- **Fix a line** (mock A frame 3): change the grams with a stepper, rename the item, remove it,
  and tick *Remember as my usual*. A remembered usual is offered to the vision model on every later
  estimate and wins over its guess when the model names it.
- **Weight** (mock B frame 3): one number, prefilled with the last weigh-in, ±0.2 steps, saved in
  two taps. Units follow the last entry (lb by default).
- **Trends** (F2): weight dots with the 7-day average line, daily calorie bars with weekly
  averages, 1W to 1Y. No goal line: the owner set no target, and none is assumed anywhere.
- **Brain and Jerv** (F2) read the logs through `read_food_log` and `read_weight`.

## 2. Evidence behind the design

Photo-only calorie estimates by vision models are off by about 25-35% per meal in published work
(ChatGPT-5, 195 dishes: 30.5% photo only, 13.9% with ingredient amounts; an 8-model 2025
benchmark: 23-86%, Qwen 2.5-VL 72B 34%). On 2026-12-26 the box's own model (Qwen4 35B on Gufo,
which serves every task) estimated 8 lab-weighed Nutrition5k plates at 28% average error per plate
and **+7% on the eight added together**. Names alone did not help (37%); amounts do. So the design
leans on amounts (the note, the grams stepper, remembered usuals) and shows daily and weekly sums
as the trustworthy numbers. The full write-up is the thread's Claude Doc.

## 3. Storage: notes stay the source

Every meal and weigh-in is a **note** in the `health` domain, destination `Food` or `Weight`, so it
is searchable, cited and purged like any note. Four tables hold what the tracker reads off its notes (a fifth, F3's `energy_burned`, is below), all
`domain_code text NOT NULL DEFAULT 'health' REFERENCES app.domains(code)`, ENABLE + FORCE RLS, one
policy `USING/WITH CHECK (app.has_domain_scope(domain_code))`, grants to `jbrain_app` (the
`lab_results` block, migration 0116):

| Table | Holds | Key columns |
|---|---|---|
| `app.food_meals` | one row per meal note | `source_note_id` UNIQUE → notes, `photo_attachment_id` → attachments (nullable), `eaten_at`, `meal_label` (breakfast/lunch/dinner/snack from the local hour), `note_text`, `status` (`estimating`/`ready`/`failed`), cached totals `kcal`, `protein_g`, `carbs_g`, `fat_g`, `model` |
| `app.food_items` | the lines of a meal | `meal_id` → food_meals ON DELETE CASCADE, `position`, `name`, `grams`, `kcal`, macros, `source` (`model`/`usual`/`owner`), `usual_id` |
| `app.food_usuals` | the owner's remembered foods | `name` (unique on `lower(name)`), `grams`, `kcal`, macros, `times_used` |
| `app.weight_entries` | one row per weigh-in note | `source_note_id` UNIQUE → notes, `measured_at`, `value numeric`, `unit` (`lb`/`kg`) |
| `app.energy_burned` (F3) | one row per local day of calories burned | `day` (UNIQUE with `domain_code`), `kcal numeric` (0-20000), `source` (`health_connect`) |

- **`energy_burned` is the one tracker table with no note behind it.** Its rows are device
  telemetry the watch wrote to Health Connect, not something the owner said or photographed: a day's
  figure is a running total replaced on every sync, and a note per day would put 365 machine notes a
  year into search, ingest and integration for a number that is not knowledge. So it is fenced like
  the rest (its own `domain_code`, the same RLS) but kept and cleared on its own: `DELETE
  /api/food/burned` clears every day (Trends' *Clear calories burned*), and the phone sends the last
  30 days again on its next sync unless Health Connect's permission for JBrain is turned off.
- The estimate and the owner's fixes are annotations on the note, not facts: they are not
  re-derived by a graph rebuild (`keep_pinned=True` leaves them alone) and they die with the note.
- **Note delete** (`analysis/purge.py` `purge_note_artifacts`, non-rebuild path) deletes the
  meal or weigh-in row; items cascade. Soft-deleted notes never fire `ON DELETE CASCADE`, so this is
  explicit.
- **Domain move** (`notes/repo.py`) carries `domain_code` onto the meal, its items and the
  weigh-in in the same transaction, as it does for attachments.
- Meal and weight notes go through ordinary ingest and integration. A weigh-in note may also land a
  `me.bodyweight` fact, which the extraction floor already holds in `health`. If per-meal
  integration proves noisy or slow on the box, skipping it for destination `Food` is a follow-up.

## 4. The estimate

- A new LLM task **`vision.meal`** (`strength: vision`, so `is_vision_task` routes it to the box's
  vision model; added to `TASK_DEFAULTS`, `TASK_ROLES` and the two label maps). Prompt file
  `food/prompts/vision_meal.prompt` with an `output` JSON schema:
  `{items: [{name, grams, kcal, protein_g, carbs_g, fat_g, usual?}], label?}`.
- The user text carries the meal's note text, the local time, and the owner's usuals (name, grams,
  kcal), with the rule: when an item is one of these, name it exactly and use its numbers.
- A worker action **`food_estimate`** (an in-code `ActionSpec`, enqueued narrowed to `health`)
  reads the photo through the storage abstraction, downscales it as `ingest/ocr.py` does, calls
  the router, clamps nonsense (negative or absurd grams/kcal), snaps usual matches to the usual's
  numbers, writes the items and totals, and sets `ready`. A failure sets `failed`; the sheet offers
  *Try again*.
- A meal with no photo (a note only, such as "2 eggs and toast") is estimated from the text alone.

## 5. API (`/api/food`, owner session, all queries RLS-scoped)

| Route | Does |
|---|---|
| `POST /meals` (multipart: `client_id`, optional `photo`, `note`, `eaten_at`, `tz_offset_minutes`) | creates the health note (destination `Food`), the attachment, the meal row (`estimating`), enqueues `ingest_note` and `food_estimate`; idempotent on `client_id`; returns the meal |
| `GET /meals/{id}` | one meal with items (the sheet polls this while `estimating`) |
| `POST /meals/{id}/estimate` | re-run the estimate (after `failed`) |
| `DELETE /meals/{id}` | deletes the meal's note, which purges the rows |
| `DELETE /meals/by-client/{client_id}` | cancels a capture whose POST answer the PWA never saw: 204 always (idempotent). A landed meal's note is deleted (purged); when nothing has landed it leaves a deleted note on that client_id, so a late POST gets 409 and never logs the meal. It refuses (409) to touch a capture that is not a meal |
| `PATCH /items/{id}` (`grams?`, `name?`, `kcal?`, `remember?`) | owner fix: grams rescale kcal and macros by the line's own density; sets `source=owner`; `remember` upserts a usual; totals recomputed |
| `DELETE /items/{id}` | removes a line; totals recomputed |
| `POST /meals/{id}/items` (`name`, `grams?`, `kcal?`) | adds a line the model missed (a usual's numbers when the name matches) |
| `GET /day?date=&tz_offset_minutes=` | Today: meals with items, totals, that day's latest weigh-in, the 7-day weight average, the 28-day daily calorie average, and that day's `burned_kcal` (F3, null when none) |
| `POST /weight` (`client_id`, `value`, `unit`, `measured_at?`) | creates the health note (destination `Weight`, body e.g. `Weight 183.4 lb`) and the row |
| `GET /weight?days=` · `DELETE /weight/{id}` | the series; delete removes the note |
| `GET /usuals` · `DELETE /usuals/{id}` | the remembered foods |
| `GET /trends?days=` (F2) | daily calorie totals and weigh-ins with 7-day averages; each day carries `burned_kcal` (F3) |
| `PUT /burned` (F3) `{days: [{date, kcal}], from?, to?}` | the phone's Health Connect day totals: at most 400 days, 0-20000 kcal each, each day upserted (a repeated day in one sync: the last wins); with the window it read (`from`/`to`, both or neither, every day inside it), a stored day inside the window that was not sent is deleted, so a removed watch record disappears; returns `{saved}` |
| `DELETE /burned` (F3) | clears every calories-burned day |

Photos are shown through the existing attachment blob route.

## 6. Who can read it

- The tables are fenced in Postgres like labs: a general-only or unscoped session sees nothing.
- **Brain (`curator`)** holds every read tool, so it gets the two new tools automatically.
- **Jerv** reads no health data today (`JERV_TOOLS`, `reads_knowledge_base=False`). The owner chose
  on 2026-12-26 to give Jerv `read_food_log` and `read_weight` only; labs, records and every other
  health read stay out of `JERV_TOOLS`. Both tools are marked `health` in `chat_shares`.
  Jerv's turns run with no read scopes, so the two handlers read under the owner narrowed to
  `health` when the persona's own closed allowlist names the tool (`agent/foodtools.py`); a
  wildcard Brain chat reads through its own scopes. A task run offers them only once its
  owner turns on the *Food & weight logs* group in the task's Tools (`tasks/allowances.py`
  `OPT_IN_GROUPS`, the `tools_on` key; off by default, so a Task run reads no health data
  unasked). Other turns that run as Jerv in an existing chat (a chat's reminders, future
  tasks, plan continuations, an owner-approved cross-chat relay) keep Jerv's grant, as they
  keep the rest of its tools. A spoken turn (the desk panel, the watch) and the helpers it starts get a
  short refusal pointing at the app's Food page instead of the log (`ToolContext.spoken`):
  a room hears what a phone screen keeps to its holder. Item, meal and note text reaches the
  model framed as data (`untrusted_external_data`), since a photo's text is the model's read
  of whatever was in the picture. The sidecars keep the data off the web.
- `read_food_log` (sidecar v2) carries each day's calories burned on its day line and their
  average over finished days, under the same grant; the sidecar tells the model never to call
  eaten minus burned a deficit to act on.
- Nothing leaves the box: the vision model is local, and no nutrition or barcode service is called.
  Calories burned go phone → box only: the phone app reads Health Connect and the page sends the
  days to the box; no Google or Fitbit service is called.

## 7. Waves

- **F1 · Log it.** ✅ Built 2026-12-26 (migration `food_tracker`). The fix sheet replaces the estimate sheet rather than stacking on it (one sheet at a time, DESIGN.md), and the portion presets wait for per-food portion data (F3).
  Scope: Migration (four tables + RLS) with the RLS isolation test and the catalog test
  passing; `vision.meal` task, prompt and `food_estimate` action; the `/api/food` routes above
  except trends; purge and domain-move carry; unit and integration tests (LLM faked). PWA: the
  *Food & weight* launcher card, Today, the camera flow, the estimate sheet, fix a line, the weight
  sheet, in both themes, with vitest coverage.
- **F2 · See it and ask.** ✅ Built 2026-12-26. The trend charts are small SVGs of their own (`food/TrendCharts.tsx`) rather than `InteractiveChart`, which is a single zoomable line; 1Y draws weekly bars. Scope: `/trends`, the Trends screen,
  `read_food_log` and `read_weight` (sidecars pinned, handlers, `JERV_TOOLS`, `chat_shares`, panel
  labels), and a PWA manifest shortcut *Food* that opens the camera.
  Backend built 2026-12-26: `GET /trends?days=7..400` (default 42) returns `days`
  (`date`, `kcal`/macros null on a day with no finished estimate, `meals`), `weights` in the
  newest weigh-in's unit, `weight_avg7` (the trailing 7-day mean on every day whose window
  holds a weigh-in) and `unit`; the two tools render a `bar_chart` and a `chart` view.
- **F3 · Calories burned and sharpening.** First, **calories burned ✅ built 2026-12-26** (migration
  `energy_burned`): total calories burned from Android Health Connect, which the owner's Pixel Watch
  fills through the Google Health app (it writes total calories burned; the owner granted it on
  2026-12-26), read by the phone app and shown beside calories eaten on Today and Trends. The phone
  app's versioned bridge gained `health.v1` (`android/app/.../health/`, `ANDROID_APP_PLAN.md` design
  change 11) rather than a `@JavascriptInterface`: that bridge is the app's one async, origin-checked
  call path. The PWA (`food/healthConnect.ts`) syncs the last 30 days on opening, on returning to the
  screen and when the local day turns over, offers *Connect Health Connect* on Today (and on Trends once
  put away), and does nothing in a plain browser. Health Connect's daily total pads a day with its
  own resting-energy estimate when nothing covers it, so the app sends only days that hold at
  least one total-calories record from an app (the watch's, through Google Health), found by one
  paged read of the span's records bucketed by each record's local start day; if that read fails,
  the sync is skipped rather than sending days it can't vouch for. Each sync sends its 30-day window,
  and Trends reads again after it. On 2026-12-27 the owner asked that the app request every Health
  Connect read type, so other data can be integrated later: it now does (`ANDROID_APP_PLAN.md`
  design change 11 lists them), but the box sync stays calories-only; copying any other type to the
  box is a later decision of the owner's. With calories held and some types not, Today offers
  *Allow more health data* once and Trends keeps it. Health Connect gives a new app only the 30
  days before its first grant; with `READ_HEALTH_DATA_HISTORY` held (`history` in the bridge's
  answers) the page, after the usual 30-day sync, reads the rest of the watch's last 365 days
  once, in 60-day chunks newest first, sent add-only with no `from`/`to`: only the recent 30-day
  window may delete a day on the box, since an old day missing from the phone (Health Connect's own
  clean-up, a new phone) was still counted. It marks the year done
  (`jbrain.food.burned.backfilled`) and returns to the 30-day sync; a chunk that fails leaves the
  rest of the year to the next visit, three visits at most (`jbrain.food.burned.backfillTries`). It needs the phone app's next build (Ops → Update signs it; the app installs it)
  and one tap on Health Connect's permission screen. Then: USDA FoodData Central on the box so calories come from grams × a public
  table rather than the model's figure; barcode scanning in the phone app (ZXing is already there)
  against a local Open Food Facts copy; Android Health Connect weigh-ins if the owner has a scale.
  Each is installed from the PWA, never a shell step.

## 8. Open choices for the owner

- A calorie or protein target, and whether to show one at all (none is shown until set).
- Whether a scale should feed weigh-ins (F3).
- Whether barcodes are worth a local Open Food Facts download (F3).
