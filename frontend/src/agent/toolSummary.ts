// Turn a raw tool activity into a tidy "step" for the collapsed Worked block
// under a response. Pure so it's unit-testable. Structured `sources` from the
// result event are preferred; we fall back to parsing the known search/read_note
// summary text (backend readtools) so older streams still render. Every tool in
// the backend roster gets a friendly label AND an inline-arg policy here —
// enforced by backend/tests/unit/test_tool_step_polish.py, so a new `.tool`
// cannot ship as a raw snake_case row with no visible target.

import type { SourceRef, ToolActivity } from "./transcript";
import type { EntityRef, FactWrite, PlanEntry, ViewPayload, WebSource } from "./types";

export type { SourceRef };

export interface ToolStep {
  id: string;
  name: string;
  /** A Coder todo call's plan (`coderTodos`), shown as a checklist. */
  todos?: PlanEntry[];
  ok: boolean | undefined;
  label: string;
  /** The call's one human-readable target — the searched query, fetched url,
   * chosen action — shown inline to the right of the label on the step row. */
  inline: string | undefined;
  sources: SourceRef[];
  /** Web pages a jerv internet tool reached — favicon link cards in the expanded
   * step, and the targets a `[^n]` web citation resolves to. */
  webSources: WebSource[];
  /** Entities the tool resolved — rendered as tappable links in the expanded
   * step, so a name reaches its page without exposing the raw id. */
  entities: EntityRef[];
  /** Graph writes this call made — the D3 "entity modified" rung of the expanded
   * step. Empty for every tool that writes nothing. */
  facts: FactWrite[];
  /** The call asserted only a prefix of what it was given, so its write list is
   * partial and says so (D3's `truncated`). */
  truncated: boolean;
  /** The call's arguments, for the expanded-step "arguments" list. */
  args: Record<string, unknown> | undefined;
  /** The verbatim result text, for the expanded step's result/raw rung. */
  summary: string | undefined;
  /** The handler's one-line ANSWER for the collapsed row's right-hand side —
   * `ToolResultEvent.result_brief`. Empty for a tool whose result is already carried
   * structurally (sources, facts, entities, web sources), which `stepLedger` phrases from
   * those instead. Never derived from `summary`: that is model-facing text. */
  result: string | undefined;
  /** The registered view this step expands to, for the tools whose working belongs in the
   * step rather than the bubble (`STEP_VIEWS`) — `run_python`'s code listing. */
  view: ViewPayload | undefined;
  /** A Coder edit's per-file diffs (`ToolActivity.diffs`), rendered in the expanded step. */
  diffs?: ViewPayload[];
}

