import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { onReadAloudSettings } from "../agent/readAloudBus";
import type { EngineEffortInfo, HomeNetSummary, LlmSettings, ReasoningEffort } from "../api/client";
import { closeTopModalLayer } from "../backLayers";
import { setEngineNavigator } from "../engineState";
import { DEBUG_CAUTION } from "./DebugAccessLine";
import { ServerSettingsScreen } from "./ServerSettingsScreen";

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The category or setting row titled exactly `title` (its value and warning follow it). The
 *  Voice category holds a Voice line: with both showing, the line is the one meant. */
function row(title: string): HTMLElement {
  let names = [...document.querySelectorAll(".sl-name")].filter((n) => n.textContent === title);
  if (names.length > 1) names = names.filter((n) => n.closest(".sl-line"));
  if (names.length !== 1) throw new Error(`${names.length} rows titled ${title}`);
  return names[0]?.closest("button") as HTMLElement;
}

/** The category row titled exactly `title`. */
function cat(title: string): HTMLElement {
  const names = [...document.querySelectorAll(".sl-cat > .sl-row .sl-name")].filter(
    (n) => n.textContent === title,
  );
  if (names.length !== 1) throw new Error(`${names.length} categories titled ${title}`);
  return names[0]?.closest("button") as HTMLElement;
}

/** The switch on a plain on/off's row: it flips in one tap and opens nothing. */
const sw = (title: string) => screen.getByRole("switch", { name: title });

/** Tap a row by its title, as the owner does. */
function tap(title: string) {
  fireEvent.click(row(title));
}

// The screen opens with every category closed; each test opens the category, then the
// setting, that holds what it checks.
function setup(category: string, ...lines: string[]) {
  render(<ServerSettingsScreen />);
  tap(category);
  for (const line of lines) tap(line);
}