const STEP_LABELS: Record<string, string> = {
  // Knowledge base
  search: "Searched your notes",
  read_note: "Read a note",
  read_entity: "Read an entity",
  find_entity: "Found an entity",
  relate: "Followed a relationship",
  neighborhood: "Mapped an entity's neighborhood",
  read_wiki: "Read a wiki article",
  request_rebuild: "Requested an article rebuild",
  add_source_exclusion: "Excluded a source",
  file_correction: "Filed a correction note",
  // The note conversation's write surface (AGENT_INGEST_CONVERSATION_PLAN D3/D16).
  // Labeled in the owner's terms, never the verb's: the step says what the agent did
  // to the owner's graph, and the expanded rung says what landed and in which domain.
  resolve_entity: "Resolved who the note means",
  assert_fact: "Recorded what the note says",
  // `close_reading` is the whole-note reading (AGENT_INGEST_REWRITE R1), not one more
  // fact — the reading is everything the note says, and that whole-note scope is what
  // the settle acts on. The label has to carry BOTH halves: an earlier one said only
  // "Read the whole note", and a read verb over the one call that writes the owner's
  // graph is why he could not tell his entities had been recorded at all. `status.ts`
  // has always said "Recording" for the live phase; these two must agree.
  close_reading: "Read the note and recorded what it says",
  ask_owner: "Asked you a question",
  prefs_read: "Read your standing instructions",
  prefs_write: "Staged a standing instruction",
  // The on-reply half (D8). `correct_fact` WROTE — it replaced a value and pinned it —
  // while `merge_entities` only staged, and the two labels have to say which, because
  // "staged" is the whole difference between something you still have to approve and
  // something already on file.
  correct_fact: "Corrected a fact you disputed",
  merge_entities: "Staged an entity fold",
  propose_correction: "Staged a proposal",
  propose_merge: "Staged an entity merge",
  // Memory + scratchpads
  recall: "Recalled past notes",
  memory_read: "Read memory",
  memory_edit: "Updated its scratchpad",
  remember: "Staged a memory change",
  archivist_memory_read: "Read memory",
  archivist_memory_write: "Updated memory",
  scratch_list: "Listed its scratchpad",
  scratch_read: "Read its scratchpad",
  scratch_write: "Wrote its scratchpad",
  scratch_manage: "Tidied its scratchpad",
  journal: "Wrote a journal entry",
  name_session: "Named the session",
  time_left: "Checked time remaining",
  // Web + research
  web_search: "Searched the web",
  web_fetch: "Read a web page",
  browse: "Browsed a site",
  jstream: "Worked in JStream",
  jcontrol: "Used a PC",
  desktop: "Used its browser",
  search_chats: "Looked in past chats",
  message_chat: "Messaged another chat",
  pass_to_jerv: "Passed it to jerv",
  ask_back: "Asked about another chat's message",
  edit_linked: "Edited another chat's document",
  link_back: "Shared something back with another chat",
  news: "Checked the news",
  news_search: "Searched the news",
  news_feed: "Read a news feed",
  science_search: "Searched scientific papers",
  image_search: "Searched for photos",
  public_records: "Searched public records",
  portal_search: "Searched public portals",
  grokipedia: "Consulted Grokipedia",
  check_channel: "Checked a channel",
  deep_research: "Ran deep research",
  deepest_research: "Ran deepest research",
  deep_produce: "Produced a research deliverable",
  decompose_research: "Decomposed the research",
  research_report: "Checked research reports",
  show_research_report: "Showed a research report",
  remove_research_report: "Removed a research report",
  spawn_subagent: "Spawned sub-agents",
  wait_subagents: "Read the helpers' results",
  check_helpers: "Checked on the helpers",
  stop_helper: "Stopped a helper",
  message_helper: "Messaged a helper",
  ask_jerv: "Asked jerv",
  report_progress: "Reported progress",
  tell_helper: "Told another helper",
  work_step: "Worked a step of its plan",
  desk_share: "Shared a file on the desk",
  desk_handoff: "Handed a desk file over",
  queued: "Queued a job",
  // Gmail
  gmail_search: "Searched Gmail",
  gmail_read: "Read an email",
  gmail_count: "Counted emails",
  gmail_archive: "Archived an email",
  gmail_label: "Relabeled an email",
  gmail_bulk_label: "Relabeled emails",
  gmail_create_label: "Created a label",
  gmail_list_labels: "Listed labels",
  gmail_sender_breakdown: "Broke down senders",
  gmail_extract: "Scanned emails",
  // Health
  read_labs: "Read lab results",
  read_encounters: "Read medical encounters",
  read_food_log: "Read the food log",
  read_weight: "Read weigh-ins",
  read_sleep: "Read sleep",
  read_heart_rate: "Read heart rate",
  log_food: "Logged food",
  lookup_food: "Looked up a food",
  card_values: "Read card values",
  chart_measurements: "Charted measurements",
  make_intake_link: "Made an intake link",
  // Lists + appointments + plans
  create_list: "Created a list",
  read_list: "Read a list",
  read_lists: "Read your lists",
  add_list_item: "Added a list item",
  remove_list_item: "Removed a list item",
  check_list_item: "Ticked a list item",
  manage_appointment: "Managed an appointment",
  read_appointment: "Read an appointment",
  read_appointments: "Read your appointments",
  read_plan: "Read the plan",
  plan: "Updated the plan",
  update_task: "Updated a task",
  task_note: "Noted a task's findings",
  save_report: "Saved a research report",
  write_document: "Wrote a document",
  make_pdf: "Made a PDF",
  pronunciation: "Worked on a pronunciation",
  pad_read: "Read the pad",
  pad_write: "Wrote a pad file",
  pad_edit: "Edited a pad file",
  pad_delete: "Deleted a pad file",
  shared_pads: "Worked on the shared pads",
  news_briefing: "Wrote the news briefing",
  read_artifact: "Read an artifact",
  name_artifact: "Labeled an artifact",
  find_artifacts: "Searched the chat's artifacts",
  // Location + time + home
  current_location: "Checked your location",
  nearby_places: "Looked up places nearby",
  navigate: "Started navigation",
  current_time: "Checked the clock",
  wait: "Waited",
  reminder: "Set a reminder",
  future_task: "Set a future task",
  widget: "Worked on a widget",
  // The arithmetic backstop (docs/archive/EXACT_MATH_TOOLS_PLAN.md). "Worked out" rather
  // than "Calculated" so the row reads as the model showing its working, which is the
  // behavior the tool exists to encourage.
  calculate: "Worked out a number",
  run_python: "Ran a computation",
  location_history: "Read location history",
  location_query: "Checked a place",
  find_when_at: "Checked when you were somewhere",
  time_at_place: "Tallied time at a place",
  where_is: "Checked where someone is",
  where_was_i: "Retraced where you were",
  where_are_my_tiles: "Checked where your Tiles are",
  ring_tile: "Rang a Tile",
  nearby_now: "Checked what's nearby",
  save_place: "Saved a place",
  geocode_reverse: "Looked up coordinates",
  home_status: "Checked home status",
  device_status: "Checked device status",
  wifi_devices: "Checked the home Wi-Fi",
  wifi_device_history: "Read a device's Wi-Fi log",
  query_server_metrics: "Checked server metrics",
  panel_notify: "Posted to your panel",
  cast_to_tv: "Cast to a TV",
  camera_look: "Looked through a camera",
  camera_move: "Moved a camera",
  camera_events: "Looked over camera motion",
  camera_say: "Spoke through a camera",
  camera_listen: "Listened through a camera",
  // Weather
  weather: "Checked the weather",
  weather_history: "Checked past weather",
  hurricane: "Checked the hurricane outlook",
  // Media + vision
  analyze_image: "Analyzed an image",
  generate_image: "Painted a picture",
  generate_music: "Composed a track",
  make_loop: "Made a seamless loop",
  edit_music: "Edited a song",
  track_score: "Read a song's score",
  song_versions: "Looked at a song's versions",
  track_lyrics: "Checked a song's lyrics",
  track_levels: "Checked a track for silence",
  generation_models: "Checked the generation models",
  tool_explain: "Read a tool's instructions",
  edit_image: "Edited a picture",
  analyze_video: "Analyzed a video",
  video_assets: "Gathered video assets",
  make_video: "Made a video",
  video_status: "Checked a render",
  stop_video: "Stopped a render",
  music_status: "Checked a track",
  stop_music: "Stopped a track",
  check_video: "Checked a video page",
  read_video: "Read a video",
  puppets: "Looked at the puppets",
  generate_puppet: "Drew a puppet",
  watch_video: "Watched a video",
  analyze_stream: "Analyzed a stream",
  compare_images: "Compared images",
  view_images: "Looked at images",
  crop_regions: "Cropped image regions",
  fetch_image: "Fetched an image",
  save_file: "Saved from the web",
  grab_frame: "Grabbed a video frame",
  ocr: "Read text off an image",
  read_pdf: "Read a PDF",
  // Retired 2026-12-16 with the aidetect sidecar; kept so old chats' steps still read well.
  check_ai_image: "Checked an image for AI",
  check_ai_text: "Checked text for AI",
  transcribe: "Transcribed audio",
  radio: "Used the radio",
  sdr_listen: "Tuned the radio",
  sdr_stop: "Released the radio",
  aprs_recent: "Read the APRS log",
  sdr_aprs_logging: "Set APRS logging",
  sdr_read: "Read the band plan",
  sdr_signal: "Measured a signal",
  external_video: "Checked saved videos",
  show_external_video: "Showed a video",
  remove_external_video: "Removed a saved video",
  // Charts + canvases
  render_chart: "Rendered a chart",
  render_bars: "Rendered a bar chart",
  render_html: "Rendered a figure",
  canvas: "Worked on a figure",
  show_canvas: "Showed a canvas",
  // Moltbook (jmolt) + its observer
  moltbook: "Browsed Moltbook",
  moltbook_post: "Posted to Moltbook",
  moltbook_comment: "Commented on Moltbook",
  moltbook_vote: "Voted on Moltbook",
  moltbook_social: "Managed Moltbook follows",
  moltbook_profile_update: "Updated its Moltbook profile",
  jmolt_observe: "Observed jmolt",
  // Minecraft_Dave — the family Bedrock server and one player's goals, log and memory
  mc_player: "Checked the chat's player",
  mc_server_status: "Checked the server",
  mc_players: "Listed the players",
  mc_play_history: "Checked play history",
  mc_world_info: "Checked the world",
  mc_locate: "Searched for the nearest",
  mc_what_is_at: "Looked at a spot",
  mc_nearby: "Checked what's nearby",
  mc_find_block: "Searched for blocks",
  mc_find_mob: "Looked for a mob",
  mc_find_item: "Looked for items",
  mc_find_villager: "Looked for villagers",
  mc_find_pet: "Looked for pets",
  mc_show_map: "Showed the map",
  mc_set_waypoint: "Set the tricorder",
  mc_tricorder_scan: "Set the tricorder's scan",
  mc_place_save: "Saved a place",
  mc_places: "Listed saved places",
  mc_place_remove: "Forgot a place",
  mc_wormhole_aim: "Aimed a wormhole",
  mc_gates_beacons: "Checked gates and beacons",
  mc_transport: "Transported to a place",
  // The Minecraft bot's verbs (MINECRAFT_BOT_PLAN.md §B2).
  bot_go: "Walked the bot",
  bot_collect: "Collected blocks",
  bot_strip_mine: "Mined for ores",
  bot_mine_to: "Mined to a block",
  bot_craft: "Crafted",
  bot_smelt: "Smelted",
  bot_place: "Placed a block",
  bot_attack: "Fought a mob",
  bot_eat: "Ate",
  bot_respawn: "Respawned",
  bot_follow: "Followed a player",
  bot_say: "Said in chat",
  bot_stop: "Stopped the bot",
  bot_observe: "Looked around",
  bot_look: "Looked ahead",
  mc_replicator_program: "Programmed a replicator",
  mc_command: "Ran a server command",
  mc_server_action: "Asked to change the server",
  mc_server_log: "Read the server log",
  mc_worlds: "Checked the worlds",
  mc_backups: "Listed the backups",
  mc_server_config: "Read the server settings",
  mc_goals: "Read the goals",
  mc_goal_create: "Added a goal",
  mc_goal_update: "Updated a goal",
  mc_goal_progress: "Counted toward a goal",
  mc_log: "Logged progress",
  mc_log_read: "Read the progress log",
  mc_memory_read: "Read memory",
  mc_memory_add: "Remembered a fact",
  mc_memory_replace: "Corrected a memory",
  mc_memory_remove: "Forgot a memory",
  rpg_characters: "Read the characters",
  rpg_campaigns: "Read a campaign",
  rpg_game_log: "Read a game's log",
  traveller_rules_search: "Searched the rulebook",
  traveller_rules_read: "Read the rulebook",
  rpg_character_describe: "Updated a character's description",
};