// The screen loads the server-synced settings on mount; a stateful stub
// makes GET/PUT round-trip like the real /api/settings.
function stubSettingsFetch(
  opts: {
    answerVoice?: string;
    voices?: string[];
    voiceNames?: Record<string, string>;
    clones?: boolean;
    lexicon?: Record<string, string>;
    failPut?: boolean;
    g2p?: "misaki" | "espeak";
  } = {},
) {
  const state = {
    brainStream: false,
    brainReadAloud: false,
    brainAnswerVoice: opts.answerVoice ?? "kokoro-af_heart",
    engine: "piper" as "piper" | "native",
    speed: 1.0,
    pitch: 0,
    chorus: false,
    robot: false,
    lexicon: opts.lexicon ?? {},
    tavilyEnabled: true,
    tavilyKeySet: false,
    tavilyHealth: "ok",
    tavilyUsage: null as null | { used: number; limit: number | null; plan: string },
    tavilyUsageError: "",
    braveEnabled: true,
    braveKeySource: "none" as "stored" | "env" | "none",
    braveBudget: 900,
    braveUsed: 0,
    braveLastError: "",
    braveBlocked: "" as "" | "key_rejected" | "credit_spent",
    braveFailPut: false,
    redditClientId: "",
    redditSecret: false,
    callsign: null as string | null,
  };
  const boxVoices = opts.voices ?? ["kokoro-af_heart", "kokoro-am_michael", "kokoro-bf_emma"];
  const puts: unknown[] = [];
  const tavilyPuts: unknown[] = [];
  const bravePuts: unknown[] = [];
  let braveTests = 0;
  const redditPuts: unknown[] = [];
  const ttsUrls: string[] = [];
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input);
    // The read-aloud voice picker loads the box's installed Kokoro voices on mount.
    if (path === "/api/brain/voices") {
      return new Response(
        JSON.stringify({
          voices: boxVoices,
          names: opts.voiceNames ?? {},
          clones: opts.clones ?? false,
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        },
      );
    }
    // How to say a word reads the box's pronunciation (g2p) engine from the TTS health.
    if (path === "/api/brain/tts/health") {
      return new Response(
        JSON.stringify({
          kokoro_available: true,
          g2p: opts.g2p ?? "misaki",
          lexicon_entries: Object.keys(state.lexicon).length,
          voice_count: 3,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    // A voice sample renders a WAV via the api proxy — an empty audio blob is enough. Record the
    // request URL so a test can assert the owner's voice effects rode along.
    if (path.startsWith("/api/brain/tts")) {
      ttsUrls.push(path);
      return new Response(new Blob([], { type: "audio/wav" }), {
        status: 200,
        headers: { "Content-Type": "audio/wav" },
      });
    }
    // The calendar-feed section loads its config on mount; default to disabled.
    if (path.startsWith("/api/feed/appointments")) {
      return new Response(JSON.stringify({ enabled: false, token: null }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    // The debug-access section lists its tokens on mount; default to none.
    if (path.startsWith("/api/settings/debug-tokens")) {
      return new Response(JSON.stringify([]), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    // The Gmail (Archivist) section loads its status on mount; default disconnected.
    if (path.startsWith("/api/settings/gmail")) {
      return new Response(
        JSON.stringify({
          client_id_set: false,
          client_secret_set: false,
          refresh_token_set: false,
          connected: false,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    // The Reddit API key: a stateful stub; the test passes once both halves are saved.
    if (path === "/api/settings/reddit/test") {
      const ok = Boolean(state.redditClientId && state.redditSecret);
      return new Response(
        JSON.stringify({
          ok,
          detail: ok
            ? "Reddit accepted the key and returned a post."
            : "No Reddit client ID and secret are set.",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    if (path === "/api/settings/reddit") {
      if ((init?.method ?? "GET").toUpperCase() === "PUT") {
        const patch = JSON.parse(String(init?.body)) as { client_id?: string; secret?: string };
        redditPuts.push(patch);
        if (patch.client_id != null) state.redditClientId = patch.client_id;
        if (patch.secret != null) state.redditSecret = patch.secret !== "";
      }
      return new Response(
        JSON.stringify({
          client_id: state.redditClientId,
          secret_present: state.redditSecret,
          configured: Boolean(state.redditClientId && state.redditSecret),
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    // The Brave section: a stateful stub round-trips toggle, key and budget; a test counts.
    if (path === "/api/settings/brave/test") {
      braveTests += 1;
      state.braveUsed += 1;
      return new Response(
        JSON.stringify({
          ok: true,
          hits: 3,
          detail: "Brave answered with 3 result(s) — the key works.",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    if (path === "/api/settings/brave") {
      if ((init?.method ?? "GET").toUpperCase() === "PUT") {
        const patch = JSON.parse(String(init?.body)) as {
          enabled?: boolean;
          api_key?: string;
          monthly_budget?: number;
        };
        bravePuts.push(patch);
        if (state.braveFailPut) {
          return new Response(JSON.stringify({ detail: "database unavailable" }), {
            status: 503,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (patch.enabled != null) state.braveEnabled = patch.enabled;
        if (patch.monthly_budget != null) state.braveBudget = patch.monthly_budget;
        if (patch.api_key != null) state.braveKeySource = patch.api_key ? "stored" : "none";
      }
      const keyed = state.braveKeySource !== "none";
      return new Response(
        JSON.stringify({
          enabled: state.braveEnabled,
          key_present: keyed,
          key_source: state.braveKeySource,
          wired: true,
          effective:
            state.braveEnabled &&
            keyed &&
            state.braveUsed < state.braveBudget &&
            !state.braveBlocked,
          blocked: state.braveBlocked,
          budget: state.braveBudget,
          used_this_month: state.braveUsed,
          month: "2026-10",
          last_error: state.braveLastError,
          last_error_at: state.braveLastError ? "2026-10-04T12:00:00+00:00" : "",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    // The Tavily section loads/saves its status; a stateful stub round-trips the toggle + key.
    if (path === "/api/settings/tavily/test") {
      return new Response(
        JSON.stringify({ ok: true, detail: "Tavily read 512 chars — key works." }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    if (path === "/api/settings/tavily") {
      if ((init?.method ?? "GET").toUpperCase() === "PUT") {
        const patch = JSON.parse(String(init?.body)) as {
          enabled?: boolean;
          api_key?: string;
          clear_key?: boolean;
        };
        tavilyPuts.push(patch);
        if (patch.enabled != null) state.tavilyEnabled = patch.enabled;
        if (patch.clear_key) state.tavilyKeySet = false;
        else if (patch.api_key) state.tavilyKeySet = true;
      }
      return new Response(
        JSON.stringify({
          enabled: state.tavilyEnabled,
          key_set: state.tavilyKeySet,
          wired: true,
          effective: state.tavilyEnabled && state.tavilyKeySet,
          health: state.tavilyHealth,
          health_since: state.tavilyHealth === "ok" ? "" : "2026-10-03T15:00:00+00:00",
          health_detail:
            state.tavilyHealth === "quota"
              ? "Tavily's plan credit limit is used up (HTTP 432)"
              : "",
          usage: state.tavilyUsage && {
            ...state.tavilyUsage,
            paygo_used: 0,
            paygo_limit: 0,
            read_at: "2026-12-24T15:00:00+00:00",
          },
          usage_error: state.tavilyUsageError,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    if (path !== "/api/settings") {
      throw new Error(`Unexpected fetch: ${path}`);
    }
    if ((init?.method ?? "GET").toUpperCase() === "PUT") {
      if (opts.failPut) {
        // A transient save failure: record the attempt but persist nothing (the client should
        // surface the error and re-fetch, not silently keep the optimistic value).
        puts.push(JSON.parse(String(init?.body)));
        return new Response("boom", { status: 500 });
      }
      const body = JSON.parse(String(init?.body)) as {
        brain_llm_stream?: boolean;
        growbot_priority?: boolean;
        plans_auto_approve?: boolean;
        brain_read_aloud?: boolean;
        brain_answer_voice?: string;
        brain_read_aloud_engine?: "piper" | "native";
        brain_answer_speed?: number;
        brain_answer_pitch?: number;
        brain_answer_chorus?: boolean;
        brain_answer_robot?: boolean;
        pronunciation_lexicon?: Record<string, string>;
      };
      puts.push(body);
      if (typeof body.brain_llm_stream === "boolean") state.brainStream = body.brain_llm_stream;
      if (typeof body.brain_read_aloud === "boolean") state.brainReadAloud = body.brain_read_aloud;
      if (typeof body.brain_answer_voice === "string")
        state.brainAnswerVoice = body.brain_answer_voice;
      if (body.brain_read_aloud_engine) state.engine = body.brain_read_aloud_engine;
      if (typeof body.brain_answer_speed === "number") state.speed = body.brain_answer_speed;
      if (typeof body.brain_answer_pitch === "number") state.pitch = body.brain_answer_pitch;
      if (typeof body.brain_answer_chorus === "boolean") state.chorus = body.brain_answer_chorus;
      if (typeof body.brain_answer_robot === "boolean") state.robot = body.brain_answer_robot;
      // PUT replaces the whole map (REPLACE semantics), mirroring the backend.
      if (body.pronunciation_lexicon) state.lexicon = body.pronunciation_lexicon;
    }
    return new Response(
      JSON.stringify({
        owner_callsign: state.callsign,
        brain_llm_stream: state.brainStream,
        brain_read_aloud: state.brainReadAloud,
        brain_answer_voice: state.brainAnswerVoice,
        brain_read_aloud_engine: state.engine,
        brain_answer_speed: state.speed,
        brain_answer_pitch: state.pitch,
        brain_answer_chorus: state.chorus,
        brain_answer_robot: state.robot,
        pronunciation_lexicon: state.lexicon,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return {
    puts,
    tavilyPuts,
    bravePuts,
    braveTests: () => braveTests,
    redditPuts,
    state,
    ttsUrls,
  };
}

beforeEach(() => {
  localStorage.clear();
  stubSettingsFetch();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ServerSettingsScreen categories", () => {
  it("opens with every category closed, sorted under the three headings", () => {
    render(<ServerSettingsScreen />);
    for (const heading of ["Running the box", "The assistant", "Who can reach it"]) {
      expect(screen.getByRole("heading", { name: new RegExp(`^${heading}`) })).toBeInTheDocument();
    }
    for (const name of [
      "Updates",
      "Engine & models",
      "Voice",
      "Wall display",
      "Assistant",
      "Web search",
      "Connections",
      "Network",
      "Access",
    ]) {
      const row = screen.getByRole("button", { name: new RegExp(`^${escapeRe(name)}`) });
      expect(row).toHaveAttribute("aria-expanded", "false");
    }
    expect(screen.queryByRole("button", { name: /^Weekly security refresh/ })).toBeNull();
  });

  it("opens a category in place, and only one at a time", () => {
    render(<ServerSettingsScreen />);
    tap("Updates");
    expect(sw("Weekly security refresh")).toBeInTheDocument();
    tap("Engine & models");
    expect(screen.queryByRole("switch", { name: "Weekly security refresh" })).toBeNull();
    expect(sw("GrowBot goes first")).toBeInTheDocument();
  });

  it("has no Background work category: GrowBot's priority sits with the engine", () => {
    render(<ServerSettingsScreen />);
    expect(screen.queryByRole("button", { name: /^Background work/ })).toBeNull();
  });

  it("opens on the category a link asked for", () => {
    render(<ServerSettingsScreen initialCategory="connections" />);
    expect(screen.getByRole("button", { name: /^Connections/ })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.getByRole("button", { name: /^Gmail \(Archivist\)/ })).toBeInTheDocument();
  });

  it("is no pushed page: there is no back layer to climb", () => {
    setup("Access");
    act(() => {
      expect(closeTopModalLayer()).toBe(false);
    });
  });
});

describe("ServerSettingsScreen wall display and read-aloud", () => {
  // Two switches over two flags: read-aloud also gates chat playback, so neither may move the
  // other flag.
  it("defaults both to Off and shows the wall without turning read-aloud on", async () => {
    const { puts } = stubSettingsFetch();
    setup("Wall display");
    await waitFor(() =>
      expect(sw("Show chats on the wall")).toHaveAttribute("aria-checked", "false"),
    );
    expect(screen.queryByRole("button", { name: "Show and speak" })).toBeNull();
    fireEvent.click(sw("Show chats on the wall"));
    await waitFor(() => expect(puts).toContainEqual({ brain_llm_stream: true }));
    expect(puts.every((p) => !("brain_read_aloud" in (p as object)))).toBe(true);
  });

  it("keeps chat read-aloud on while the wall stays off", async () => {
    const { state, puts } = stubSettingsFetch();
    state.brainReadAloud = true;
    setup("Voice");
    await waitFor(() => expect(sw("Read answers aloud")).toHaveAttribute("aria-checked", "true"));
    // Stream off with read-aloud on is the ordinary state: the wall reads Off.
    expect(row("Wall display")).toHaveTextContent("Off");
    tap("Wall display");
    fireEvent.click(sw("Show chats on the wall"));
    await waitFor(() => expect(puts).toContainEqual({ brain_llm_stream: true }));
    tap("Voice");
    fireEvent.click(sw("Read answers aloud"));
    await waitFor(() => expect(puts).toContainEqual({ brain_read_aloud: false }));
    expect(puts).toEqual([{ brain_llm_stream: true }, { brain_read_aloud: false }]);
  });

  it("turns read-aloud on alone, and tells the chat hook", async () => {
    const { puts } = stubSettingsFetch();
    const heard: unknown[] = [];
    const off = onReadAloudSettings((p) => heard.push(p));
    setup("Voice");
    await waitFor(() => expect(sw("Read answers aloud")).toHaveAttribute("aria-checked", "false"));
    fireEvent.click(sw("Read answers aloud"));
    await waitFor(() => expect(puts).toEqual([{ brain_read_aloud: true }]));
    expect(heard).toContainEqual({ brain_read_aloud: true });
    off();
  });

  // The no-login caution is about a choice, not something wrong: plain hint text under the
  // switch, never amber and never on a closed row (owner, 2026-12-24).
  it("keeps the no-login caution inside the opened category, off every closed row", async () => {
    const { state } = stubSettingsFetch();
    state.brainStream = true;
    render(<ServerSettingsScreen />);
    const category = row("Wall display");
    await waitFor(() => expect(category).toHaveTextContent("Showing chats"));
    expect(category).not.toHaveTextContent(/no login/);
    tap("Wall display");
    expect(sw("Show chats on the wall")).not.toHaveTextContent(/no login/);
    const caution = await screen.findByText(/That screen has no login/);
    expect(caution).toHaveClass("sl-hint");
    expect(document.querySelector(".sl-warn")).toBeNull();
  });

  // It is read before the one-tap switch is flipped, so it shows while the wall is still off.
  it("shows the no-login caution before Show is chosen", async () => {
    stubSettingsFetch();
    render(<ServerSettingsScreen />);
    await waitFor(() => expect(row("Wall display")).toHaveTextContent("Off"));
    tap("Wall display");
    expect(sw("Show chats on the wall")).toHaveAttribute("aria-checked", "false");
    expect(await screen.findByText(/That screen has no login/)).toHaveClass("sl-hint");
    expect(document.querySelector(".sl-warn")).toBeNull();
  });

  it("keeps read-aloud under Voice, apart from the wall", () => {
    setup("Voice");
    expect(sw("Read answers aloud")).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Show chats on the wall" })).toBeNull();
    tap("Wall display");
    expect(screen.queryByRole("switch", { name: "Read answers aloud" })).toBeNull();
  });
});

describe("ServerSettingsScreen speech-to-text", () => {
  it("offers no engine choice: Parakeet is the box's only one", async () => {
    stubSettingsFetch();
    setup("Voice");
    await screen.findByRole("button", { name: /^Voice engine/ });
    expect(screen.queryByText("Speech-to-text")).toBeNull();
    expect(screen.queryByRole("button", { name: "Whisper" })).toBeNull();
  });
});

describe("ServerSettingsScreen GrowBot priority toggle", () => {
  it("defaults to On and turns off on tap (PUTs growbot_priority: false)", async () => {
    const { puts } = stubSettingsFetch();
    setup("Engine & models");
    // The stub server omits the field, as an older box would: the switch shows the default.
    await waitFor(() => expect(sw("GrowBot goes first")).toHaveAttribute("aria-checked", "true"));
    fireEvent.click(sw("GrowBot goes first"));
    await waitFor(() => expect(puts).toContainEqual({ growbot_priority: false }));
  });
});

describe("ServerSettingsScreen auto-approve plans toggle", () => {
  it("lives under Assistant, not Web search", () => {
    stubSettingsFetch();
    setup("Web search");
    expect(screen.queryByRole("switch", { name: "Auto-approve plans" })).toBeNull();
  });

  it("defaults to Off and turns on on tap (PUTs plans_auto_approve: true)", async () => {
    const { puts } = stubSettingsFetch();
    setup("Assistant");
    // The stub server omits the field, as an older box would: the switch shows Off.
    await waitFor(() => expect(sw("Auto-approve plans")).toHaveAttribute("aria-checked", "false"));
    fireEvent.click(sw("Auto-approve plans"));
    await waitFor(() => expect(puts).toContainEqual({ plans_auto_approve: true }));
    // On, the caution is plain hint text under the switch, not amber on the row.
    expect(await screen.findByText(/talk it into new work/)).toHaveClass("sl-hint");
    expect(sw("Auto-approve plans")).not.toHaveTextContent(/talk it into new work/);
    tap("Assistant");
    expect(cat("Assistant")).not.toHaveTextContent(/talk it into new work/);
  });
});

describe("ServerSettingsScreen keep new chats", () => {
  it("reads forever from an older server and saves a default with its action", async () => {
    const { puts } = stubSettingsFetch();
    setup("Assistant", "Keep new chats");
    // Five choices: a list with the picked one checked, not a bar folded into a grid.
    const days = within(screen.getByRole("group", { name: "Keep new chats" }));
    await waitFor(() => expect(days.getByRole("radio", { name: "Forever" })).toBeChecked());
    expect(screen.queryByLabelText("When a new chat runs out")).not.toBeInTheDocument();
    fireEvent.click(days.getByRole("radio", { name: "90 days" }));
    await waitFor(() =>
      expect(puts).toContainEqual({ chat_retention_days: 90, chat_retention_action: "archive" }),
    );
    const then = within(screen.getByLabelText("When a new chat runs out"));
    fireEvent.click(then.getByRole("button", { name: "Delete it" }));
    await waitFor(() =>
      expect(puts).toContainEqual({ chat_retention_days: 90, chat_retention_action: "delete" }),
    );
    expect(screen.getByRole("button", { name: /^Keep new chats/ })).toHaveTextContent(
      "90 days · delete",
    );
  });
});

describe("ServerSettingsScreen Tavily web-fetch panel", () => {
  it("saves+tests a key (never echoing it) and toggles the tier off", async () => {
    const { tavilyPuts } = stubSettingsFetch();
    setup("Web search", "Tavily");

    // Loads enabled-but-keyless (the single-owner default): the status reads "No key".
    const status = await screen.findByLabelText("Tavily status");
    await waitFor(() => expect(status).toHaveTextContent("No key"));

    // Paste + "Save & test" → PUTs api_key then runs the probe; the field clears, status Active.
    const keyField = screen.getByLabelText("API key") as HTMLInputElement;
    fireEvent.change(keyField, { target: { value: "tvly-secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Save & test" }));
    await waitFor(() => expect(tavilyPuts).toContainEqual({ api_key: "tvly-secret" }));
    await waitFor(() => expect(status).toHaveTextContent("Active"));
    expect(keyField.value).toBe(""); // the key is never held/echoed in the field after save
    expect(await screen.findByText(/key works/)).toBeInTheDocument();

    // The switch is on; flipping it PUTs enabled:false (the instant, no-terminal kill switch).
    const toggle = screen.getByRole("switch", { name: "Enable Tavily" });
    expect(toggle).toHaveAttribute("aria-checked", "true");
    fireEvent.click(toggle);
    await waitFor(() => expect(tavilyPuts).toContainEqual({ enabled: false }));
  });
});

describe("ServerSettingsScreen Tavily health", () => {
  it("says plainly when the plan's credits are spent", async () => {
    const { state } = stubSettingsFetch();
    state.tavilyKeySet = true;
    state.tavilyHealth = "quota";
    setup("Web search", "Tavily");
    const status = await screen.findByLabelText("Tavily status");
    await waitFor(() => expect(status).toHaveTextContent("Out of credits"));
    const health = await screen.findByLabelText("Tavily health");
    expect(health).toHaveTextContent("credit limit is used up");
    expect(health).toHaveTextContent("using the box's own engines");
  });

  it("shows no warning while the key is healthy", async () => {
    const { state } = stubSettingsFetch();
    state.tavilyKeySet = true;
    setup("Web search", "Tavily");
    const status = await screen.findByLabelText("Tavily status");
    await waitFor(() => expect(status).toHaveTextContent("Active"));
    expect(screen.queryByLabelText("Tavily health")).toBeNull();
  });
});

describe("ServerSettingsScreen Tavily credits", () => {
  it("shows this cycle's credits the way Brave shows its month", async () => {
    const { state } = stubSettingsFetch();
    state.tavilyKeySet = true;
    state.tavilyUsage = { used: 27, limit: 1000, plan: "Researcher" };
    setup("Web search", "Tavily");
    const status = await screen.findByLabelText("Tavily status");
    await waitFor(() => expect(status).toHaveTextContent("27 of 1000"));
    expect(screen.getByLabelText("Tavily usage")).toHaveTextContent(
      "Used 27 of 1000 credits this billing cycle on the Researcher plan.",
    );
  });

  it("says why the credits could not be read, and keeps the status", async () => {
    const { state } = stubSettingsFetch();
    state.tavilyKeySet = true;
    state.tavilyUsageError = "Tavily could not be reached";
    setup("Web search", "Tavily");
    const status = await screen.findByLabelText("Tavily status");
    await waitFor(() => expect(status).toHaveTextContent("Active"));
    expect(screen.getByLabelText("Tavily usage")).toHaveTextContent(
      "Usage unavailable: Tavily could not be reached.",
    );
  });
});

describe("ServerSettingsScreen web search order", () => {
  it("names SearXNG first, and the closed row lists only engines that can answer", async () => {
    const { state } = stubSettingsFetch();
    state.tavilyKeySet = true;
    render(<ServerSettingsScreen />);
    const row = screen.getByRole("button", { name: /^Web search/ });
    await waitFor(() => expect(row).toHaveTextContent("SearXNG · Tavily"));
    tap("Web search");
    expect(screen.getByRole("heading", { name: /^Searched in this order/ })).toHaveTextContent(
      "The box's own SearXNG, then Brave, then Tavily.",
    );
    // Nothing to set: it reads, with no chevron, and doesn't open.
    expect(screen.getByText("Always on. Runs on the box, costs nothing.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^SearXNG/ })).toBeNull();
  });
});

describe("ServerSettingsScreen Reddit API panel", () => {
  it("saves and tests the app key without echoing the secret, then clears it", async () => {
    const { redditPuts } = stubSettingsFetch();
    setup("Web search", "Reddit");
    const status = await screen.findByLabelText("Reddit status");
    await waitFor(() => expect(status).toHaveTextContent("No key"));
    expect(screen.getByRole("link", { name: "reddit.com/prefs/apps" })).toHaveAttribute(
      "href",
      "https://www.reddit.com/prefs/apps",
    );
    const secret = screen.getByLabelText("Secret") as HTMLInputElement;
    expect(secret.type).toBe("password");
    fireEvent.change(screen.getByLabelText("Client ID"), { target: { value: " abc123 " } });
    fireEvent.change(secret, { target: { value: "s3cret" } });
    fireEvent.click(screen.getByRole("button", { name: "Save & test Reddit key" }));
    await waitFor(() =>
      expect(redditPuts).toContainEqual({ client_id: "abc123", secret: "s3cret" }),
    );
    expect(await screen.findByText(/Reddit accepted the key/)).toBeInTheDocument();
    await waitFor(() => expect(status).toHaveTextContent("Key saved"));
    expect(secret.value).toBe("");
    expect(secret.placeholder).toBe("•••••• (saved)");
    expect((screen.getByLabelText("Client ID") as HTMLInputElement).placeholder).toBe("abc123");

    fireEvent.click(screen.getByRole("button", { name: "Clear Reddit key" }));
    await waitFor(() => expect(redditPuts).toContainEqual({ client_id: "", secret: "" }));
    await waitFor(() => expect(status).toHaveTextContent("No key"));
  });
});

describe("ServerSettingsScreen Brave Search panel", () => {
  it("saves+tests a key without echoing it, and the test counts toward the budget", async () => {
    const { bravePuts, braveTests } = stubSettingsFetch();
    setup("Web search", "Brave Search");
    const status = await screen.findByLabelText("Brave status");
    await waitFor(() => expect(status).toHaveTextContent("No key"));
    expect(screen.getByLabelText("Brave usage")).toHaveTextContent("Used 0 of 900 this month.");
    expect(screen.getByRole("link", { name: "Brave dashboard" })).toHaveAttribute(
      "href",
      "https://api-dashboard.search.brave.com/app/keys",
    );

    const keyField = screen.getByLabelText("Brave API key") as HTMLInputElement;
    expect(keyField.type).toBe("password");
    fireEvent.change(keyField, { target: { value: "BSA-secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Save & test Brave key" }));
    await waitFor(() => expect(bravePuts).toContainEqual({ api_key: "BSA-secret" }));
    expect(await screen.findByText(/the key works/)).toBeInTheDocument();
    // Active, the closed value is the month's count against the budget.
    await waitFor(() => expect(status).toHaveTextContent("1 of 900"));
    await waitFor(() =>
      expect(screen.getByLabelText("Brave usage")).toHaveTextContent("Used 1 of 900 this month."),
    );
    expect(keyField.value).toBe("");
    expect(keyField.placeholder).toBe("•••••• (saved)");
    expect(braveTests()).toBe(1);
    expect(screen.getByText(/A test spends one real query/)).toBeInTheDocument();
  });

  it("toggles off, clears the key and saves a new budget", async () => {
    const { bravePuts, state } = stubSettingsFetch();
    state.braveKeySource = "stored";
    setup("Web search", "Brave Search");
    const status = await screen.findByLabelText("Brave status");
    await waitFor(() => expect(status).toHaveTextContent("0 of 900"));

    const budget = screen.getByLabelText("Monthly budget (queries)") as HTMLInputElement;
    fireEvent.change(budget, { target: { value: "500" } });
    fireEvent.blur(budget);
    await waitFor(() => expect(bravePuts).toContainEqual({ monthly_budget: 500 }));
    await waitFor(() =>
      expect(screen.getByLabelText("Brave usage")).toHaveTextContent("Used 0 of 500 this month."),
    );

    // Zero (no "unlimited") or junk snaps back and saves nothing.
    fireEvent.change(budget, { target: { value: "0" } });
    fireEvent.keyDown(budget, { key: "Enter" });
    await waitFor(() => expect(budget.value).toBe("500"));
    expect(bravePuts).not.toContainEqual({ monthly_budget: 0 });

    fireEvent.click(screen.getByRole("switch", { name: "Enable Brave" }));
    await waitFor(() => expect(bravePuts).toContainEqual({ enabled: false }));
    await waitFor(() => expect(status).toHaveTextContent("Off"));

    fireEvent.click(screen.getByRole("button", { name: "Clear Brave key" }));
    await waitFor(() => expect(bravePuts).toContainEqual({ api_key: "" }));
  });

  it("says when Brave refused the key, and shows a failed save", async () => {
    const { state } = stubSettingsFetch();
    state.braveKeySource = "stored";
    state.braveBlocked = "key_rejected";
    setup("Web search", "Brave Search");
    const status = await screen.findByLabelText("Brave status");
    await waitFor(() => expect(status).toHaveTextContent("Key rejected"));
    expect(screen.getByText(/resets on the 1st \(UTC\)/)).toBeInTheDocument();
    state.braveFailPut = true;
    fireEvent.click(screen.getByRole("switch", { name: "Enable Brave" }));
    expect(await screen.findByText(/Couldn't save: database unavailable/)).toBeInTheDocument();
  });

  it("saves a key while Brave is off and still runs the test", async () => {
    const { bravePuts, braveTests, state } = stubSettingsFetch();
    state.braveEnabled = false;
    setup("Web search", "Brave Search");
    const status = await screen.findByLabelText("Brave status");
    await waitFor(() => expect(status).toHaveTextContent("Off"));
    const save = screen.getByRole("button", { name: "Save & test Brave key" });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Brave API key"), { target: { value: "BSA-new" } });
    expect(save).toBeEnabled();
    fireEvent.click(save);
    await waitFor(() => expect(bravePuts).toContainEqual({ api_key: "BSA-new" }));
    await waitFor(() => expect(braveTests()).toBe(1));
  });

  it("says when the month's budget is reached and shows the last error", async () => {
    const { state } = stubSettingsFetch();
    state.braveKeySource = "env";
    state.braveBudget = 10;
    state.braveUsed = 10;
    state.braveLastError = "Brave rejected the API key (HTTP 401)";
    setup("Web search", "Brave Search");
    const status = await screen.findByLabelText("Brave status");
    await waitFor(() => expect(status).toHaveTextContent("Budget reached"));
    expect(await screen.findByLabelText("Brave health")).toHaveTextContent(
      "Brave rejected the API key (HTTP 401)",
    );
    const keyField = screen.getByLabelText("Brave API key") as HTMLInputElement;
    expect(keyField.placeholder).toBe("•••••• (from server config)");
    // An env key isn't the panel's to clear.
    expect(screen.getByRole("button", { name: "Clear Brave key" })).toBeDisabled();
  });
});

describe("ServerSettingsScreen read-aloud voice", () => {
  it("defaults to the Kokoro engine, listing the box's Kokoro voices (no Piper button)", async () => {
    const { puts } = stubSettingsFetch();
    setup("Voice", "Voice engine");
    const models = within(await screen.findByLabelText("Voice engine"));
    await waitFor(() =>
      expect(models.getByRole("button", { name: "Kokoro" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    expect(models.getByRole("button", { name: "Native" })).toBeInTheDocument();
    // Piper is gone — Kokoro is the only on-box model.
    expect(models.queryByRole("button", { name: "Piper" })).toBeNull();
    tap("Voice");
    const select = (await screen.findByLabelText("Kokoro voice")) as HTMLSelectElement;
    expect(within(select).getByRole("option", { name: "Heart · American F" })).toBeInTheDocument();
    expect(
      within(select).getByRole("option", { name: "Michael · American M" }),
    ).toBeInTheDocument();
    expect(within(select).getByRole("option", { name: "Emma · British F" })).toBeInTheDocument();
    fireEvent.change(select, { target: { value: "kokoro-am_michael" } });
    await waitFor(() => expect(puts).toContainEqual({ brain_answer_voice: "kokoro-am_michael" }));
    // The closed category names the engine and the voice.
    tap("Voice");
    expect(cat("Voice")).toHaveTextContent("Kokoro · Michael");
  });

  it("offers Qwen3 only while the box lists its voices", async () => {
    stubSettingsFetch();
    setup("Voice", "Voice engine");
    const models = within(await screen.findByLabelText("Voice engine"));
    await waitFor(() =>
      expect(models.getByRole("button", { name: "Kokoro" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    expect(models.queryByRole("button", { name: "Qwen3" })).toBeNull();
  });

  it("switches to Qwen3 with its first voice in one save, and lists only its voices", async () => {
    const { puts } = stubSettingsFetch({
      voices: ["kokoro-af_heart", "kokoro-am_michael", "qwen3-ryan", "qwen3-npu-ryan"],
    });
    setup("Voice", "Voice engine");
    const models = within(await screen.findByLabelText("Voice engine"));
    const qwen = await models.findByRole("button", { name: "Qwen3" });
    fireEvent.click(qwen);
    await waitFor(() => expect(puts).toContainEqual({ brain_answer_voice: "qwen3-ryan" }));
    tap("Voice");
    const select = (await screen.findByLabelText("Qwen3 voice")) as HTMLSelectElement;
    // Each speaker once; the chip is Runs on's.
    expect(
      within(select)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Ryan · English"]);
    expect(within(select).queryByRole("option", { name: "Heart · American F" })).toBeNull();
    const chip = within(screen.getByLabelText("Runs on"));
    expect(chip.getByRole("button", { name: "GPU" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(chip.getByRole("button", { name: "NPU" }));
    await waitFor(() => expect(puts).toContainEqual({ brain_answer_voice: "qwen3-npu-ryan" }));
    expect(select.value).toBe("qwen3-ryan");
    // No Base model on this box, so nothing offers to clone a voice.
    expect(screen.queryByText("Your voices")).toBeNull();
    tap("Voice");
    expect(cat("Voice")).toHaveTextContent("Qwen3 · Ryan");
  });

  it("lists cloned voices under their names and keeps the chip when one is picked", async () => {
    const id = "0b7e1f4a-3c2d-4e5f-8a9b-1c2d3e4f5a6b";
    const { puts } = stubSettingsFetch({
      voices: [
        "kokoro-af_heart",
        "qwen3-ryan",
        "qwen3-npu-ryan",
        `qwen3-clone-${id}`,
        `qwen3-npu-clone-${id}`,
      ],
      voiceNames: { [`qwen3-clone-${id}`]: "Dad", [`qwen3-npu-clone-${id}`]: "Dad" },
      clones: true,
      answerVoice: "qwen3-npu-ryan",
    });
    setup("Voice", "Voice");
    const select = (await screen.findByLabelText("Qwen3 voice")) as HTMLSelectElement;
    await waitFor(() =>
      expect(within(select).getByRole("option", { name: "Dad" })).toBeInTheDocument(),
    );
    expect(screen.getByText("Your voices")).toBeInTheDocument();
    fireEvent.change(select, { target: { value: `qwen3-clone-${id}` } });
    await waitFor(() =>
      expect(puts).toContainEqual({ brain_answer_voice: `qwen3-npu-clone-${id}` }),
    );
  });

  it("keeps a saved Kokoro voice selected on a box that doesn't list it", async () => {
    // brain_answer_voice is account-synced, but /tts/voices is per-box: the saved voice must
    // still show selected, so the selection stays visible and recoverable.
    stubSettingsFetch({
      answerVoice: "kokoro-af_sky",
      voices: ["kokoro-af_heart", "kokoro-am_michael"],
    });
    setup("Voice", "Voice");
    const sub = (await screen.findByLabelText("Kokoro voice")) as HTMLSelectElement;
    expect(sub.value).toBe("kokoro-af_sky");
    expect(within(sub).getByRole("option", { name: "Sky · American F" })).toBeInTheDocument();
  });

  it("broadcasts a voice change so the mounted chat read-aloud hook picks it up", async () => {
    // The chat hook (HomeScreen) never unmounts, so a save here must reach it over the bus.
    const seen: Array<Record<string, unknown>> = [];
    const off = onReadAloudSettings((p) => seen.push(p as Record<string, unknown>));
    stubSettingsFetch();
    setup("Voice", "Voice");
    const select = await screen.findByLabelText("Kokoro voice");
    fireEvent.change(select, { target: { value: "kokoro-am_michael" } });
    await waitFor(() => expect(seen).toContainEqual({ brain_answer_voice: "kokoro-am_michael" }));
    off();
  });

  it("switches to the Native engine and drops the on-box voice picker", async () => {
    const { puts } = stubSettingsFetch();
    setup("Voice", "Voice engine");
    const models = within(await screen.findByLabelText("Voice engine"));
    await waitFor(() =>
      expect(models.getByRole("button", { name: "Kokoro" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    fireEvent.click(models.getByRole("button", { name: "Native" }));
    await waitFor(() => expect(puts).toContainEqual({ brain_read_aloud_engine: "native" }));
    tap("Voice");
    expect(screen.queryByLabelText("Kokoro voice")).toBeNull();
    expect(row("Voice")).toHaveTextContent("Phone voice");
  });

  it("toggles the chorus and robot voice effects, persisting + broadcasting each", async () => {
    const seen: Array<Record<string, unknown>> = [];
    const off = onReadAloudSettings((p) => seen.push(p as Record<string, unknown>));
    const { puts } = stubSettingsFetch();
    setup("Voice", "Voice effects");
    const fx = within(await screen.findByLabelText("Voice character effects"));
    fireEvent.click(fx.getByRole("button", { name: "Chorus" }));
    await waitFor(() => expect(puts).toContainEqual({ brain_answer_chorus: true }));
    fireEvent.click(fx.getByRole("button", { name: "Robot" }));
    await waitFor(() => expect(puts).toContainEqual({ brain_answer_robot: true }));
    expect(seen).toContainEqual({ brain_answer_chorus: true });
    expect(seen).toContainEqual({ brain_answer_robot: true });
    expect(screen.getByRole("button", { name: /^Voice effects/ })).toHaveTextContent(
      "Chorus + robot",
    );
    off();
  });

  it("commits the reading-speed slider on release", async () => {
    const { puts } = stubSettingsFetch();
    setup("Voice", "Speed and pitch");
    const slider = await screen.findByLabelText("Reading speed");
    fireEvent.change(slider, { target: { value: "1.5" } });
    fireEvent.pointerUp(slider);
    await waitFor(() => expect(puts).toContainEqual({ brain_answer_speed: 1.5 }));
  });

  it("steps the pitch slider in quarter semitones and saves the fractional value", async () => {
    const { puts } = stubSettingsFetch();
    setup("Voice", "Speed and pitch");
    const slider = await screen.findByLabelText("Pitch");
    expect(slider).toHaveAttribute("step", "0.25");
    fireEvent.change(slider, { target: { value: "-1.75" } });
    expect(screen.getByText(/-1\.75 semitones/)).toBeInTheDocument();
    fireEvent.pointerUp(slider);
    await waitFor(() => expect(puts).toContainEqual({ brain_answer_pitch: -1.75 }));
  });

  it("offers no chorus/robot on the Native engine (on-box-only effects)", async () => {
    stubSettingsFetch();
    setup("Voice", "Voice engine");
    const models = within(await screen.findByLabelText("Voice engine"));
    await waitFor(() =>
      expect(models.getByRole("button", { name: "Kokoro" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    fireEvent.click(models.getByRole("button", { name: "Native" }));
    tap("Voice effects");
    expect(screen.queryByLabelText("Voice character effects")).toBeNull();
    expect(screen.getByRole("button", { name: /^Voice effects/ })).toHaveTextContent(
      "Box voices only",
    );
    // Speed still applies to the native voice, so its slider stays.
    tap("Speed and pitch");
    expect(screen.getByLabelText("Reading speed")).toBeInTheDocument();
  });

  it("surfaces a failed save and reconciles the control to the server (no silent revert)", async () => {
    // The reported "settings often don't take": a transient PUT failure used to be swallowed, so
    // the toggle looked set but reverted on the next load. Now it must show an error AND snap back.
    stubSettingsFetch({ failPut: true });
    setup("Voice", "Voice effects");
    const fx = within(await screen.findByLabelText("Voice character effects"));
    const chorus = fx.getByRole("button", { name: "Chorus" });
    await waitFor(() => expect(chorus).toBeEnabled());
    expect(chorus).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(chorus);
    // Optimistic: it shows on immediately…
    await waitFor(() => expect(chorus).toHaveAttribute("aria-pressed", "true"));
    // …then the PUT 500s → a sync error appears and the control reconciles back to off.
    await screen.findByText(/couldn't save/i);
    await waitFor(() => expect(chorus).toHaveAttribute("aria-pressed", "false"));
  });

  it("plays a voice sample through the owner's effects (speed/chorus/robot ride along)", async () => {
    const { ttsUrls } = stubSettingsFetch();
    setup("Voice", "Voice effects");
    const fx = within(await screen.findByLabelText("Voice character effects"));
    await waitFor(() => expect(fx.getByRole("button", { name: "Chorus" })).toBeEnabled());
    fireEvent.click(fx.getByRole("button", { name: "Chorus" }));
    fireEvent.click(fx.getByRole("button", { name: "Robot" }));
    tap("Voice");
    fireEvent.click(await screen.findByRole("button", { name: "Play sample" }));
    await waitFor(() => expect(ttsUrls).toHaveLength(1));
    const q = new URL(ttsUrls[0] ?? "", "http://x").searchParams;
    expect(q.get("speed")).toBe("1");
    expect(q.get("chorus")).toBe("1");
    expect(q.get("robot")).toBe("1");
  });

  it("opens the read-custom-text surface from the voice line", async () => {
    stubSettingsFetch();
    setup("Voice", "Voice");
    const open = await screen.findByRole("button", { name: "Read custom text" });
    fireEvent.click(open);
    // The overlay is mostly a text area, with Play + Export controls.
    expect(await screen.findByLabelText("Text to read aloud")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Play" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export audio" })).toBeInTheDocument();
    // Its back button closes it again.
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    await waitFor(() => expect(screen.queryByLabelText("Text to read aloud")).toBeNull());
  });

  it("renders a sample of the selected voice on tap", async () => {
    // Audio isn't implemented in jsdom — a stand-in captures play().
    const played: string[] = [];
    class FakeAudio {
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(src: string) {
        played.push(src);
      }
      play() {
        this.onended?.();
        return Promise.resolve();
      }
      pause() {}
    }
    vi.stubGlobal("Audio", FakeAudio);
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: () => "blob:x" });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: () => {} });
    setup("Voice", "Voice");
    const sample = await screen.findByRole("button", { name: "Play sample" });
    fireEvent.click(sample);
    await waitFor(() => expect(played).toHaveLength(1));
  });

  it("drops a stale sample error once the speed changes", async () => {
    class BrokenAudio {
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      play() {
        return Promise.reject(new Error("no audio"));
      }
      pause() {}
    }
    vi.stubGlobal("Audio", BrokenAudio);
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: () => "blob:x" });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: () => {} });
    stubSettingsFetch();
    setup("Voice", "Voice");
    fireEvent.click(await screen.findByRole("button", { name: "Play sample" }));
    expect(await screen.findByText("Couldn't play a sample.")).toBeInTheDocument();
    tap("Speed and pitch");
    const slider = screen.getByLabelText("Reading speed");
    fireEvent.change(slider, { target: { value: "1.5" } });
    fireEvent.pointerUp(slider);
    tap("Voice");
    await screen.findByRole("button", { name: "Play sample" });
    expect(screen.queryByText("Couldn't play a sample.")).toBeNull();
  });
});

describe("ServerSettingsScreen pronunciations", () => {
  it("renders the rows from pronunciation_lexicon and counts them on the line", async () => {
    stubSettingsFetch({
      lexicon: { Titusville: "Tight us ville", GIF: "jiff" },
    });
    setup("Voice");
    const line = screen.getByRole("button", { name: /^How to say a word/ });
    await waitFor(() => expect(line).toHaveTextContent("2 words"));
    tap("How to say a word");
    const pron = within(screen.getByLabelText("Pronunciations"));
    expect(pron.getByText("Titusville")).toBeInTheDocument();
    expect(pron.getByText("Tight us ville")).toBeInTheDocument();
    expect(pron.getByText("GIF")).toBeInTheDocument();
    expect(pron.getByText("jiff")).toBeInTheDocument();
  });

  it("adds a word, PUTting the full map including the new entry", async () => {
    const { puts } = stubSettingsFetch({ lexicon: { GIF: "jiff" } });
    setup("Voice");
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /^How to say a word/ })).toHaveTextContent(
        "1 word",
      ),
    );
    tap("How to say a word");
    fireEvent.click(screen.getByRole("button", { name: "Add a pronunciation" }));
    fireEvent.change(screen.getByLabelText("Word"), { target: { value: "Titusville" } });
    fireEvent.change(screen.getByLabelText("Say it like"), { target: { value: "Tight us ville" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(puts).toContainEqual({
        pronunciation_lexicon: { GIF: "jiff", Titusville: "Tight us ville" },
      }),
    );
  });

  it("deletes a word, PUTting the map without it", async () => {
    const { puts } = stubSettingsFetch({
      lexicon: { GIF: "jiff", Titusville: "Tight us ville" },
    });
    setup("Voice", "How to say a word");
    // The trash only arms the row; Delete is the second tap.
    fireEvent.click(await screen.findByRole("button", { name: "Delete Titusville" }));
    expect(puts.some((p) => "pronunciation_lexicon" in (p as object))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Delete Titusville" }));
    await waitFor(() => expect(puts).toContainEqual({ pronunciation_lexicon: { GIF: "jiff" } }));
  });

  it("shows the misaki engine line inside the opened line", async () => {
    stubSettingsFetch();
    setup("Voice", "How to say a word");
    expect(await screen.findByText(/Pronunciation engine: misaki/)).toBeInTheDocument();
  });

  // The word-to-sound step is not the Voice engine above it: under a Kokoro pick, "Voice
  // engine: espeak" read as the wrong voice (owner, 2026-12-24).
  it("names espeak as the pronunciation engine, never the voice engine", async () => {
    stubSettingsFetch({ g2p: "espeak" });
    setup("Voice", "How to say a word");
    expect(
      await screen.findByText(
        /Pronunciation engine: espeak \(basic\)\. Your spellings still apply/,
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Voice engine: espeak/)).toBeNull();
  });
});

describe("ServerSettingsScreen cut settings", () => {
  // Settings sweep W3: the browser agent has one loop and pictures are always fully read,
  // so neither has a line any more.
  it("has no Reading pictures or Browser agent line under Assistant", () => {
    stubSettingsFetch();
    setup("Assistant");
    expect(screen.queryByRole("button", { name: /Reading pictures/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Browser agent/ })).toBeNull();
  });
});

describe("ServerSettingsScreen calendar feed", () => {
  function json(body: unknown) {
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }

  function stubFeed() {
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path === "/api/settings") return json({});
      if (path === "/api/feed/appointments" && (init?.method ?? "GET").toUpperCase() === "GET") {
        return json({ enabled: false, token: null });
      }
      if (path === "/api/feed/appointments/rotate") {
        return json({ enabled: true, token: "secret-tok" });
      }
      return json({});
    });
    vi.stubGlobal("fetch", fetchMock);
  }

  it("turns the subscribe link on and shows the URL", async () => {
    stubFeed();
    setup("Connections");
    await waitFor(() => expect(sw("Calendar feed")).toHaveAttribute("aria-checked", "false"));
    fireEvent.click(sw("Calendar feed"));
    const url = (await screen.findByLabelText("Calendar feed URL")) as HTMLInputElement;
    expect(url.value).toContain("/api/feed/appointments.ics?token=secret-tok");
  });

  it("keeps its caution as a hint under the switch, off the closed Connections row", async () => {
    stubFeed();
    setup("Connections");
    await waitFor(() => expect(sw("Calendar feed")).toBeEnabled());
    fireEvent.click(sw("Calendar feed"));
    await screen.findByLabelText("Calendar feed URL");
    expect(screen.getByText(/health and finance included/)).toHaveClass("sl-hint");
    expect(sw("Calendar feed")).not.toHaveTextContent(/health and finance/);
    tap("Connections");
    expect(cat("Connections")).toHaveTextContent("Calendar");
    expect(cat("Connections")).not.toHaveTextContent(/health and finance/);
  });
});

describe("ServerSettingsScreen debug access", () => {
  function json(body: unknown, status = 200) {
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  }

  // A stateful stub for the debug-token endpoints (plus the settings/feed loads
  // the screen does on mount). `mintStatus` lets a test force the 409 path.
  function stubDebug(opts: { tokens?: unknown[]; mintStatus?: number; mintDetail?: string } = {}) {
    const tokens = opts.tokens ?? [];
    const deletes: string[] = [];
    const suspends: string[] = [];
    const resumes: string[] = [];
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (path === "/api/settings") return json({});
      if (path.startsWith("/api/feed/appointments")) return json({ enabled: false, token: null });
      if (path === "/api/settings/debug-tokens" && method === "GET") return json(tokens);
      if (path === "/api/settings/debug-tokens" && method === "POST") {
        if (opts.mintStatus) return json({ detail: opts.mintDetail ?? "off" }, opts.mintStatus);
        return json({ id: "t1", label: "Claude", expires_at: null, payload: "PASTE-ME" }, 201);
      }
      if (path.endsWith("/suspend") && method === "POST") {
        suspends.push(path.split("/").at(-2) ?? "");
        return new Response(null, { status: 204 });
      }
      if (path.endsWith("/resume") && method === "POST") {
        resumes.push(path.split("/").at(-2) ?? "");
        return new Response(null, { status: 204 });
      }
      if (path.startsWith("/api/settings/debug-tokens/") && method === "DELETE") {
        deletes.push(path.split("/").pop() ?? "");
        return new Response(null, { status: 204 });
      }
      if (path === "/api/jcode/external") return json([]);
      return json({});
    });
    vi.stubGlobal("fetch", fetchMock);
    return { deletes, suspends, resumes };
  }

  const tokenRow = (over: Record<string, unknown> = {}) => ({
    id: "abc",
    label: "Phone debug",
    created_at: "2026-06-22T00:00:00Z",
    expires_at: "2099-01-01T00:00:00Z",
    last_used_at: null,
    revoked_at: null,
    suspended_at: null,
    ...over,
  });

  const openDebug = () => setup("Access", "Debug access for Claude");

  it("mints a token and reveals the one-time payload", async () => {
    stubDebug();
    openDebug();
    fireEvent.click(await screen.findByRole("button", { name: "Mint token" }));
    const payload = (await screen.findByLabelText("Debug token payload")) as HTMLInputElement;
    expect(payload.value).toBe("PASTE-ME");
  });

  it("explains when debug access is disabled on the server", async () => {
    stubDebug({ mintStatus: 409 });
    openDebug();
    fireEvent.click(await screen.findByRole("button", { name: "Mint token" }));
    expect(await screen.findByText(/Debug access is off/)).toBeInTheDocument();
  });

  it("says why a token made where the box has no public address is refused", async () => {
    stubDebug({
      mintStatus: 422,
      mintDetail: "Set it in Server settings → Network → Links you share.",
    });
    openDebug();
    fireEvent.click(await screen.findByRole("button", { name: "Mint token" }));
    expect(await screen.findByText(/Server settings → Network/)).toBeInTheDocument();
  });

  it("counts live keys on the closed Access row, with the caution as a hint inside", async () => {
    stubDebug({ tokens: [tokenRow()] });
    render(<ServerSettingsScreen />);
    const access = screen.getByRole("button", { name: /^Access/ });
    await waitFor(() => expect(access).toHaveTextContent("1 debug key live"));
    tap("Access");
    const line = screen.getByRole("button", { name: /^Debug access for Claude/ });
    await waitFor(() => expect(line).toHaveTextContent("1 live"));
    expect(line).not.toHaveTextContent(DEBUG_CAUTION);
    tap("Debug access for Claude");
    expect(await screen.findByText(DEBUG_CAUTION)).toHaveClass("sl-hint");
  });

  // A live key is a choice the owner made, not something wrong: no amber on the closed row.
  it("puts no caution on the closed Access row while a key is live", async () => {
    stubDebug({ tokens: [tokenRow()] });
    render(<ServerSettingsScreen />);
    const access = screen.getByRole("button", { name: /^Access/ });
    await waitFor(() => expect(access).toHaveTextContent("1 debug key live"));
    expect(access).not.toHaveTextContent(DEBUG_CAUTION);
    expect(document.querySelector(".sl-warn")).toBeNull();
  });

  it("reads the live-key count again when Access folds", async () => {
    const tokens: unknown[] = [];
    stubDebug({ tokens });
    render(<ServerSettingsScreen />);
    const access = () => screen.getByRole("button", { name: /^Access/ });
    await waitFor(() => expect(access()).toHaveTextContent("No live keys"));
    tap("Access");
    // A key minted inside the category, as the Debug access line does.
    tokens.push(tokenRow());
    tap("Access");
    await waitFor(() => expect(access()).toHaveTextContent("1 debug key live"));
  });

  it("lists an active token and revokes it on a confirmed tap", async () => {
    const { deletes } = stubDebug({ tokens: [tokenRow()] });
    openDebug();
    expect(await screen.findByText("Phone debug")).toBeInTheDocument();
    const revoke = screen.getByRole("button", { name: "Revoke Phone debug" });
    fireEvent.click(revoke); // first tap arms the inline confirm
    fireEvent.click(screen.getByRole("button", { name: "Revoke Phone debug? Tap to confirm" }));
    await waitFor(() => expect(deletes).toEqual(["abc"]));
  });

  it("suspends an active token", async () => {
    const { suspends } = stubDebug({ tokens: [tokenRow()] });
    openDebug();
    const sw = await screen.findByRole("switch", { name: "Phone debug" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    fireEvent.click(sw);
    await waitFor(() => expect(suspends).toEqual(["abc"]));
  });

  it("resumes a suspended token", async () => {
    const { resumes } = stubDebug({
      tokens: [tokenRow({ suspended_at: "2026-06-22T01:00:00Z" })],
    });
    openDebug();
    // A suspended token's switch is off, and its meta line says so.
    const sw = await screen.findByRole("switch", { name: "Phone debug" });
    expect(sw).toHaveAttribute("aria-checked", "false");
    expect(screen.getByText(/^off · expires in/)).toBeInTheDocument();
    fireEvent.click(sw);
    await waitFor(() => expect(resumes).toEqual(["abc"]));
  });

  it("names a blank token for when it was made", async () => {
    const posts: unknown[] = [];
    stubDebug();
    const base = vi.mocked(fetch).getMockImplementation();
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (String(input) === "/api/settings/debug-tokens" && init?.method === "POST") {
        posts.push(JSON.parse(String(init.body)));
      }
      if (!base) throw new Error("no stub");
      return base(input, init);
    });
    openDebug();
    fireEvent.click(await screen.findByRole("button", { name: "7d" }));
    fireEvent.click(screen.getByRole("button", { name: "Mint token" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ ttl_hours: 168 });
    expect((posts[0] as { label: string }).label).toMatch(/^Claude · /);
  });

  it("revokes every live token after a confirmed Revoke all", async () => {
    const { deletes } = stubDebug({
      tokens: [tokenRow({ id: "a", label: "One" }), tokenRow({ id: "b", label: "Two" })],
    });
    openDebug();
    expect(await screen.findByText("One")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Revoke all" }));
    fireEvent.click(screen.getByRole("button", { name: "Tap to revoke all" }));
    await waitFor(() => expect(deletes.sort()).toEqual(["a", "b"]));
  });

  it("lists only active/suspended tokens, hiding revoked and expired ones", async () => {
    stubDebug({
      tokens: [
        tokenRow({ id: "a", label: "Active one" }),
        tokenRow({ id: "s", label: "Suspended one", suspended_at: "2026-06-22T01:00:00Z" }),
        tokenRow({ id: "r", label: "Revoked one", revoked_at: "2026-06-22T00:00:00Z" }),
        tokenRow({ id: "e", label: "Expired one", expires_at: "2000-01-01T00:00:00Z" }),
      ],
    });
    openDebug();
    expect(await screen.findByText("Active one")).toBeInTheDocument();
    expect(screen.getByText("Suspended one")).toBeInTheDocument();
    expect(screen.queryByText("Revoked one")).not.toBeInTheDocument();
    expect(screen.queryByText("Expired one")).not.toBeInTheDocument();
  });
});

describe("ServerSettingsScreen Gmail (Archivist)", () => {
  function json(body: unknown, status = 200) {
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  }

  // A stateful stub for the gmail credential endpoints (plus the other mount loads).
  function stubGmail() {
    const state = {
      client_id_set: false,
      client_secret_set: false,
      refresh_token_set: false,
      connected: false,
    };
    const puts: unknown[] = [];
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      if (path === "/api/settings") return json({});
      if (path.startsWith("/api/feed/appointments")) return json({ enabled: false, token: null });
      if (path.startsWith("/api/settings/debug-tokens")) return json([]);
      if (path === "/api/settings/gmail") {
        if ((init?.method ?? "GET").toUpperCase() === "PUT") {
          const body = JSON.parse(String(init?.body)) as Record<string, string>;
          puts.push(body);
          if (body.client_id) state.client_id_set = true;
          if (body.client_secret) state.client_secret_set = true;
        }
        return json(state);
      }
      return json({});
    });
    vi.stubGlobal("fetch", fetchMock);
    return { puts };
  }

  it("saves the client id and secret, with no refresh-token field", async () => {
    const { puts } = stubGmail();
    setup("Connections", "Gmail (Archivist)");
    const status = screen.getByLabelText("Gmail connection status");
    await waitFor(() => expect(status).toHaveTextContent("Not connected"));
    // Connect is the only way in (settings sweep W3).
    expect(screen.queryByLabelText(/Refresh token/)).toBeNull();

    fireEvent.change(screen.getByLabelText(/Client ID/), { target: { value: "cid" } });
    fireEvent.change(screen.getByLabelText(/Client secret/), { target: { value: "sec" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(status).toHaveTextContent("Credentials saved — not connected yet"));
    expect(puts).toEqual([{ client_id: "cid", client_secret: "sec" }]);
  });

  it("enables Connect once the client id + secret are saved (no token needed)", async () => {
    stubGmail();
    setup("Connections", "Gmail (Archivist)");
    const status = screen.getByLabelText("Gmail connection status");
    // Disconnected on load: Connect is disabled until credentials exist.
    await waitFor(() => expect(status).toHaveTextContent("Not connected"));
    const connect = () => screen.getByRole("button", { name: "Connect Gmail" });
    expect(connect()).toBeDisabled();

    // Save just the client id + secret (no refresh token) — the in-app path.
    fireEvent.change(screen.getByLabelText(/Client ID/), { target: { value: "cid" } });
    fireEvent.change(screen.getByLabelText(/Client secret/), { target: { value: "sec" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(status).toHaveTextContent("Credentials saved — not connected yet"));
    expect(connect()).toBeEnabled(); // ready to launch the OAuth consent
  });

  it("says how the Connect round trip went, and clears it off the address", async () => {
    stubGmail();
    window.history.replaceState(null, "", "/settings?gmail=connected");
    render(<ServerSettingsScreen initialCategory="connections" />);
    // No tap: the line opens itself, or the outcome would sit behind a folded row.
    expect(row("Gmail (Archivist)")).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByText("Gmail connected.")).toBeInTheDocument();
    expect(window.location.search).toBe("");
  });

  it("opens on a failed Connect too, and says so", async () => {
    stubGmail();
    window.history.replaceState(null, "", "/settings?gmail=error");
    render(<ServerSettingsScreen initialCategory="connections" />);
    expect(row("Gmail (Archivist)")).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByText(/Couldn't connect to Gmail/)).toBeInTheDocument();
  });

  it("leaves the Gmail line folded with no outcome on the address", () => {
    stubGmail();
    render(<ServerSettingsScreen initialCategory="connections" />);
    expect(row("Gmail (Archivist)")).toHaveAttribute("aria-expanded", "false");
  });
});

describe("Updates settings", () => {
  // The update toggles lived in the box's `.env`, which the owner has no terminal to
  // reach (CLAUDE.md #10); they belong in the PWA.
  function stubUpdates(opts: { failPut?: boolean } = {}) {
    const state: Record<string, boolean> = {
      base_image_refresh: true,
    };
    const puts: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        if (String(input) === "/api/settings" && init?.method === "PUT") {
          const body = JSON.parse(String(init.body)) as Record<string, boolean>;
          puts.push(body);
          if (opts.failPut) return new Response("boom", { status: 500 });
          Object.assign(state, body);
        }
        return new Response(JSON.stringify(String(input) === "/api/settings" ? state : {}), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }),
    );
    return { puts };
  }

  it("shows the server's state and turns the weekly security refresh off", async () => {
    const { puts } = stubUpdates();
    setup("Updates");
    await waitFor(() =>
      expect(sw("Weekly security refresh")).toHaveAttribute("aria-checked", "true"),
    );
    // The retired llama.cpp engine's rebuild switches are gone with it.
    expect(screen.queryByLabelText("Track newest llama.cpp")).toBeNull();
    expect(screen.queryByLabelText("Fast Qwen loads")).toBeNull();

    fireEvent.click(sw("Weekly security refresh"));

    await waitFor(() => expect(puts).toContainEqual({ base_image_refresh: false }));
    expect(sw("Weekly security refresh")).toHaveAttribute("aria-checked", "false");
    expect(screen.getByRole("button", { name: /^Updates/ })).toHaveTextContent(
      "Weekly refresh off",
    );
  });

  it("shows the defaults, still switchable, when the box can't be read", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => new Response("down", { status: 503 })),
    );
    setup("Updates");
    await waitFor(() =>
      expect(sw("Weekly security refresh")).toHaveAttribute("aria-checked", "true"),
    );
    expect(sw("Weekly security refresh")).toBeEnabled();
  });

  it("puts a switch back and says so when the save fails", async () => {
    stubUpdates({ failPut: true });
    setup("Updates");
    await waitFor(() =>
      expect(sw("Weekly security refresh")).toHaveAttribute("aria-checked", "true"),
    );

    fireEvent.click(sw("Weekly security refresh"));

    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't save that");
    expect(sw("Weekly security refresh")).toHaveAttribute("aria-checked", "true");
  });
});

describe("ServerSettingsScreen network", () => {
  function json(body: unknown, status = 200) {
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  }

  it("shows the share host closed, and saves the public address", async () => {
    const puts: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        if (path === "/api/owner-devices/public-url") {
          if (init?.method === "PUT") {
            const body = JSON.parse(String(init.body)) as { url: string };
            puts.push(body);
            return json({ url: body.url, env_url: "" });
          }
          return json({ url: "https://brain.example.com", env_url: "" });
        }
        if (path === "/api/owner-devices/enroll/subnet") return json({ subnet: "192.168.1.0/24" });
        // A box with no house DNS: the row falls back to the share host.
        if (path === "/api/home-network") return json({ detail: "no AdGuard" }, 503);
        return json({});
      }),
    );
    render(<ServerSettingsScreen />);
    const row = screen.getByRole("button", { name: /^Network/ });
    await waitFor(() => expect(row).toHaveTextContent("brain.example.com"));
    tap("Network");
    expect(screen.getByRole("button", { name: /^Home network/ })).toHaveTextContent(
      "192.168.1.0/24",
    );
    tap("Links you share");
    const input = screen.getByLabelText("Public address") as HTMLInputElement;
    expect(input.value).toBe("https://brain.example.com");
    fireEvent.change(input, { target: { value: "https://new.example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect(puts).toHaveLength(1);
    expect(row).toHaveTextContent("new.example.com");
  });
});

// ---- Moved in by the settings sweep W2: each control's tests came with it -------------------

function jsonRes(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Route = (
  path: string,
  method: string,
  body: unknown,
) => Response | undefined | Promise<Response | undefined>;

/** A box that answers `route`, and `{}` for every read the screen makes that a test ignores. */
function serveBox(route: Route) {
  const calls: { path: string; method: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ path, method, body });
      return (await route(path, method, body)) ?? jsonRes({});
    }),
  );
  return calls;
}

describe("Updates: what Update now includes (from Ops → Updates)", () => {
  function updates(server: boolean, phone: boolean, watch: boolean) {
    return {
      server: { sha: "abc", describe: "v1", built: "x", behind: 0, auto: server },
      phone: { version: 152, running: 150, auto: phone },
      watch: { version: 163, running: 163, auto: watch },
      wanted: false,
    };
  }

  it("shows each switch as the box has it and saves a pick to the box", async () => {
    const calls = serveBox((path) => {
      if (path === "/api/ops/updates") return jsonRes(updates(false, true, true));
      return undefined;
    });
    render(<ServerSettingsScreen />);
    const cat = screen.getByRole("button", { name: /^Updates/ });
    await waitFor(() => expect(cat).toHaveTextContent("Phone and watch included"));
    tap("Updates");
    expect(sw("Watch app")).toHaveAttribute("aria-checked", "true");
    expect(sw("The box")).toHaveAttribute("aria-checked", "false");
    expect(screen.getByText("Off: Update now leaves the box alone.")).toBeInTheDocument();
    fireEvent.click(sw("The box"));
    await waitFor(() =>
      expect(calls).toContainEqual({
        path: "/api/ops/updates/auto",
        method: "PUT",
        body: { target: "server", on: true },
      }),
    );
    expect(sw("The box")).toHaveAttribute("aria-checked", "true");
    expect(cat).toHaveTextContent("All included");
  });

  it("puts a switch the box would not save back, and says so", async () => {
    serveBox((path) => {
      if (path === "/api/ops/updates") return jsonRes(updates(true, true, true));
      if (path === "/api/ops/updates/auto") return jsonRes({ detail: "no" }, 500);
      return undefined;
    });
    setup("Updates");
    await waitFor(() => expect(sw("Watch app")).toHaveAttribute("aria-checked", "true"));
    fireEvent.click(sw("Watch app"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't save that");
    expect(sw("Watch app")).toHaveAttribute("aria-checked", "true");
  });

  it("says so, and offers no pick, when the box can't say", async () => {
    serveBox((path) =>
      path === "/api/ops/updates" ? jsonRes({ detail: "down" }, 503) : undefined,
    );
    setup("Updates");
    expect(
      await screen.findByText(/The box didn't say what Update now includes/),
    ).toBeInTheDocument();
    expect(sw("Phone app")).toBeDisabled();
  });
});

describe("Engine & models (from Ops → Engine, Models and the Context sheet)", () => {
  function fxInfo(over: Partial<EngineEffortInfo> = {}): EngineEffortInfo {
    return {
      label: "Gufo",
      model_label: "Qwen3.8 Flash-Next",
      active: true,
      levels: ["none", "low", "medium", "high"],
      model_default: "high",
      level: null,
      effective: "high",
      ...over,
    };
  }

  function llm(over: Partial<LlmSettings> = {}, info: EngineEffortInfo | null = fxInfo()) {
    return {
      providers: [],
      reasoning_efforts: ["none", "low", "medium", "high"],
      reasoning_default: "low",
      tasks: [],
      local_hosting_enabled: true,
      local_models: [],
      host_memory: null,
      free_ram: { fraction: 0.15, default: 0.15, override: null },
      auto_restore: true,
      ...(info ? { engine_efforts: { gufo: info } } : {}),
      ...over,
    } as LlmSettings;
  }

  interface Opts {
    refuse?: string;
    writeGate?: Promise<void>;
    failSettings?: boolean;
  }

  /** Serves the snapshot and applies each write the way the backend does, echoing it whole. */
  function stubEngine(seed: LlmSettings, opts: Opts = {}) {
    const info = seed.engine_efforts?.gufo;
    const refused = () => jsonRes({ detail: opts.refuse }, 422);
    return serveBox(async (path, method, body) => {
      if (path === "/api/settings/llm") return jsonRes(seed);
      if (path === "/api/settings/llm/engine-thinking/gufo" && info) {
        if (opts.writeGate) await opts.writeGate;
        if (opts.refuse) return refused();
        const { level } = body as { level: ReasoningEffort | null };
        info.level = level;
        info.effective = level ?? info.model_default ?? null;
        return jsonRes(seed);
      }
      if (path === "/api/settings/llm/engine-replay/gufo" && info) {
        if (opts.refuse) return refused();
        info.replay_reasoning = (body as { on: boolean }).on;
        return jsonRes(seed);
      }
      if (path === "/api/settings/llm/free-ram-fraction") {
        const { fraction } = body as { fraction: number | null };
        seed.free_ram = {
          fraction: fraction ?? seed.free_ram.default,
          default: seed.free_ram.default,
          override: fraction,
        };
        return jsonRes(seed);
      }
      if (path === "/api/settings/llm/auto-restore") {
        seed.auto_restore = (body as { enabled: boolean }).enabled;
        return jsonRes(seed);
      }
      if (path === "/api/settings" && method === "PUT" && opts.failSettings)
        return jsonRes({ detail: "boom" }, 500);
      return undefined;
    });
  }

  const puts = (calls: { path: string; method: string; body: unknown }[], path: string) =>
    calls.filter((c) => c.path === path && c.method === "PUT").map((c) => c.body);

  function deferred() {
    let release = () => {};
    const promise = new Promise<void>((resolve) => {
      release = resolve;
    });
    return { promise, release };
  }

  async function openThinking() {
    setup("Engine & models");
    await waitFor(() => expect(row("Thinking")).toBeInTheDocument());
    tap("Thinking");
    return within(screen.getByLabelText("Thinking"));
  }

  const pressed = (g: ReturnType<typeof within>) =>
    g.getAllByRole("button").find((b: HTMLElement) => b.getAttribute("aria-pressed") === "true")
      ?.textContent;

  it("offers one Thinking level, the model's default first, for every task", async () => {
    stubEngine(llm());
    const t = await openThinking();
    expect(t.getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Default",
      "Off",
      "Light",
      "Medium",
    ]);
    expect(pressed(t)).toBe("Default");
    expect(
      screen.getByText("Every task thinks as Qwen3.8 recommends. A chat's own pick still wins."),
    ).toBeInTheDocument();
  });

  it("sets the one level and shows what the box stored", async () => {
    const calls = stubEngine(llm());
    const t = await openThinking();
    fireEvent.click(t.getByRole("button", { name: "Light" }));
    await waitFor(() => expect(pressed(t)).toBe("Light"));
    expect(screen.getByText(/Every task thinks at light/)).toBeInTheDocument();
    expect(row("Thinking")).toHaveTextContent("Light");
    fireEvent.click(t.getByRole("button", { name: "Default" }));
    await waitFor(() => expect(pressed(t)).toBe("Default"));
    expect(puts(calls, "/api/settings/llm/engine-thinking/gufo")).toEqual([
      { level: "low" },
      { level: null },
    ]);
  });

  it("locks the pick while its write is out", async () => {
    const gate = deferred();
    stubEngine(llm(), { writeGate: gate.promise });
    const t = await openThinking();
    fireEvent.click(t.getByRole("button", { name: "Off" }));
    await waitFor(() => expect(t.getByRole("button", { name: "Medium" })).toBeDisabled());
    gate.release();
    await waitFor(() => expect(t.getByRole("button", { name: "Medium" })).toBeEnabled());
    expect(pressed(t)).toBe("Off");
  });

  it("keeps showing a stored level the model no longer offers", async () => {
    stubEngine(
      llm(
        {},
        fxInfo({ levels: ["none", "low", "medium"], model_default: "medium", level: "high" }),
      ),
    );
    const t = await openThinking();
    expect(pressed(t)).toBe("High");
  });

  it("shows the box's refusal under the pick and keeps the level", async () => {
    stubEngine(llm(), { refuse: "Gufo takes none, low; not 'high'" });
    const t = await openThinking();
    fireEvent.click(t.getByRole("button", { name: "Medium" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Gufo takes none, low");
    expect(pressed(t)).toBe("Default");
  });

  it("says a level set while the engine isn't serving waits for it", async () => {
    stubEngine(llm({}, fxInfo({ active: false })));
    const t = await openThinking();
    expect(screen.getByText(/Gufo isn't serving/)).toBeInTheDocument();
    expect(t.getByRole("button", { name: "Light" })).toBeEnabled();
  });

  it("names the model the engine serves in the replay line", async () => {
    stubEngine(
      llm(
        {},
        fxInfo({
          model_label: "Qwen4 35B-A3B · Q8 engram · vision + reasoning (Gufo engine)",
          replay_reasoning: true,
          replay_supported: true,
        }),
      ),
    );
    await openThinking();
    expect(
      screen.getByText("Qwen4 35B-A3B Q8 engram sees its own reasoning from earlier steps."),
    ).toBeInTheDocument();
  });

  it("says the engine's model when an older server names none", async () => {
    stubEngine(
      llm({}, fxInfo({ model_label: undefined, replay_reasoning: true, replay_supported: true })),
    );
    await openThinking();
    expect(
      screen.getByText("The engine's model sees its own reasoning from earlier steps."),
    ).toBeInTheDocument();
  });

  it("turns Keep earlier thinking off and back on", async () => {
    const calls = stubEngine(llm({}, fxInfo({ replay_reasoning: true, replay_supported: true })));
    await openThinking();
    const r = sw("Keep earlier thinking");
    expect(r).toHaveAttribute("aria-checked", "true");
    fireEvent.click(r);
    await waitFor(() => expect(r).toHaveAttribute("aria-checked", "false"));
    expect(screen.getByText(/without their thinking/)).toBeInTheDocument();
    fireEvent.click(r);
    await waitFor(() => expect(r).toHaveAttribute("aria-checked", "true"));
    expect(puts(calls, "/api/settings/llm/engine-replay/gufo")).toEqual([
      { on: false },
      { on: true },
    ]);
  });

  it("shows a refused replay write and keeps it as it was", async () => {
    stubEngine(llm({}, fxInfo({ replay_reasoning: true, replay_supported: true })), {
      refuse: "no levels for that engine",
    });
    await openThinking();
    fireEvent.click(sw("Keep earlier thinking"));
    expect(await screen.findByText(/no levels for that engine/)).toBeInTheDocument();
    expect(sw("Keep earlier thinking")).toHaveAttribute("aria-checked", "true");
  });

  it("locks replay where the template can't take it, and hides it for an older server", async () => {
    stubEngine(llm({}, fxInfo({ replay_reasoning: true, replay_supported: false })));
    const { unmount } = render(<ServerSettingsScreen />);
    tap("Engine & models");
    await waitFor(() => expect(row("Thinking")).toBeInTheDocument());
    expect(sw("Keep earlier thinking")).toBeDisabled();
    expect(screen.getByText(/so this changes nothing/)).toBeInTheDocument();
    unmount();
    stubEngine(llm());
    await openThinking();
    expect(screen.queryByRole("switch", { name: "Keep earlier thinking" })).toBeNull();
  });

  it("has no Thinking line for an older server that sends no engine levels", async () => {
    stubEngine(llm({}, null));
    setup("Engine & models");
    await waitFor(() => expect(row("Free memory to keep")).toBeInTheDocument());
    expect(screen.queryByText("Thinking")).toBeNull();
  });

  it("saves the free memory to keep, and picking the default clears it", async () => {
    const calls = stubEngine(llm());
    setup("Engine & models");
    await waitFor(() => expect(row("Free memory to keep")).toHaveTextContent("15%"));
    tap("Free memory to keep");
    const g = within(screen.getByLabelText("Free memory to keep"));
    expect(g.getByRole("button", { name: /15%/ })).toHaveTextContent("default");
    fireEvent.click(g.getByRole("button", { name: "25%" }));
    await waitFor(() => expect(row("Free memory to keep")).toHaveTextContent("25%"));
    fireEvent.click(g.getByRole("button", { name: /15%/ }));
    await waitFor(() =>
      expect(puts(calls, "/api/settings/llm/free-ram-fraction")).toEqual([
        { fraction: 0.25 },
        { fraction: null },
      ]),
    );
  });

  it("turns off bringing a moved-aside model back", async () => {
    // The owner has no terminal, so "stop loading models on your own" has to be a control —
    // it is the switch they reach for while diagnosing the box.
    const calls = stubEngine(llm());
    setup("Engine & models");
    await waitFor(() =>
      expect(sw("Bring a moved-aside model back")).toHaveAttribute("aria-checked", "true"),
    );
    fireEvent.click(sw("Bring a moved-aside model back"));
    await screen.findByText(/loads again only when a turn needs it/);
    expect(puts(calls, "/api/settings/llm/auto-restore")).toEqual([{ enabled: false }]);
  });

  it("hides the memory rules when on-box models are off", async () => {
    stubEngine(llm({ local_hosting_enabled: false }));
    setup("Engine & models");
    await waitFor(() => expect(row("Thinking")).toBeInTheDocument());
    expect(screen.queryByText("Free memory to keep")).toBeNull();
    expect(screen.queryByText("Bring a moved-aside model back")).toBeNull();
  });

  it("sets both compaction levels for every chat, and Default stores 0", async () => {
    const calls = stubEngine(llm());
    setup("Engine & models");
    await waitFor(() => expect(row("Compact long chats")).toHaveTextContent("Default · Default"));
    tap("Compact long chats");
    const force = screen.getByLabelText("Compact by itself at") as HTMLSelectElement;
    // A long-window model's levels are on offer, up to the box's 4M ceiling.
    const offered = [...force.options].map((o) => Number(o.value));
    expect(offered).toEqual(expect.arrayContaining([1536, 2048, 3072, 4096].map((k) => k * 1024)));
    expect(Math.max(...offered)).toBe(4096 * 1024);
    fireEvent.change(force, { target: { value: String(768 * 1024) } });
    expect(force.value).toBe(String(768 * 1024));
    expect(row("Compact long chats")).toHaveTextContent("Default · 768k");
    // Suggest offers nothing past the owner's own auto level.
    const suggest = screen.getByLabelText("Suggest compacting at") as HTMLSelectElement;
    expect(Math.max(...[...suggest.options].map((o) => Number(o.value)))).toBe(768 * 1024);
    fireEvent.change(force, { target: { value: "0" } });
    await waitFor(() =>
      expect(puts(calls, "/api/settings")).toEqual([
        { llm_compact_force_tokens: 768 * 1024 },
        { llm_compact_force_tokens: 0 },
      ]),
    );
  });

  it("puts a compaction level back and says so when the box refuses it", async () => {
    stubEngine(llm(), { failSettings: true });
    setup("Engine & models");
    await waitFor(() => expect(row("Compact long chats")).toHaveTextContent("Default · Default"));
    tap("Compact long chats");
    const force = screen.getByLabelText("Compact by itself at") as HTMLSelectElement;
    fireEvent.change(force, { target: { value: String(768 * 1024) } });
    expect(await screen.findByRole("alert")).toHaveTextContent("didn't take that");
    expect(force.value).toBe("0");
  });

  it("leaves switching the engine to Ops → Engine, one tap away", async () => {
    const ops = vi.fn();
    setEngineNavigator({ ops, models: vi.fn() });
    try {
      stubEngine(llm());
      setup("Engine & models", "Engine");
      fireEvent.click(screen.getByRole("button", { name: "Open Ops → Engine" }));
      expect(ops).toHaveBeenCalledOnce();
    } finally {
      setEngineNavigator(null);
    }
  });
});

describe("Network → Protection (from Home network)", () => {
  function summary(over: Partial<HomeNetSummary> = {}): HomeNetSummary {
    return {
      running: true,
      protection_enabled: true,
      resumes_in_s: 0,
      dns_addresses: [],
      version: "v0.107",
      queries: 0,
      blocked: 0,
      devices: [],
      top_blocked: [],
      top_queried: [],
      ...over,
    };
  }

  it("pauses blocking for 30 minutes and shows it paused", async () => {
    let now = summary();
    const calls = serveBox((path, _method, body) => {
      if (path === "/api/home-network") return jsonRes(now);
      if (path === "/api/home-network/protection") {
        now = summary({ protection_enabled: false, resumes_in_s: 1800 });
        void body;
        return jsonRes({ protection_enabled: false });
      }
      return undefined;
    });
    render(<ServerSettingsScreen />);
    const cat = screen.getByRole("button", { name: /^Network/ });
    await waitFor(() => expect(cat).toHaveTextContent("Ad blocking on"));
    tap("Network");
    tap("Block ads and trackers");
    const g = within(screen.getByLabelText("Ad blocking"));
    expect(g.getByRole("button", { name: "On" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(g.getByRole("button", { name: "Pause 30 min" }));
    await waitFor(() =>
      expect(row("Block ads and trackers")).toHaveTextContent("Paused · back in 30 min"),
    );
    expect(calls).toContainEqual({
      path: "/api/home-network/protection",
      method: "POST",
      body: { enabled: false, minutes: 30 },
    });
  });

  it("turns blocking straight back on from a pause", async () => {
    const calls = serveBox((path) => {
      if (path === "/api/home-network")
        return jsonRes(summary({ protection_enabled: false, resumes_in_s: 300 }));
      if (path === "/api/home-network/protection") return jsonRes({ protection_enabled: true });
      return undefined;
    });
    setup("Network");
    await waitFor(() =>
      expect(row("Block ads and trackers")).toHaveTextContent("Paused · back in 5 min"),
    );
    tap("Block ads and trackers");
    fireEvent.click(
      within(screen.getByLabelText("Ad blocking")).getByRole("button", { name: "On" }),
    );
    await waitFor(() =>
      expect(calls).toContainEqual({
        path: "/api/home-network/protection",
        method: "POST",
        body: { enabled: true, minutes: 0 },
      }),
    );
  });

  it("says why it can't change while the house's DNS isn't answering", async () => {
    serveBox((path) =>
      path === "/api/home-network" ? jsonRes({ detail: "house DNS unreachable" }, 503) : undefined,
    );
    setup("Network");
    await waitFor(() => expect(row("Block ads and trackers")).toHaveTextContent("Not answering"));
    tap("Block ads and trackers");
    expect(screen.getByText(/house DNS unreachable/)).toBeInTheDocument();
    expect(
      within(screen.getByLabelText("Ad blocking")).getByRole("button", { name: "Off" }),
    ).toBeDisabled();
  });

  it("says so when the box won't change it", async () => {
    serveBox((path) => {
      if (path === "/api/home-network") return jsonRes(summary());
      if (path === "/api/home-network/protection")
        return jsonRes({ detail: "AdGuard said no" }, 502);
      return undefined;
    });
    setup("Network");
    await waitFor(() => expect(row("Block ads and trackers")).toHaveTextContent("On"));
    tap("Block ads and trackers");
    fireEvent.click(
      within(screen.getByLabelText("Ad blocking")).getByRole("button", { name: "Off" }),
    );
    expect(
      await screen.findByText(/Couldn't change blocking: AdGuard said no/),
    ).toBeInTheDocument();
  });
});