// A Coder session's tools are ACP tool calls the translator names `coder.<kind>`
// (`acp_translate.KINDS`), not backend `.tool` sidecars — so they live in their own map,
// outside STEP_LABELS, which the backend roster gate holds to the real tools. Each kind reads
// once as a single call and once as a count, for a run folded into one row ("Read 4 files").
const CODER_LABELS: Record<string, readonly [string, (n: number) => string]> = {
  read: ["Read a file", (n) => `Read ${n} files`],
  edit: ["Edited a file", (n) => `Edited ${n} files`],
  delete: ["Deleted a file", (n) => `Deleted ${n} files`],
  move: ["Moved a file", (n) => `Moved ${n} files`],
  search: ["Searched the code", (n) => `Ran ${n} searches`],
  execute: ["Ran a command", (n) => `Ran ${n} commands`],
  think: ["Thought it through", (n) => `Thought ${n} times`],
  fetch: ["Fetched a page", (n) => `Fetched ${n} pages`],
  switch_mode: ["Switched mode", (n) => `Switched mode ${n} times`],
  other: ["Took a step", (n) => `Took ${n} steps`],
  // OpenCode compacting its context (`acp_translate.COMPACT_TOOL`), its summary the result.
  compact: ["Summarized the conversation", (n) => `Summarized the conversation ${n} times`],
};
// The desktop's tools (deploy/coder/desktop) reach ACP as MCP calls of kind `other`, titled
// with the tool's own name: read as what the agent did on screen, not as "Took a step"
// and the raw name.
const DESKTOP_LABELS: Record<string, readonly [string, (n: number) => string]> = {
  desktop_click: ["Clicked", (n) => `Clicked ${n} times`],
  desktop_drag: ["Dragged", (n) => `Dragged ${n} times`],
  desktop_key: ["Pressed a key", (n) => `Pressed ${n} keys`],
  desktop_screenshot: ["Took a screenshot", (n) => `Took ${n} screenshots`],
  desktop_scroll: ["Scrolled", (n) => `Scrolled ${n} times`],
  desktop_type: ["Typed", (n) => `Typed ${n} times`],
};
// The kinds whose count is files (the call's locations), not calls.
const CODER_FILE_KINDS: ReadonlySet<string> = new Set(["read", "edit", "delete", "move"]);

export function isCoderTool(name: string): boolean {
  return name.startsWith("coder.");
}

function coderKind(name: string): string {
  const kind = name.slice("coder.".length);
  return kind in CODER_LABELS ? kind : "other";
}

function coderLocations(args: Record<string, unknown> | undefined): string[] {
  const locs = args?.locations;
  return Array.isArray(locs) ? locs.filter((l): l is string => typeof l === "string" && !!l) : [];
}

const basename = (path: string): string => path.split("/").filter(Boolean).pop() ?? path;

/** How many things one Coder call counts for in its label: the files it touched for the
 * file kinds (one read can open several), else the call itself. */
export function coderCount(name: string, args: Record<string, unknown> | undefined): number {
  return CODER_FILE_KINDS.has(coderKind(name)) ? Math.max(1, coderLocations(args).length) : 1;
}

/** The plan a Coder call wrote, when it is OpenCode's todo tool: ACP names that call only
 * `other` ("Took a step"), but its result is the todo list as JSON, which is shown as the
 * checklist it is (owner, 2026-12-13) rather than as the JSON. */
export function coderTodos(name: string, summary: string | undefined): PlanEntry[] | undefined {
  // `other` alone: a command that printed a todo-shaped JSON file is still a command.
  if (name !== "coder.other" || !summary?.trimStart().startsWith("[")) return undefined;
  let parsed: unknown;
  try {
    parsed = JSON.parse(summary);
  } catch {
    return undefined;
  }
  if (!Array.isArray(parsed) || parsed.length === 0) return undefined;
  const entries: PlanEntry[] = [];
  for (const e of parsed) {
    if (typeof e !== "object" || e === null) return undefined;
    const { content, status, priority } = e as Record<string, unknown>;
    if (typeof content !== "string") return undefined;
    if (status !== "pending" && status !== "in_progress" && status !== "completed") {
      return undefined;
    }
    const p = priority === "high" || priority === "low" ? priority : "medium";
    entries.push({ content, status, priority: p });
  }
  return entries;
}

/** A Coder call's (or a run of them, `n` things in all) label: "Ran a command",
 * "Read 4 files". */
export function coderLabel(
  name: string,
  n = 1,
  args: Record<string, unknown> | undefined = undefined,
): string {
  const [one, many] =
    desktopLabels(name, args) ?? CODER_LABELS[coderKind(name)] ?? (CODER_LABELS.other as never);
  return n > 1 ? many(n) : one;
}

function desktopLabels(name: string, args: Record<string, unknown> | undefined) {
  return coderKind(name) === "other" && typeof args?.title === "string"
    ? DESKTOP_LABELS[args.title]
    : undefined;
}

/** What a run of one Coder kind folds on: an `other` call's title too, so a click and a
 * screenshot stay two rows instead of one "Took 2 steps". */
export function coderRunKey(name: string, args: Record<string, unknown> | undefined): string {
  return coderKind(name) === "other" && typeof args?.title === "string"
    ? `${name}:${args.title}`
    : name;
}

/** A Coder call's target on its row: the file names for the file kinds, else the agent's
 * own title for the call (the command it ran, the pattern it searched). */
export function coderInline(name: string, args: Record<string, unknown> | undefined): string {
  if (desktopLabels(name, args)) return "";
  const title = typeof args?.title === "string" ? args.title.trim() : "";
  if (CODER_FILE_KINDS.has(coderKind(name))) {
    const names = coderLocations(args).map(basename);
    if (names.length > 0)
      return names.length > 2 ? `${names.slice(0, 2).join(", ")}, …` : names.join(", ");
  }
  return title.length > INLINE_PIECE_LEN ? `${title.slice(0, INLINE_PIECE_LEN)}…` : title;
}

/** An edit's line totals over its diffs ("+29 −2"), or undefined with none to count. */
export function diffTotals(diffs: readonly ViewPayload[] | undefined): string | undefined {
  const counted = (diffs ?? []).filter((d) => d.data.too_large !== true);
  if (counted.length === 0) return undefined;
  const sum = (key: string) =>
    counted.reduce(
      (n, d) => n + (typeof d.data[key] === "number" ? (d.data[key] as number) : 0),
      0,
    );
  return `+${sum("added")} −${sum("removed")}`;
}

// A call still running reads as what is happening now ("Painting a picture"), not as done
// (owner, 2026-12-21): a past-tense row under a live mark claims work that has not landed.
// Every label leads with its verb, so the verb alone flips; a compound label's second verb
// ("Read the note and recorded what it says") flips with it. A word this table lacks is
// left as it is, and `toolSummary.test.ts` holds every label's lead verb to the table.
const PRESENT: Record<string, string> = {
  added: "adding",
  aimed: "aiming",
  analyzed: "analyzing",
  archived: "archiving",
  asked: "asking",
  ate: "eating",
  broke: "breaking",
  browsed: "browsing",
  cast: "casting",
  charted: "charting",
  checked: "checking",
  clicked: "clicking",
  collected: "collecting",
  commented: "commenting",
  compared: "comparing",
  composed: "composing",
  consulted: "consulting",
  corrected: "correcting",
  counted: "counting",
  crafted: "crafting",
  created: "creating",
  cropped: "cropping",
  decomposed: "decomposing",
  deleted: "deleting",
  dragged: "dragging",
  drew: "drawing",
  edited: "editing",
  excluded: "excluding",
  fetched: "fetching",
  filed: "filing",
  followed: "following",
  forgot: "forgetting",
  fought: "fighting",
  found: "finding",
  gathered: "gathering",
  grabbed: "grabbing",
  handed: "handing",
  labeled: "labeling",
  listed: "listing",
  listened: "listening",
  logged: "logging",
  looked: "looking",
  made: "making",
  managed: "managing",
  mapped: "mapping",
  measured: "measuring",
  mined: "mining",
  messaged: "messaging",
  moved: "moving",
  named: "naming",
  noted: "noting",
  observed: "observing",
  painted: "painting",
  passed: "passing",
  placed: "placing",
  posted: "posting",
  pressed: "pressing",
  produced: "producing",
  programmed: "programming",
  queued: "queuing",
  ran: "running",
  rang: "ringing",
  read: "reading",
  recalled: "recalling",
  recorded: "recording",
  relabeled: "relabeling",
  released: "releasing",
  remembered: "remembering",
  removed: "removing",
  rendered: "rendering",
  reported: "reporting",
  requested: "requesting",
  resolved: "resolving",
  respawned: "respawning",
  retraced: "retracing",
  said: "saying",
  saved: "saving",
  scanned: "scanning",
  scrolled: "scrolling",
  searched: "searching",
  set: "setting",
  shared: "sharing",
  showed: "showing",
  smelted: "smelting",
  spawned: "spawning",
  spoke: "speaking",
  staged: "staging",
  started: "starting",
  stopped: "stopping",
  summarized: "summarizing",
  switched: "switching",
  tallied: "tallying",
  thought: "thinking",
  ticked: "ticking",
  tidied: "tidying",
  told: "telling",
  took: "taking",
  transcribed: "transcribing",
  transported: "transporting",
  tuned: "tuning",
  typed: "typing",
  updated: "updating",
  used: "using",
  voted: "voting",
  waited: "waiting",
  walked: "walking",
  watched: "watching",
  worked: "working",
  wrote: "writing",
};

function presentWord(word: string): string {
  const ing = PRESENT[word.toLowerCase()];
  if (ing === undefined) return word;
  return word[0] === word[0]?.toUpperCase() ? ing[0]?.toUpperCase() + ing.slice(1) : ing;
}

/** A finished step's label as the call in progress: "Searched the web" → "Searching the
 * web". A raw tool name, with no verb to flip, comes back unchanged. */
export function presentTense(label: string): string {
  return label
    .replace(/^(\S+)/, (w) => presentWord(w))
    .replace(/ and (\S+)/g, (_m, w: string) => ` and ${presentWord(w)}`);
}

/** Every label a step row can show, for the test that holds each lead verb to `PRESENT`. */
export function allStepLabels(): string[] {
  const pairs = [...Object.values(CODER_LABELS), ...Object.values(DESKTOP_LABELS)];
  return [
    ...Object.values(STEP_LABELS),
    ...pairs.flatMap(([one, many]) => [one, many(2)]),
    stepLabel("lookup_medication"),
    "Updated the plan",
    ASKED_FIRST,
    SHOWED_CHATS,
  ];
}

// `chatsearchtools` answers a call that only raised the pop-up with this: nothing was looked at.
const ASKED_FIRST = "Asked to look in past chats";
const SHOWED_CHATS = "Showed past chats";

export function stepLabel(name: string, result?: string): string {
  if (name === "search_chats" && result === "asked you") return ASKED_FIRST;
  if (name === "search_chats" && result?.startsWith("showed ")) return SHOWED_CHATS;
  if (name === "message_chat" && result === "asked you") return "Drafted a message to another chat";
  if (STEP_LABELS[name]) return STEP_LABELS[name];
  if (isCoderTool(name)) return coderLabel(name);
  if (name.startsWith("lookup_")) return `Checked ${name.slice(7).replace(/_/g, " ")}`;
  return name;
}

// The argument(s) worth showing on a tool's collapsed row: the "what" a generic
// label ("Searched Gmail", "Observed jmolt") leaves implicit — the query it ran,
// the url it fetched, the action it took. Ordered candidate keys per tool; the
// first INLINE_PIECES present render joined with " · " (so an umbrella tool reads
// "scratch_read · index.md"). Opaque ids (message_id, note_id, entity_id…) stay
// out of these lists — a tool whose every argument is opaque opts out via
// NO_INLINE instead, so the roster gate can tell "considered" from "forgot".
const INLINE_ARGS: Record<string, readonly string[]> = {
  search: ["query"],
  recall: ["query"],
  web_search: ["query"],
  web_fetch: ["url"],
  name_artifact: ["name", "note"],
  find_artifacts: ["query", "kind"],
  browse: ["goal"],
  jstream: ["tool", "action"],
  jcontrol: ["tool", "action", "keys"],
  // Jerv's own browser: the page it opened, else what it did.
  desktop: ["url", "do", "keys"],
  search_chats: ["words", "after", "before"],
  message_chat: ["message"],
  pass_to_jerv: ["request"],
  ask_back: ["question"],
  edit_linked: ["title"],
  link_back: ["items"],
  news: ["query", "category"],
  news_search: ["query"],
  // A helper's crew talk: who it went to, then what was said.
  stop_helper: ["id", "reason"],
  message_helper: ["id", "text"],
  ask_jerv: ["question"],
  report_progress: ["note"],
  tell_helper: ["to", "text"],
  work_step: ["step", "status"],
  desk_share: ["name", "as"],
  desk_handoff: ["name", "to"],
  news_feed: ["category"],
  radio: ["action", "frequency_mhz"],
  sdr_listen: ["frequency_mhz"],
  aprs_recent: ["source"],
  sdr_aprs_logging: ["frequency_mhz"],
  sdr_read: ["section", "what"],
  traveller_rules_search: ["query"],
  traveller_rules_read: ["section", "book"],
  rpg_character_describe: ["field"],
  sdr_signal: ["frequency_mhz", "section"],
  science_search: ["query"],
  image_search: ["query"],
  public_records: ["name", "state"],
  portal_search: ["name", "jurisdiction"],
  grokipedia: ["action", "query", "slug"],
  check_channel: ["channel_id"],
  deep_research: ["question", "preset"],
  deepest_research: ["question"],
  deep_produce: ["output_kind", "question"],
  research_report: ["action", "query", "question"],
  show_research_report: ["question"],
  remove_research_report: ["question"],
  gmail_search: ["query"],
  gmail_count: ["query"],
  gmail_bulk_label: ["query"],
  gmail_sender_breakdown: ["query"],
  gmail_extract: ["query", "find"],
  gmail_create_label: ["name"],
  find_entity: ["name"],
  neighborhood: ["anchor"],
  relate: ["relationship"],
  lookup_medication: ["name"],
  lookup_condition: ["name"],
  add_source_exclusion: ["domain", "reason"],
  file_correction: ["body"],
  // The W3 write tools batch (TOOL_SURFACE.md: ≤12 surfaces, ≤8 facts per call), so
  // their one legible target is an ARRAY — `inlinePiece` renders those elementwise.
  resolve_entity: ["entities"],
  assert_fact: ["facts"],
  // The reading's legible target is its TITLE — the one line the owner would recognize
  // the note by. ⟲ `facts` used to follow it, elementwise, and what that actually put on
  // the row was the batch's SUBJECT HANDLES: "e1, e1, e2 +3". A handle is the model's
  // private name for an entity for the length of one pass; on screen it is noise sitting
  // exactly where the owner looks to see what the call was about.
  close_reading: ["title"],
  // One ask carries the whole SET (R1c), so its legible target is an ARRAY too — each
  // element renders as its own question text through BATCH_ELEMENT_KEYS below.
  ask_owner: ["questions"],
  // The on-reply writes are NOT batched — one disputed value, one pair of entities — so
  // their inline piece is the thing the owner would recognize in the strip: what the
  // fact was corrected TO, and which two records are being folded.
  correct_fact: ["statement"],
  merge_entities: ["entity_a", "entity_b"],
  propose_correction: ["correction"],
  propose_merge: ["reason"],
  remember: ["body_md"],
  memory_read: ["block_kind"],
  memory_edit: ["op"],
  archivist_memory_write: ["content"],
  prefs_write: ["op", "text"],
  scratch_read: ["filename"],
  scratch_write: ["mode", "filename"],
  scratch_manage: ["op", "filename"],
  journal: ["entry"],
  name_session: ["name"],
  read_labs: ["analyte"],
  read_food_log: ["from", "to"],
  read_weight: ["from", "to"],
  read_sleep: ["from", "to"],
  read_heart_rate: ["from", "to"],
  log_food: ["favourite", "text"],
  lookup_food: ["query"],
  card_values: ["title", "action"],
  chart_measurements: ["measurement", "subject"],
  make_intake_link: ["domain", "fields_brief"],
  create_list: ["title"],
  add_list_item: ["body"],
  manage_appointment: ["action", "title"],
  plan: ["title"],
  update_task: ["task_id", "progress"],
  task_note: ["task_id"],
  save_report: ["question"],
  write_document: ["title"],
  make_pdf: ["title", "report"],
  pronunciation: ["word", "action"],
  pad_read: ["name"],
  pad_write: ["name"],
  pad_edit: ["name"],
  pad_delete: ["name"],
  shared_pads: ["pad"],
  news_briefing: ["preset"],
  current_location: ["detail"],
  nearby_places: ["what"],
  navigate: ["to"],
  current_time: ["timezone"],
  tool_explain: ["name"],
  wait: ["reason", "seconds"],
  reminder: ["message", "action"],
  future_task: ["title", "action"],
  widget: ["name", "action"],
  // The expression itself is the "what" — a row reading `Worked out a number ·
  // (243.15 - 187.40) / 187.40 * 100` says exactly what was computed, which is the whole
  // point of routing arithmetic through a tool. `run_python`'s code is multi-line and
  // belongs in the expanded view, not on a collapsed row, so it opts out via NO_INLINE.
  calculate: ["expression"],
  location_history: ["subject"],
  location_query: ["place"],
  find_when_at: ["place"],
  time_at_place: ["place"],
  where_are_my_tiles: ["tile"],
  ring_tile: ["tile"],
  wifi_device_history: ["device"],
  where_is: ["subject"],
  save_place: ["name"],
  geocode_reverse: ["latitude", "longitude"],
  query_server_metrics: ["range"],
  panel_notify: ["title"],
  cast_to_tv: ["tv"],
  camera_look: ["camera"],
  camera_move: ["camera", "action", "direction"],
  camera_events: ["camera", "minutes", "outcome"],
  camera_say: ["camera", "text"],
  camera_listen: ["camera"],
  weather: ["location", "when"],
  weather_history: ["location", "start_date"],
  hurricane: ["location"],
  analyze_image: ["prompt"],
  generate_image: ["prompt"],
  generate_music: ["prompt"],
  make_loop: ["prompt"],
  edit_music: ["section", "style"],
  make_video: ["title", "recipe"],
  check_video: ["recipe"],
  generate_puppet: ["words"],
  edit_image: ["prompt"],
  analyze_stream: ["url"],
  compare_images: ["prompt"],
  fetch_image: ["url"],
  save_file: ["name", "url"],
  grab_frame: ["url", "question"],
  external_video: ["action", "query", "url", "channel_id"],
  show_external_video: ["url"],
  remove_external_video: ["url"],
  render_chart: ["title"],
  render_bars: ["title"],
  // A caption is given only on the call that shows the figure, so the row names the card.
  canvas: ["caption"],
  render_html: ["caption"],
  show_canvas: ["caption"],
  moltbook: ["action", "query", "name"],
  moltbook_post: ["submolt", "title"],
  moltbook_comment: ["content"],
  moltbook_social: ["action", "name"],
  moltbook_profile_update: ["bio"],
  jmolt_observe: ["action", "filename"],
  mc_player: ["gamertag"],
  // The Bedrock id ("mansion", "cherry_grove") is what "the nearest one" was.
  mc_locate: ["id"],
  // A spot is its coordinates; "around me" (none given) shows nothing.
  mc_what_is_at: ["x", "z"],
  mc_nearby: ["x", "z"],
  mc_find_block: ["blocks"],
  mc_find_mob: ["mob"],
  mc_find_item: ["items"],
  mc_find_villager: ["enchantment", "sells", "profession"],
  mc_find_pet: ["name", "kind", "gamertag"],
  // The card's label ("Woodland mansion") says what it shows; else what kind of thing.
  mc_show_map: ["label", "focus"],
  // A saved place's name is the destination; coordinates carry a label instead.
  mc_set_waypoint: ["place", "label"],
  // The block scanned for; a stop has none, and the label says enough.
  mc_tricorder_scan: ["block"],
  mc_place_save: ["name"],
  mc_place_remove: ["name"],
  mc_wormhole_aim: ["place"],
  // Narrowed to one player in the app; in game it's always the asker.
  mc_gates_beacons: ["player"],
  mc_transport: ["place"],
  bot_go: ["place", "player"],
  bot_collect: ["block"],
  bot_strip_mine: ["dir"],
  bot_craft: ["item"],
  bot_smelt: ["item"],
  bot_place: ["block"],
  bot_attack: ["mob"],
  bot_follow: ["player"],
  bot_say: ["text"],
  mc_replicator_program: ["target"],
  mc_command: ["command"],
  mc_server_action: ["action"],
  mc_worlds: ["slot"],
  mc_backups: ["slot"],
  mc_goals: ["status"],
  mc_goal_create: ["title", "item"],
  mc_goal_update: ["status", "title", "item"],
  mc_log: ["text"],
  mc_memory_add: ["text"],
  mc_memory_replace: ["text"],
  mc_memory_remove: ["text"],
};

// Tools with nothing legible to put on the row — every argument is an opaque id,
// a boolean, or a structured blob (or there are no arguments at all). An explicit
// opt-out, not an omission: the roster gate requires each tool to appear in
// exactly one of INLINE_ARGS / NO_INLINE.
const NO_INLINE: ReadonlySet<string> = new Set([
  // only image ids; the brief says how many were shown or how big the zoom was
  "view_images",
  // takes no arguments — there is only one radio to release
  "sdr_stop",
  // takes no arguments: it reports the box's image and music models
  "generation_models",
  // a track's id says nothing on its own; the brief carries how many lines were sung
  "track_lyrics",
  // a track's id; the brief says whether, and where, it goes silent
  "track_levels",
  // the same: only a track's id, and the brief carries its tempo and key
  "track_score",
  // a song's id or name; the brief says how many versions, or which one was kept
  "song_versions",
  // the console log's tail is a count, and the config read takes nothing
  "mc_server_log",
  "mc_server_config",
  // the player's saved places take no argument
  "mc_places",
  // a goal number says nothing on its own; the count in the brief is the row
  "mc_goal_progress",
  // the snippet is multi-line source; a collapsed row is the wrong place for it, and the
  // expanded view is where the code belongs
  "run_python",
  "read_note",
  "read_entity",
  // D15 injects the standing instructions into the prompt; the read takes no argument.
  "prefs_read",
  "read_wiki",
  "request_rebuild",
  "archivist_memory_read",
  "scratch_list",
  "time_left",
  "gmail_read",
  "gmail_archive",
  "gmail_label",
  "gmail_list_labels",
  "read_encounters",
  "read_list",
  "read_lists",
  "remove_list_item",
  "check_list_item",
  "read_appointment",
  "read_appointments",
  "read_plan",
  "read_artifact",
  "where_was_i",
  "nearby_now",
  "home_status",
  "device_status",
  "wifi_devices",
  "analyze_video",
  "video_assets",
  "read_video",
  "puppets",
  "video_status",
  "stop_video",
  "music_status",
  "stop_music",
  "watch_video",
  "crop_regions",
  "ocr",
  "read_pdf",
  "transcribe",
  "moltbook_vote",
  "spawn_subagent",
  "wait_subagents",
  "check_helpers",
  "decompose_research",
  // The bot digging to a block: its argument is bare coordinates, nothing to read.
  "bot_mine_to",
  // Minecraft reads with no argument, or only a number (days, a limit, a goal number)
  "bot_eat",
  "bot_respawn",
  "bot_stop",
  "bot_observe",
  "bot_look",
  "mc_server_status",
  "mc_players",
  "mc_play_history",
  "mc_world_info",
  "mc_log_read",
  "mc_memory_read",
  // The RPG reads name a character, campaign or game only by its number
  "rpg_characters",
  "rpg_campaigns",
  "rpg_game_log",
]);

// A tool not registered above (a future addition that missed the roster gate, or
// a synthetic step name) still tries the universally human-readable keys, first
// hit wins — a new tool degrades to a sensible inline rather than a bare row.
const FALLBACK_KEYS: readonly string[] = [
  "query",
  "url",
  "question",
  "name",
  "title",
  "place",
  "subject",
  "location",
  "filename",
  "action",
  "prompt",
];

// At most two pieces joined on the row, each clamped so a pasted note body can't
// swallow it (matches the backend child-trace clamp in agent/spawn.py).
const INLINE_PIECES = 2;
const INLINE_PIECE_LEN = 200;
// How many elements of a batched argument name themselves on the row before the rest
// become a "+N". The W3 note-ingest tools take ≤12 surfaces / ≤8 facts per call
// (TOOL_SURFACE.md), so a batch that printed every element would swallow the row.
const INLINE_BATCH = 3;
// The keys a batch ELEMENT is named by, first hit wins — the same "first legible key"
// rule FALLBACK_KEYS applies to a whole argument map, one level down.
const BATCH_ELEMENT_KEYS: readonly string[] = [
  "surface",
  "name",
  "subject",
  "question",
  "statement",
  "text",
  "value",
];

function scalarPiece(v: unknown): string | undefined {
  if (typeof v === "number") return String(v);
  if (typeof v !== "string" || !v.trim()) return undefined;
  const s = v.trim();
  return s.length > INLINE_PIECE_LEN ? `${s.slice(0, INLINE_PIECE_LEN)}…` : s;
}

// One element of a batched argument: a bare string, or the first legible field of an
// object (the batch shapes W2 measured are arrays of small objects).
function elementPiece(v: unknown): string | undefined {
  const scalar = scalarPiece(v);
  if (scalar) return scalar;
  if (v === null || typeof v !== "object" || Array.isArray(v)) return undefined;
  const o = v as Record<string, unknown>;
  for (const key of BATCH_ELEMENT_KEYS) {
    const piece = scalarPiece(o[key]);
    if (piece) return piece;
  }
  return undefined;
}

function inlinePiece(v: unknown): string | undefined {
  if (!Array.isArray(v)) return scalarPiece(v);
  const named = v.map(elementPiece).filter((p): p is string => p !== undefined);
  if (named.length === 0) return undefined;
  const shown = named.slice(0, INLINE_BATCH).join(", ");
  return named.length > INLINE_BATCH ? `${shown} +${named.length - INLINE_BATCH}` : shown;
}

// The JStream operation a call names: `op.type`, or the first of JStream's own `edits` batch.
function jstreamOp(args: unknown): string | undefined {
  if (args === null || typeof args !== "object") return undefined;
  const a = args as Record<string, unknown>;
  const op = a.op as Record<string, unknown> | undefined;
  if (op && typeof op.type === "string") return op.type;
  const edits = Array.isArray(a.edits) ? a.edits : [];
  const first = edits[0] as Record<string, unknown> | undefined;
  if (!first || typeof first.type !== "string") return undefined;
  return edits.length > 1 ? `${first.type} +${edits.length - 1}` : first.type;
}

// `jstream` is one umbrella over JStream's ~50 tools, so "scene · call" (its tool and
// action) said nothing about what a call did. The operation does: "scene.create",
// "schema · source.create", "3 calls · item.add, item.transform +1".
function jstreamInline(args: Record<string, unknown>): string | undefined {
  const action = typeof args.action === "string" ? args.action : "tools";
  if (action === "tools") return "list tools";
  if (action === "describe") {
    const ops = Array.isArray(args.ops) ? args.ops : [];
    const named = inlinePiece(ops.length > 0 ? ops : (args.op ?? args.tool));
    return named ? `schema · ${named}` : "schema";
  }
  if (action === "call" && Array.isArray(args.calls)) {
    const ops = args.calls.map((c) => {
      const call = (c ?? {}) as Record<string, unknown>;
      return jstreamOp(call.arguments) ?? scalarPiece(call.tool);
    });
    const listed = inlinePiece(ops.filter(Boolean));
    const n = args.calls.length;
    const count = `${n} call${n === 1 ? "" : "s"}`;
    return listed ? `${count} · ${listed}` : count;
  }
  if (action === "call") return jstreamOp(args.arguments) ?? scalarPiece(args.tool);
  return action;
}

// What a JControl call did: JControl's own tool ("screenshot", "mouse_click") and, for keys,
// the combo. The PC stays off: the result phrase on the right already names it.
function jcontrolInline(args: Record<string, unknown>): string | undefined {
  const tool = scalarPiece(args.tool);
  if (!tool) return scalarPiece(args.action);
  return tool === "key_press" ? [tool, scalarPiece(args.keys)].filter(Boolean).join(" ") : tool;
}

function inlineArg(name: string, args: Record<string, unknown> | undefined): string | undefined {
  if (!args || NO_INLINE.has(name)) return undefined;
  if (name === "jstream") return jstreamInline(args);
  if (name === "jcontrol") return jcontrolInline(args);
  const keys = INLINE_ARGS[name];
  const pieces: string[] = [];
  for (const key of keys ?? []) {
    const piece = inlinePiece(args[key]);
    if (piece) pieces.push(piece);
    if (pieces.length === INLINE_PIECES) break;
  }
  if (pieces.length > 0) return pieces.join(" · ");
  if (keys) return undefined;
  for (const key of FALLBACK_KEYS) {
    const piece = inlinePiece(args[key]);
    if (piece) return piece;
  }
  return undefined;
}

// "- note <id> [<domain>] <YYYY-MM-DD>: <snippet>"
const SEARCH_LINE = /^- note (\S+) \[(\w+)\] \d{4}-\d{2}-\d{2}: (.*)$/;
// "note <id> [<domain>] <YYYY-MM-DD>" then body on following lines
const NOTE_HEAD = /^note (\S+) \[(\w+)\] \d{4}-\d{2}-\d{2}/;

const stripMarks = (s: string): string => s.replace(/<\/?mark>/g, "").trim();

function searchSources(summary: string): SourceRef[] {
  const out: SourceRef[] = [];
  for (const line of summary.split("\n")) {
    const m = SEARCH_LINE.exec(line);
    if (m?.[1] && m[2]) out.push({ noteId: m[1], domain: m[2], text: stripMarks(m[3] ?? "") });
  }
  return out;
}

function noteSource(summary: string): SourceRef[] {
  const lines = summary.split("\n");
  const m = lines[0] ? NOTE_HEAD.exec(lines[0]) : null;
  if (!m?.[1] || !m[2]) return [];
  const body = lines.slice(1).find((l) => l.trim()) ?? "";
  return [{ noteId: m[1], domain: m[2], text: stripMarks(body) || "(empty note)" }];
}

/** The entities a step touched, each ONCE.
 *
 * The wire repeats them, by design on the backend's side: `close_reading` emits an
 * `EntityRef` per touched handle PER FACT (`graphwritetools._assert_one` returns
 * `[subject, object]` and the loop `refs.extend(touched)`), so eight facts about the
 * owner and his dog ship sixteen refs naming two entities. The write path has no reason
 * to care — `NoteConversationRepo.writes()` unions them into a set, which is why nothing
 * noticed — but every UI consumer does: `EntityChips` keys on `entity_id`, so repeats are
 * duplicate React keys and a chip wall that says "Boss" eight times, and the turn ledger
 * counted each repeat as another record created.
 *
 * First occurrence wins, which is well-defined: `created` is a property of the HANDLE and
 * a handle lives for the whole pass, so every ref for one entity within a step carries the
 * same value.
 *
 * DO NOT MOVE THIS TO THE BACKEND. The repeats are not waste there: `graphwritetools._ground`
 * hangs each committed statement on the refs of the fact it came from, and `loop._grounding_corpus`
 * reads those refs server-side, before the wire. Deduping upstream would keep the first ref
 * and drop the statements hanging on the rest — silently restoring the amber "unverified"
 * badge on every write past the first, which is the defect `_ground` exists to fix. The
 * duplication carries information right up to the point where it stops doing so, and that
 * point is here.
 */
function uniqueEntities(refs: EntityRef[] | undefined): EntityRef[] {
  if (refs === undefined || refs.length < 2) return refs ?? [];
  const seen = new Map<string, EntityRef>();
  for (const ref of refs) {
    if (!seen.has(ref.entity_id)) seen.set(ref.entity_id, ref);
  }
  return [...seen.values()];
}

/** `running` is whether the turn is still streaming: a call left without a result when its
 * turn ended (stopped, cut short) is not happening now, so it keeps the past tense. */
export function toolStep(t: ToolActivity, running = false): ToolStep {
  let sources: SourceRef[];
  if (t.sources && t.sources.length > 0) {
    // Structured from the result event — just strip search highlight marks.
    sources = t.sources.map((s) => ({ ...s, text: stripMarks(s.text) }));
  } else if (t.summary && t.name === "search") {
    sources = searchSources(t.summary);
  } else if (t.summary && t.name === "read_note") {
    sources = noteSource(t.summary);
  } else {
    sources = [];
  }
  const coder = isCoderTool(t.name);
  const todos = coderTodos(t.name, t.summary);
  const done = todos?.filter((e) => e.status === "completed").length ?? 0;
  const label = todos
    ? "Updated the plan"
    : coder
      ? coderLabel(t.name, coderCount(t.name, t.args), t.args)
      : stepLabel(t.name, t.result);
  return {
    id: t.id,
    name: t.name,
    ok: t.ok,
    label: running && t.ok === undefined ? presentTense(label) : label,
    inline: todos
      ? `${done} of ${todos.length} done`
      : coder
        ? coderInline(t.name, t.args) || undefined
        : inlineArg(t.name, t.args),
    ...(todos ? { todos } : {}),
    sources,
    webSources: t.webSources ?? [],
    entities: uniqueEntities(t.entities),
    facts: t.facts ?? [],
    truncated: t.truncated === true,
    args: t.args,
    summary: t.summary,
    result: t.result ?? (coder ? diffTotals(t.diffs) : undefined),
    view: t.view,
    ...(t.diffs?.length ? { diffs: t.diffs } : {}),
  };
}
