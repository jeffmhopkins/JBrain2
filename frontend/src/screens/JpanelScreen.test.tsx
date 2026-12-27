import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { JpanelScreen, durationText, whenText } from "./JpanelScreen";
import { forgetDrafts } from "./PanelNoticeComposer";

// The reader is a father on a phone at work and the senders are two four-year-olds, so
// the states this screen has to survive are not edge cases: a transcript that came back
// as nonsense, one that came back empty, and a twin who has not sent anything at all.

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const GARBLED =
  "and then and then the the dinosaur he goed in the the water but not the water the other one";

const THREADS = [
  {
    device_id: "panel-quorra",
    name: "Quorra",
    unplayed: 2,
    messages: [
      {
        id: "jp-1",
        from_name: "Quorra",
        to_name: "Dad",
        direction: "in",
        transcript: "There is a joke. There is a joke.",
        composed: "voice",
        duration_ms: 3400,
        created_at: new Date(Date.now() - 6 * 60_000).toISOString(),
        played_at: null,
      },
      {
        id: "jp-2",
        from_name: "Quorra",
        to_name: "Dad",
        direction: "in",
        transcript: "",
        composed: "voice",
        duration_ms: 1900,
        created_at: new Date(Date.now() - 24 * 60_000).toISOString(),
        played_at: null,
      },
      {
        id: "jp-3",
        from_name: "Quorra",
        to_name: "Dad",
        direction: "in",
        transcript: GARBLED,
        composed: "voice",
        duration_ms: 19_600,
        created_at: new Date(Date.now() - 190 * 60_000).toISOString(),
        played_at: new Date(Date.now() - 120 * 60_000).toISOString(),
      },
    ],
  },
  { device_id: "panel-mabel", name: "Mabel", unplayed: 0, messages: [] },
];

/** The fleet, as the Panels tab reads it. One row per UNIT: the box collapses a panel's
 *  flashes before this ever sees them. */
const PANELS = [
  {
    device_id: "panel-quorra",
    name: "the other one",
    role: "jpet",
    reported_at: new Date(Date.now() - 40_000).toISOString(),
    version: "0.2.99",
    age_s: 40,
    report: { screen: "awake" },
  },
  {
    device_id: "panel-desk",
    name: "Jeff",
    role: "display",
    reported_at: "",
    version: "",
    age_s: -1,
    report: {},
  },
];

const SENT = {
  id: "jp-sent-1",
  from_name: "Dad",
  to_name: "Quorra",
  direction: "out",
  transcript: "Five more minutes then teeth.",
  composed: "text",
  duration_ms: 3200,
  created_at: new Date().toISOString(),
  played_at: null,
};

/** What the children said to the pet, as `GET /jpanel/chats` serves it — KEYED TO THE SAME
 *  PANELS as the messages above, because that is the whole point of the merge: one child's
 *  afternoon, not two lists that happen to be about her. Timed between the messages so the
 *  order the thread comes out in is a real assertion rather than a coincidence. */
const CHATS = [
  {
    device_id: "panel-quorra",
    label: "Quorra",
    turns: [
      {
        id: "t1",
        heard: "why is the sky blue",
        reply: "Because the air scatters the blue light!",
        stt_ms: 900,
        llm_ms: 1200,
        tts_ms: 500,
        total_ms: 2600,
        created_at: new Date(Date.now() - 12 * 60_000).toISOString(),
      },
    ],
  },
  { device_id: "panel-mabel", label: "Mabel", turns: [] },
];

/** The requests each case cares about; everything else 404s, as a real box would. */

function box(
  opts: {
    threads?: unknown[];
    post?: () => Response;
    panels?: unknown[];
    rename?: (init?: RequestInit) => Response;
    revoke?: () => Response;
    appearance?: unknown;
    appearancePut?: (init?: RequestInit) => Response;
    settings?: unknown;
    settingsPut?: (sent: Record<string, unknown>) => Response;
    chats?: unknown[];
    clearChats?: (path: string) => Response;
    agent?: (path: string) => Response;
    agentPut?: (path: string, init?: RequestInit) => Response;
    notify?: (init?: RequestInit) => Response;
    notice?: (path: string) => Response;
    sent?: (path: string) => Response;
    withdraw?: (path: string) => Response;
  } = {},
) {
  return async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    if (path.startsWith("/api/jpanel/chats") && method === "GET") {
      return json({ panels: opts.chats ?? CHATS });
    }
    if (path.startsWith("/api/jpanel/chats") && method === "DELETE") {
      return opts.clearChats ? opts.clearChats(path) : json({ deleted: 2, kept: 0 });
    }
    if (path.startsWith("/api/jpanel/messages") && method === "GET") {
      return json({ panels: opts.threads ?? THREADS });
    }
    if (path === "/api/jpanel/messages" && method === "POST") {
      return opts.post ? opts.post() : json(SENT, 201);
    }
    if (/^\/api\/jpanel\/messages\/[^/]+\/played$/.test(path) && method === "POST") {
      return new Response(null, { status: 204 });
    }
    if (path === "/api/endpoint/status" && method === "GET") {
      return json({ panels: opts.panels ?? PANELS });
    }
    if (/^\/api\/jpanel\/panels\/[^/]+\/name$/.test(path) && method === "POST") {
      return opts.rename
        ? opts.rename(init)
        : json({ device_id: "panel-quorra", name: "Quorra", keys: 4 });
    }
    if (/^\/api\/endpoint\/panels\/[^/]+\/revoke$/.test(path) && method === "POST") {
      return opts.revoke ? opts.revoke() : json({ name: "Quorra", keys: 13 });
    }
    if (/^\/api\/endpoint\/panels\/[^/]+\/appearance$/.test(path)) {
      if (method === "PUT") {
        return opts.appearancePut
          ? opts.appearancePut(init)
          : json({ pet_name: "Pip", form: "robot" });
      }
      return json(opts.appearance ?? { pet_name: "", form: "ostrich" });
    }
    if (/^\/api\/endpoint\/panels\/[^/]+\/agent$/.test(path)) {
      if (method === "PUT") {
        return opts.agentPut ? opts.agentPut(path, init) : json(JSON.parse(String(init?.body)));
      }
      return opts.agent ? opts.agent(path) : json({ agent_access: false });
    }
    // The display's alarms (PanelAlarms.test.tsx covers them); an empty, settled list here.
    if (/^\/api\/endpoint\/panels\/[^/]+\/alarms$/.test(path) && method === "GET") {
      return json({ etag: "e0", alarms: [], max: 8, panel_etag: "e0", panel_seen_s: 5 });
    }
    if (path === "/api/panel/notify" && method === "POST") {
      return opts.notify ? opts.notify(init) : json({ id: "n-1", panel: "Jeff" }, 202);
    }
    if (path.startsWith("/api/panel/notify?") && method === "GET") {
      return opts.sent ? opts.sent(path) : json({ notices: [], kept_s: 604800 });
    }
    if (path === "/api/panel/notify/preview" && method === "POST") {
      return json({ detail: { reason: "image_unreadable" } }, 422);
    }
    if (/^\/api\/panel\/notify\/[^/]+\/withdraw$/.test(path) && method === "POST") {
      return opts.withdraw ? opts.withdraw(path) : json(NOTICE({ state: "withdrawn" }));
    }
    if (path.startsWith("/api/panel/notify/") && method === "GET") {
      return opts.notice
        ? opts.notice(path)
        : json({ id: "n-1", state: "answered", answer: "Got it" });
    }
    if (path === "/api/endpoint/settings") {
      if (method === "PUT") {
        const sent = JSON.parse(String(init?.body));
        return opts.settingsPut ? opts.settingsPut(sent) : json(sent);
      }
      return json(
        opts.settings ?? {
          volume: 70,
          mic_gain_db: 30,
          brightness: 255,
          debug_overlay: false,
          mic_agc: false,
          dim_percent: 25,
        },
      );
    }
    if (path === "/api/endpoint/ports") return json({ ports: [], flasher: true });
    if (path === "/api/endpoint/firmware") return json({ version: "0.2.0", url: "https://box/fw" });
    return new Response(null, { status: 404 });
  };
}

/** jsdom has no media pipeline, so playback is observed through the element it built. */
class FakeAudio {
  static built: FakeAudio[] = [];
  readonly src: string;
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  paused = false;
  constructor(src: string) {
    this.src = src;
    FakeAudio.built.push(this);
  }
  play(): Promise<void> {
    return Promise.resolve();
  }
  pause(): void {
    this.paused = true;
  }
}

/** jsdom has no IntersectionObserver. This one records what was observed and lets a case
 *  say "that row came into view", which is the only way to drive read-tracking here. */
class FakeObserver {
  static live: FakeObserver[] = [];
  readonly cb: IntersectionObserverCallback;
  readonly targets: Element[] = [];
  constructor(cb: IntersectionObserverCallback) {
    this.cb = cb;
    FakeObserver.live.push(this);
  }
  observe(el: Element): void {
    this.targets.push(el);
  }
  disconnect(): void {}
  /** Scroll every observed row into view. */
  showAll(): void {
    this.cb(
      this.targets.map((target) => ({ target, isIntersecting: true }) as IntersectionObserverEntry),
      this as unknown as IntersectionObserver,
    );
  }
}

/** The bubble a given transcript sits in. Every twin's messages share one accessible name,
 *  so indexing a list of play buttons would silently follow a different message the
 *  moment the thread grows; the transcript is what identifies a message here anyway. */
function rowFor(transcript: HTMLElement): HTMLElement {
  const row = transcript.closest(".jp-b");
  if (!row) throw new Error("transcript is not inside a message bubble");
  return row as HTMLElement;
}

/** Every line in the thread, in the order it is drawn. The ORDER is the assertion: a merge
 *  that sorted wrongly still renders a perfectly plausible-looking conversation. */
function threadText(): (string | null)[] {
  return Array.from(document.querySelectorAll(".jp-b-text")).map((e) => e.textContent);
}

describe("JpanelScreen messages", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    FakeAudio.built = [];
    FakeObserver.live = [];
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("Audio", FakeAudio);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("shows one child at a time, and says on the chip which of them is waiting", async () => {
    /* THE OWNER: *"a separate selection underneath the top ... that'll be the panel's names.
       So if I select tamsin or Quorra up there it should show those two as conversations."*

       What this replaced was every panel stacked down one page. The count rides the CHIP
       because "who is waiting on me?" has to be answerable without opening either of them —
       and it is the box's count, not one recounted from the rows on this page: a `limit` that
       truncated the thread must not quietly deflate the badge. */
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);

    const quorra = await screen.findByRole("tab", { name: /Quorra/ });
    expect(within(quorra).getByText("2")).toBeTruthy();
    expect(quorra.getAttribute("aria-selected")).toBe("true");

    const mabel = screen.getByRole("tab", { name: /Mabel/ });
    expect(within(mabel).queryByText(/\d/)).toBeNull();
    expect(mabel.getAttribute("aria-selected")).toBe("false");
    // One conversation is on screen, not both.
    expect(screen.queryByText("why is the sky blue")).toBeTruthy();
  });

  it("is the same control as the tabs, not something that resembles one", async () => {
    /* THE OWNER, on the row of pills this first shipped as: *"kid conversations are currently in
       some kind of pill, but it should be in the same kind of radio selection as the top
       selector."*

       Two controls answering the same kind of question — "which one of these?" — that look like
       two different kinds of thing is one decision the eye has to make twice. So the picker
       carries the tabs' own class rather than a copy of their appearance, and this asserts the
       SHARING rather than the result: a copied look passes a screenshot and then drifts the
       first time either one is touched. */
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);

    const picker = (await screen.findByRole("tab", { name: /Quorra/ })).parentElement;
    expect(picker?.classList.contains("jp-seg")).toBe(true);
    // And it is still its own row, so it can be moved without moving the tabs.
    expect(picker?.classList.contains("jp-who")).toBe(true);
    // The two are separate tablists: the tabs choose the kind of thing, this chooses whose.
    const tabs = screen.getByRole("tab", { name: "Panels" }).parentElement;
    expect(tabs).not.toBe(picker);
  });

  it("switches child, and a twin who has sent nothing is still someone you can message", async () => {
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);

    fireEvent.click(await screen.findByRole("tab", { name: /Mabel/ }));
    expect(screen.getByText(/Nothing from Mabel yet/)).toBeTruthy();
    // The composer is not conditional on there being a conversation already.
    expect(screen.getByLabelText("Message Mabel")).toBeTruthy();
    // And Quorra's thread went with her, rather than both being on screen at once.
    expect(screen.queryByText("There is a joke. There is a joke.")).toBeNull();
  });

  it("reads as one afternoon, in the order it happened", async () => {
    /* THE REASON THE TWO TABS BECAME ONE. What she asked the pet and what she sent her father
       are the same child's day, and they only mean anything in sequence. Both routes serve
       newest first; a conversation reads downwards. */
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);
    await screen.findByText("There is a joke. There is a joke.");

    expect(threadText()).toEqual([
      GARBLED,
      "No words came through — play it to hear what they said.",
      "why is the sky blue",
      "Because the air scatters the blue light!",
      "There is a joke. There is a joke.",
    ]);
  });

  it("says which of her words were said to the pet rather than to him", async () => {
    /* Without the label these are her words arriving in his conversation, and a parent
       scrolling quickly would reasonably read them as addressed to him. */
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);

    const asked = rowFor(await screen.findByText("why is the sky blue"));
    expect(asked.className).toContain("jp-b-ask");
    expect(within(asked).getByText("to the pet")).toBeTruthy();
    // The pet's answer is on HER side of the thread, not his: it is the other voice in her
    // room, and a machine's reply where his own words go would read as something he said.
    const answered = rowFor(screen.getByText("Because the air scatters the blue light!"));
    expect(answered.className).toContain("jp-b-reply");
    expect(answered.className).not.toContain("jp-b-me");
  });

  it("leads with the transcript and puts the player beside it, not over it", async () => {
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);

    // The garbled transcript is shown whole — it is the thing being read, and clipping it
    // would hide exactly the words that need squinting at.
    const row = rowFor(await screen.findByText(GARBLED));
    // Beside, not below: the play control shares the body row with the words.
    const body = within(row).getByText(GARBLED).parentElement;
    expect(body?.className).toContain("jp-b-row");
    expect(within(row).getByRole("button", { name: "Play Quorra's message" })).toBeTruthy();
  });

  it("says when the transcriber produced no words at all", async () => {
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);

    expect(await screen.findByText(/No words came through/)).toBeTruthy();
  });

  it("plays a message from its own audio route, and a second tap stops it", async () => {
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);

    const row = rowFor(await screen.findByText("There is a joke. There is a joke."));
    fireEvent.click(within(row).getByRole("button", { name: "Play Quorra's message" }));
    expect(FakeAudio.built[0]?.src).toBe("/api/jpanel/messages/jp-1/audio");

    const stop = within(row).getByRole("button", { name: "Stop playing" });
    fireEvent.click(stop);
    expect(FakeAudio.built[0]?.paused).toBe(true);
  });

  it("sends typed text, and the microphone yields while there is a draft", async () => {
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);

    const input = await screen.findByLabelText("Message Quorra");
    fireEvent.change(input, { target: { value: "Five more minutes then teeth." } });
    // ONE ACTION PER COMPOSE ROW. With words in the box the obvious thing is to send them,
    // and two live buttons side by side is the moment a parent taps the wrong one.
    expect(screen.queryByRole("button", { name: "Record a message for Quorra" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Send to Quorra" }));

    await waitFor(() => expect(screen.getByText("Five more minutes then teeth.")).toBeTruthy());
    const post = fetchMock.mock.calls.find((c) => (c[1]?.method ?? "GET") === "POST");
    expect(post?.[0]).toBe("/api/jpanel/messages");
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      to_device: "panel-quorra",
      text: "Five more minutes then teeth.",
    });
    // And it comes back once the draft is cleared, so the next thing said can be spoken.
    expect(await screen.findByRole("button", { name: "Record a message for Quorra" })).toBeTruthy();
  });

  it("clears a panel's history, and says what the box refused to delete", async () => {
    /* The owner: *"add a 'clear history' button per panel."*
     *
     * The box refuses to delete a message a child has not heard yet — JPANEL_PLAN.md §5, a
     * message nobody heard must not evaporate — so the clear is partial by design, and a
     * partial clear that says nothing is worse than one that refuses: the list afterwards has
     * to match what the owner expects to see. */
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (path.startsWith("/api/jpanel/messages") && method === "DELETE") {
        return json({ deleted: 7, kept: 1 });
      }
      return box()(input, init);
    });
    render(<JpanelScreen onClose={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: "Clear messages" }));
    expect(await screen.findByText(/Kept 1 Quorra hasn't heard yet/)).toBeTruthy();
    const del = fetchMock.mock.calls.find((c) => (c[1]?.method ?? "") === "DELETE");
    expect(String(del?.[0])).toBe("/api/jpanel/messages?device=panel-quorra");
  });

  it("names whose unheard messages a clear kept, per child", async () => {
    /* C9: her thread holds what her sister sent her, so what was kept is not always hers. */
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).startsWith("/api/jpanel/messages") && init?.method === "DELETE") {
        return json({
          deleted: 3,
          kept: 2,
          kept_for: [
            { device_id: "panel-mabel", name: "Mabel", kept: 1 },
            { device_id: "panel-quorra", name: "Quorra", kept: 1 },
          ],
        });
      }
      return box()(input, init);
    });
    render(<JpanelScreen onClose={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: "Clear messages" }));
    expect(
      await screen.findByText(
        "Cleared 3. Kept 1 Mabel hasn't heard yet and 1 Quorra hasn't heard yet — they'll stay until played.",
      ),
    ).toBeTruthy();
  });

  it("keeps the draft and fetches the panels again when the box no longer knows one", async () => {
    /* C2: a chip left over from a stale render. The box answers 404 before it synthesizes
       anything; the words stay in the box and the chips are fetched again. */
    fetchMock.mockImplementation(box({ post: () => json({ detail: "no such panel" }, 404) }));
    render(<JpanelScreen onClose={vi.fn()} />);

    const input = (await screen.findByLabelText("Message Quorra")) as HTMLInputElement;
    expect(input.maxLength).toBe(600);
    const lists = () =>
      fetchMock.mock.calls.filter(
        (c) => String(c[0]).startsWith("/api/jpanel/messages") && !c[1]?.method,
      ).length;
    const before = lists();
    fireEvent.change(input, { target: { value: "Bath time." } });
    fireEvent.click(screen.getByRole("button", { name: "Send to Quorra" }));

    expect(await screen.findByText(/Not sent — no such panel/)).toBeTruthy();
    await waitFor(() => expect(lists()).toBeGreaterThan(before));
    expect(input.value).toBe("Bath time.");
  });

  it("never lets a poll that left before a send remove the bubble it sent", async () => {
    /* C11, E3.7. A poll is in flight when the message goes; it answers afterwards with the
       thread as it was before the send. Painting it would take the bubble away again. */
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let release: (r: Response) => void = () => {};
    let gets = 0;
    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      if (path.startsWith("/api/jpanel/messages") && init?.method === "DELETE") {
        return json({ deleted: 0, kept: 0 });
      }
      if (path.startsWith("/api/jpanel/messages") && !init?.method && ++gets === 2) {
        return new Promise<Response>((resolve) => {
          release = resolve;
        });
      }
      return box()(input, init);
    });
    render(<JpanelScreen onClose={vi.fn()} />);

    // A clear refetches the lists: that is the poll left hanging.
    fireEvent.click(await screen.findByRole("button", { name: "Clear messages" }));
    await waitFor(() => expect(gets).toBe(2));

    fireEvent.change(screen.getByLabelText("Message Quorra"), {
      target: { value: "Five more minutes then teeth." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send to Quorra" }));
    await screen.findByText("Five more minutes then teeth.");

    await act(async () => {
      release(json({ panels: THREADS }));
    });
    expect(screen.getByText("Five more minutes then teeth.")).toBeTruthy();
  });

  it("leaves naming a panel to Device settings", async () => {
    // Moved to Device settings → Desk panels (DeskPanels.test.tsx carries the key count).
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);
    await screen.findByRole("button", { name: "Clear messages" });
    expect(screen.queryByRole("button", { name: "Rename" })).toBeNull();
  });

  it("does not clear when the confirm is declined", async () => {
    /* The one control here that destroys a child's words. Everything else on this surface is
       recoverable by waiting. */
    vi.spyOn(window, "confirm").mockReturnValue(false);
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Clear messages" }));
    expect(fetchMock.mock.calls.some((c) => (c[1]?.method ?? "") === "DELETE")).toBe(false);
  });

  it("keeps the whole conversation rather than collapsing it", async () => {
    /* This briefly showed only the newest outbound message, on a misreading of "we shouldn't
       just keep on piling up message after message". The owner corrected it: this is a
       CONVERSATION WINDOW — the fix for a long thread is a scroll cap and a clear button, not
       throwing away what was said. */
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);
    await screen.findByText("There is a joke. There is a joke.");
    const outbound = THREADS[0]?.messages.filter((m) => m.direction === "out") ?? [];
    for (const m of outbound) {
      if (m.transcript.trim()) expect(screen.getByText(m.transcript)).toBeTruthy();
    }
  });

  it("says whether what Dad sent has been heard", async () => {
    /* The status, which survived a misread requirement. This once ALSO collapsed the thread to
       the newest outbound row; the owner corrected that — it is a conversation window — so what
       remains is the part that was actually useful: for a message you sent, the only live
       question is whether the child has heard it, and that is what a parent opens this to find
       out at work. */
    let n = 0;
    fetchMock.mockImplementation(
      box({
        post: () => {
          n += 1;
          return json({ ...SENT, id: `sent-${n}`, transcript: "teeth please" }, 201);
        },
      }),
    );
    render(<JpanelScreen onClose={vi.fn()} />);

    const input = await screen.findByLabelText("Message Quorra");
    fireEvent.change(input, { target: { value: "teeth please" } });
    fireEvent.click(screen.getByRole("button", { name: "Send to Quorra" }));

    await waitFor(() => expect(screen.getByText("teeth please")).toBeTruthy());
    expect(screen.getAllByText(/Not heard yet/).length).toBeGreaterThan(0);
  });

  it("says when the box gave up delivering, rather than showing it as merely waiting", async () => {
    /* The two are identical in `played_at` and only one means something is wrong. A firmware
       bug once left a message undeliverable while a panel repeated it every thirty seconds
       (ROOM_ENDPOINT_PLAN.md §10.4cw); without this the owner would read that as a child who
       had not walked past their panel. */
    fetchMock.mockImplementation(
      box({
        threads: [
          {
            ...(THREADS[0] as object),
            messages: [{ ...SENT, played_at: null, undelivered: true }],
          },
        ],
      }),
    );
    render(<JpanelScreen onClose={vi.fn()} />);
    expect(await screen.findByText(/Couldn't be delivered/)).toBeTruthy();
    expect(screen.queryByText(/Not heard yet/)).toBeNull();
  });

  it("offers a microphone when there is nothing typed", async () => {
    /* THIS TEST USED TO ASSERT THE OPPOSITE, and the reversal is the point.
     *
     * `JPANEL_PLAN.md` §3b made the asymmetry binding — *"The panels never send text and
     * never read. The PWA never has to listen if it does not want to"* — and this file
     * enforced it by checking no recorder existed anywhere on the surface.
     *
     * The owner amended it: *"PWA should also be able to actually send audio, a voice
     * message, that have the option to send text that gets rendered."* The reason is the same
     * one `DAD_VOICE` exists for — a synthesized voice reading a father's words is not his
     * voice, and for a child who cannot read, the recording is the only version that carries
     * who it is from. The PWA still never has to LISTEN; it may now speak. */
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} />);
    expect(await screen.findByRole("button", { name: "Record a message for Quorra" })).toBeTruthy();
    // And the send button is not also live — one action per compose row.
    expect(screen.queryByRole("button", { name: "Send to Quorra" })).toBeNull();
  });

  it("keeps the words in the box when the send fails", async () => {
    fetchMock.mockImplementation(box({ post: () => json({ detail: "the box is busy" }, 503) }));
    render(<JpanelScreen onClose={vi.fn()} />);

    const input = await screen.findByLabelText("Message Quorra");
    fireEvent.change(input, { target: { value: "on my way home" } });
    fireEvent.click(screen.getByRole("button", { name: "Send to Quorra" }));

    expect(await screen.findByText(/the box is busy/)).toBeTruthy();
    expect((input as HTMLInputElement).value).toBe("on my way home");
  });

  describe("twin-to-twin post is not the owner's", () => {
    // THE OWNER, READING HIS OWN INBOX: *"my pwa is showing messages between the girls ... make
    // sure the pwa is correctly listing that it was tamsin to quorra, not kid to Dad."*
    //
    // The backend reported every panel-sent message as `in` — owner-relative, with no value for
    // the case where he is neither end — so a message between the two girls was drawn with only
    // its sender's name, exactly like one addressed to him, AND counted by the unplayed badge as
    // something HE had failed to deal with. `to_name` was already on the wire; nothing said the
    // message was not his, so nothing drew it.
    const BETWEEN = {
      id: "jp-between",
      from_name: "Tamsin",
      to_name: "Quorra",
      direction: "between",
      transcript: "I love you",
      composed: "voice",
      duration_ms: 3540,
      created_at: new Date().toISOString(),
      played_at: null,
    };

    it("names both girls, and is not the owner's to hear", async () => {
      fetchMock.mockImplementation(
        box({
          threads: [
            { device_id: "panel-quorra", name: "Quorra", unplayed: 0, messages: [BETWEEN] },
          ],
        }),
      );
      render(<JpanelScreen onClose={vi.fn()} />);

      // Both ends named, in the order it happened.
      expect(await screen.findByText("Tamsin → Quorra")).toBeTruthy();
      // And not his: an unplayed message between the girls must not wear the badge that means
      // the OWNER has something waiting.
      expect(document.querySelector("[data-unplayed]")).toBeNull();
    });

    it("still names only the sender on a message addressed to the owner", async () => {
      fetchMock.mockImplementation(box({}));
      render(<JpanelScreen onClose={vi.fn()} />);

      // His own inbox does not need telling that a message to him was to him. Scoped to the
      // message header, because the panel's own tab carries the same name.
      await screen.findByText("There is a joke. There is a joke.");
      const labels = Array.from(document.querySelectorAll(".jp-b-who")).map((e) => e.textContent);
      expect(labels.some((t) => t?.includes("→"))).toBe(false);
    });
  });
});

describe("JpanelScreen read tracking", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    FakeAudio.built = [];
    FakeObserver.live = [];
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("Audio", FakeAudio);
    vi.stubGlobal("IntersectionObserver", FakeObserver);
    fetchMock.mockImplementation(box());
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function played(): string[] {
    return fetchMock.mock.calls
      .filter((c) => (c[1]?.method ?? "GET") === "POST")
      .map((c) => String(c[0]))
      .filter((p) => p.endsWith("/played"));
  }

  it("clears a message once its row has actually been on screen — reading is enough", async () => {
    render(<JpanelScreen onClose={vi.fn()} />);
    await screen.findByText("There is a joke. There is a joke.");

    // Only the two unheard rows are watched: Dad's own text is not his to read, and a
    // message he has already heard is not waiting on him.
    const observer = FakeObserver.live[FakeObserver.live.length - 1];
    expect(observer?.targets).toHaveLength(2);
    await act(async () => observer?.showAll());

    await waitFor(() =>
      // Oldest first, because the thread reads downwards now: `jp-2` is 24 minutes old and
      // `jp-1` is six. The set is what matters, but the order is asserted rather than sorted
      // away — it is the one cheap check that the conversation is not being drawn backwards.
      expect(played()).toEqual([
        "/api/jpanel/messages/jp-2/played",
        "/api/jpanel/messages/jp-1/played",
      ]),
    );
  });

  it("reports a row once, however many polls redraw it", async () => {
    render(<JpanelScreen onClose={vi.fn()} />);
    await screen.findByText("There is a joke. There is a joke.");

    const observer = FakeObserver.live[FakeObserver.live.length - 1];
    await act(async () => observer?.showAll());
    await act(async () => observer?.showAll());

    await waitFor(() => expect(played()).toHaveLength(2));
  });

  it("clears a message the owner plays, even where nothing can see the row", async () => {
    // The fallback path: a browser with no IntersectionObserver still has a play button.
    vi.stubGlobal("IntersectionObserver", undefined);
    render(<JpanelScreen onClose={vi.fn()} />);

    const row = rowFor(await screen.findByText("There is a joke. There is a joke."));
    fireEvent.click(within(row).getByRole("button", { name: "Play Quorra's message" }));

    await waitFor(() => expect(played()).toEqual(["/api/jpanel/messages/jp-1/played"]));
  });

  it("keeps the last messages on screen when the refetch behind a mark fails", async () => {
    // A failed refetch is not evidence of an empty inbox — the words stay put and the
    // screen says what it is showing rather than blanking.
    let gets = 0;
    fetchMock.mockImplementation(async (input, init) => {
      const path = String(input);
      if (path.startsWith("/api/jpanel/messages") && (init?.method ?? "GET") === "GET") {
        gets += 1;
        if (gets > 1) throw new TypeError("Failed to fetch");
      }
      return box()(input, init);
    });
    render(<JpanelScreen onClose={vi.fn()} />);
    await screen.findByText("There is a joke. There is a joke.");

    const observer = FakeObserver.live[FakeObserver.live.length - 1];
    await act(async () => observer?.showAll());

    expect(await screen.findByText(/Showing what was last fetched/)).toBeTruthy();
    expect(screen.getByText("There is a joke. There is a joke.")).toBeTruthy();
  });

  it("does not report a message that was already heard", async () => {
    render(<JpanelScreen onClose={vi.fn()} />);

    // jp-3 carries a played_at, so playing it again is a re-listen, not news for the box.
    const row = rowFor(await screen.findByText(GARBLED));
    fireEvent.click(within(row).getByRole("button", { name: "Play Quorra's message" }));

    await waitFor(() => expect(FakeAudio.built).toHaveLength(1));
    expect(played()).toEqual([]);
  });
});

describe("JpanelScreen tabs", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockImplementation(box());
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("carries the flasher whole on its second tab", async () => {
    render(<JpanelScreen onClose={vi.fn()} />);

    fireEvent.click(screen.getByRole("tab", { name: "Flash" }));
    expect(await screen.findByText("Plug a panel into the box")).toBeTruthy();
    // jpanel owns the wrap and the back bar; the moved surface must not bring a second
    // Back that would close the wrong thing.
    expect(screen.getAllByRole("button", { name: "Back" })).toHaveLength(1);
  });

  it("opens straight on Flash for someone standing at the box with a board", async () => {
    render(<JpanelScreen onClose={vi.fn()} initialTab="flash" />);

    expect(await screen.findByText("Plug a panel into the box")).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Flash" }).getAttribute("aria-selected")).toBe("true");
  });

  it("closes to the launcher from its own back bar", () => {
    const onClose = vi.fn();
    render(<JpanelScreen onClose={onClose} />);

    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(onClose).toHaveBeenCalled();
  });
});

describe("message metadata", () => {
  it("dates anything older than a day, so an old message cannot read as today's", () => {
    const now = new Date("2026-09-22T17:00:00Z").getTime();
    expect(whenText(new Date(now - 30_000).toISOString(), now)).toBe("just now");
    expect(whenText(new Date(now - 6 * 60_000).toISOString(), now)).toBe("6m ago");
    expect(whenText(new Date(now - 5 * 3_600_000).toISOString(), now)).toBe("5h ago");
    expect(whenText(new Date(now - 3 * 86_400_000).toISOString(), now)).toMatch(/Sep 19/);
  });

  it("reads a duration as a listen length", () => {
    expect(durationText(3400)).toBe("3s");
    expect(durationText(19_600)).toBe("20s");
    expect(durationText(65_000)).toBe("1:05");
    // A message too short to round to a second is still a message, not "0s".
    expect(durationText(200)).toBe("1s");
  });
});

describe("the Panels tab", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function openPanels(): void {
    render(<JpanelScreen onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("tab", { name: "Panels" }));
  }

  it("leaves a panel's setup to Device settings, and points there", async () => {
    /* Moved to Device settings → Desk panels (owner 2026-12-24): naming, the pet, revoking, the
       shared knobs, alarms and each panel's settings. DeskPanels.test.tsx carries their cases. */
    fetchMock.mockImplementation(box());
    const onOpenSettings = vi.fn();
    render(<JpanelScreen onClose={vi.fn()} onOpenSettings={onOpenSettings} />);
    fireEvent.click(screen.getByRole("tab", { name: "Panels" }));
    expect(await screen.findByText("the other one")).toBeInTheDocument();
    for (const name of ["Rename", "Its pet", "Revoke"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    expect(screen.queryByLabelText(/Speaker volume/)).toBeNull();
    expect(screen.queryByRole("checkbox", { name: /Automatic microphone gain/ })).toBeNull();
    expect(screen.queryByRole("checkbox", { name: "Talks to the full Jerv and Dave" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Panel settings" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Open Desk panels settings" }));
    expect(onOpenSettings).toHaveBeenCalledWith();
  });

  it("keeps the age honest while the tab is left open", async () => {
    /* "12 min ago" was computed once, at mount, and then sat there. Leave the tab open and a
       panel that went silent an hour ago still reads as twelve minutes — the exact failure this
       screen exists to catch. Re-ASKING is the fix rather than counting up locally: `age_s` is
       computed on the box, because a phone that has been asleep disagrees with it by minutes. */
    vi.useFakeTimers();
    try {
      let age = 40;
      fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        if (String(input) === "/api/endpoint/status") {
          return json({ panels: [{ ...PANELS[0], age_s: age }, PANELS[1]] });
        }
        return box()(input, init);
      });
      openPanels();
      await vi.waitFor(() => screen.getByText("just now"));

      age = 3 * 60 * 60; // three hours of silence, which is well past "late"
      await act(async () => {
        vi.advanceTimersByTime(20_000);
      });

      expect(await vi.waitFor(() => screen.getByText("3 hours ago"))).toBeInTheDocument();
      // And the state is in WORDS, not only in the color on that timestamp.
      expect(screen.getByText("not reporting")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("marks a display, and says which panel has never reported", async () => {
    /* The exception earns the word: every panel in this house is a pet, so badging both would
       label every row with an answer nobody asked for. And "flashed but never reported" is a
       different fault from "reported and went quiet" — one was never provisioned against this
       box, the other was working and stopped. */
    fetchMock.mockImplementation(box());
    openPanels();
    expect(await screen.findByText("Jeff")).toBeInTheDocument();
    expect(screen.getByText("display")).toBeInTheDocument();
    expect(screen.getByText("never reported")).toBeInTheDocument();
  });
});

describe("the pet's half of the conversation", () => {
  /* THERE USED TO BE A TAB FOR THIS. `Chats` held what the children said to the pet — half of
     a child's afternoon — while `Messages` held the other half, and neither could be read in
     the order things happened. The owner asked for one conversation per child, so the tab is
     gone and its content is in the thread. What still has to hold is everything that tab was
     built for: the words are kept, they are attributed to the right child, and the owner can
     destroy them. */
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockImplementation(box());
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("no longer has a tab of its own", async () => {
    render(<JpanelScreen onClose={vi.fn()} />);
    await screen.findByText("why is the sky blue");
    expect(screen.queryByRole("tab", { name: "Chats" })).toBeNull();
  });

  it("shows what a child said and what the pet answered", async () => {
    render(<JpanelScreen onClose={vi.fn()} />);
    expect(await screen.findByText("why is the sky blue")).toBeTruthy();
    expect(screen.getByText("Because the air scatters the blue light!")).toBeTruthy();
  });

  it("gives a panel a chip even when the pet is all it has ever talked to", async () => {
    /* SHE WOULD NOT EXIST ON THIS SCREEN otherwise. A child who has never recorded a message
       for her father has no message thread at all, and a picker built from message threads
       alone would simply leave her off it. */
    fetchMock.mockImplementation(
      box({
        threads: [{ device_id: "panel-quorra", name: "Quorra", unplayed: 0, messages: [] }],
        chats: [
          { device_id: "panel-quorra", label: "Quorra", turns: [] },
          {
            device_id: "panel-quiet",
            label: "Wren",
            turns: [
              {
                id: "t9",
                heard: "do worms have ears",
                reply: "They feel the ground shaking instead!",
                stt_ms: 0,
                llm_ms: 0,
                tts_ms: 0,
                total_ms: 1200,
                created_at: new Date().toISOString(),
              },
            ],
          },
        ],
      }),
    );
    render(<JpanelScreen onClose={vi.fn()} />);

    fireEvent.click(await screen.findByRole("tab", { name: /Wren/ }));
    expect(screen.getByText("do worms have ears")).toBeTruthy();
  });

  it("clears the pet transcript on its own, and only for the child whose it is", async () => {
    /* A SEPARATE CONTROL FROM "Clear messages", although they now clear two halves of one
       visible thread. The messages are post between two people and the box refuses to destroy
       one a child has not heard; this is a record of what she said to a machine. One button
       for both would mean one press destroying both. */
    const cleared: string[] = [];
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fetchMock.mockImplementation(
      box({
        clearChats: (path) => {
          cleared.push(path);
          return json({ deleted: 1, kept: 0 });
        },
      }),
    );
    render(<JpanelScreen onClose={vi.fn()} />);
    await screen.findByText("why is the sky blue");

    fireEvent.click(screen.getByRole("button", { name: "Clear pet chat" }));
    await waitFor(() => expect(cleared).toEqual(["/api/jpanel/chats?device=panel-quorra"]));
    // Scoped to the child whose button it was, never the whole house — the route clears every
    // panel when `device` is omitted, so a missing query string is a silent disaster.
    expect(cleared[0]).toContain("device=");
  });

  it("does not clear it when the confirm is declined", async () => {
    const cleared: string[] = [];
    vi.spyOn(window, "confirm").mockReturnValue(false);
    fetchMock.mockImplementation(
      box({
        clearChats: (path) => {
          cleared.push(path);
          return json({ deleted: 1, kept: 0 });
        },
      }),
    );
    render(<JpanelScreen onClose={vi.fn()} />);
    await screen.findByText("why is the sky blue");

    fireEvent.click(screen.getByRole("button", { name: "Clear pet chat" }));
    expect(cleared).toEqual([]);
    expect(screen.getByText("why is the sky blue")).toBeTruthy();
  });

  it("keeps the transcript on screen when a refresh fails", async () => {
    render(<JpanelScreen onClose={vi.fn()} />);
    await screen.findByText("why is the sky blue");

    // A failed fetch on a train is not evidence the child said nothing, and blanking the
    // screen would be the one lie this surface must not tell.
    fetchMock.mockImplementation(async () => new Response("nope", { status: 500 }));
    expect(screen.getByText("why is the sky blue")).toBeTruthy();
  });
});

/** One notice as the box lists it; the composer's tests vary the state. */
function NOTICE(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: "n-1",
    device_id: "panel-desk",
    sender: "owner",
    title: "Did the package come?",
    body: "",
    choices: ["Yes", "No"],
    state: "queued",
    answer: null,
    created_at: new Date().toISOString(),
    delivered_at: null,
    shown_at: null,
    finished_at: null,
    hide_after_s: null,
    image: null,
    audio_ms: null,
    expires_at: null,
    ttl_s: 900,
    chime: true,
    kind: "question",
    ...over,
  };
}

describe("send to panel", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    forgetDrafts();
    fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  /** The composer's own footer: the card it opened from stays underneath, with its own button. */
  function foot() {
    return within(screen.getByRole("contentinfo"));
  }

  const openSettings = vi.fn();

  async function openComposer(): Promise<void> {
    openSettings.mockReset();
    render(<JpanelScreen onClose={vi.fn()} onOpenSettings={openSettings} />);
    fireEvent.click(screen.getByRole("tab", { name: "Panels" }));
    await screen.findByText("the other one");
    const buttons = await screen.findAllByRole("button", { name: "Send to panel" });
    expect(buttons).toHaveLength(1); // the owner's display only, never a pet panel
    fireEvent.click(buttons[0] as HTMLElement);
    await screen.findByRole("heading", { name: "Send to Jeff’s panel" });
  }

  /** A question alone: the one draft jsdom (no canvas) can carry all the way to the box. */
  async function askAndReview(): Promise<void> {
    await openComposer();
    fireEvent.click(screen.getByRole("tab", { name: /^Question/ }));
    fireEvent.click(screen.getByRole("switch", { name: "Ask a question" }));
    fireEvent.change(screen.getByPlaceholderText("Did the package come?"), {
      target: { value: "Did the package come?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Review" }));
    await screen.findByRole("heading", { name: "Review" });
  }

  it("takes a photo in its own full-screen camera, with the phone's camera one tap away", async () => {
    // A camera the page can ask for, refused: the viewfinder offers the phone's camera instead.
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: vi.fn(async () => Promise.reject(new Error("NotAllowedError"))) },
      configurable: true,
    });
    try {
      fetchMock.mockImplementation(box());
      await openComposer();
      fireEvent.click(screen.getByRole("button", { name: "Take photo" }));
      expect(screen.getByLabelText("Viewfinder")).toBeInTheDocument();
      const phone = screen.getByTestId("pn-phone-camera") as HTMLInputElement;
      const click = vi.spyOn(phone, "click").mockImplementation(() => {});
      fireEvent.click(await screen.findByRole("button", { name: "Use the phone camera" }));
      expect(click).toHaveBeenCalledTimes(1);
      expect(screen.queryByLabelText("Viewfinder")).toBeNull();
    } finally {
      Reflect.deleteProperty(navigator, "mediaDevices");
    }
  });

  it("lists what was sent to the display, with how each ended", async () => {
    const asked: string[] = [];
    fetchMock.mockImplementation(
      box({
        sent: (path) => {
          asked.push(path);
          return json({
            notices: [
              NOTICE({ id: "a", state: "answered", answer: "Yes" }),
              NOTICE({ id: "b", title: "Lunch?", choices: [], state: "dismissed", kind: "plain" }),
            ],
            kept_s: 604800,
          });
        },
      }),
    );
    render(<JpanelScreen onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("tab", { name: "Panels" }));
    expect(await screen.findByText("Sent to this panel")).toBeInTheDocument();
    expect(screen.getByText("Answered “Yes”")).toBeInTheDocument();
    expect(screen.getByText("Tapped away on the panel")).toBeInTheDocument();
    expect(asked).toEqual(["/api/panel/notify?device_id=panel-desk&limit=3"]);
  });

  it("will not reach Review with nothing to send", async () => {
    fetchMock.mockImplementation(box());
    await openComposer();
    expect(screen.getByText("The panel’s whole screen")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Review" }));
    expect(screen.getByRole("heading", { name: "Send to Jeff’s panel" })).toBeInTheDocument();
  });

  it("sends a question, then shows the tap that comes back", async () => {
    const sent: unknown[] = [];
    let reads = 0;
    fetchMock.mockImplementation(
      box({
        notify: (init) => {
          sent.push(JSON.parse(String(init?.body)));
          return json({ id: "n-1", panel: "Jeff" }, 202);
        },
        notice: () => {
          reads += 1;
          return json(
            reads === 1
              ? NOTICE()
              : reads === 2
                ? NOTICE({ state: "shown", delivered_at: "x", shown_at: new Date().toISOString() })
                : NOTICE({
                    state: "answered",
                    answer: "Yes",
                    finished_at: new Date().toISOString(),
                  }),
          );
        },
      }),
    );
    await askAndReview();
    // A question alone is the panel's own card, Yes / No by default.
    expect(screen.getByText("Waits for an answer")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "1 h" }));
    fireEvent.click(foot().getByRole("button", { name: "Send to panel" }));
    // Reads the box answers at once are paced two seconds apart, so this one waits a read longer.
    expect(
      await screen.findByText("Answered on the panel", undefined, { timeout: 4000 }),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Yes").length).toBeGreaterThan(0);
    expect(sent).toEqual([
      {
        device_id: "panel-desk",
        title: "Did the package come?",
        chime: true,
        choices: ["Yes", "No"],
        hide_after_s: 0,
        ttl_s: 3600,
      },
    ]);
  });

  it("keeps the draft and offers Try again when the box turns it away", async () => {
    fetchMock.mockImplementation(
      box({ notify: () => json({ detail: { reason: "quiet_hours", until: "06:30" } }, 409) }),
    );
    await askAndReview();
    fireEvent.click(foot().getByRole("button", { name: "Send to panel" }));
    expect(
      await screen.findByText("Not sent — it’s night hours on the panel until 06:30"),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    // The remedy is a switch in Device settings: the composer closes, the owner is sent to the
    // display's Notices, and the draft is kept for coming back.
    fireEvent.click(screen.getByRole("button", { name: "Device settings → Notices" }));
    expect(openSettings).toHaveBeenCalledWith("panel-desk");
    expect(screen.queryByRole("heading", { name: "Review" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send to panel" }));
    fireEvent.click(await screen.findByRole("tab", { name: /^Question/ }));
    expect(screen.getByPlaceholderText("Did the package come?")).toHaveValue(
      "Did the package come?",
    );
  });

  it("unsends a notice still on the panel", async () => {
    const withdrawn: string[] = [];
    fetchMock.mockImplementation(
      box({
        notice: () => json(NOTICE({ state: "shown", delivered_at: "x", shown_at: "x" })),
        withdraw: (path) => {
          withdrawn.push(path);
          return json(NOTICE({ state: "withdrawn", delivered_at: "x" }));
        },
      }),
    );
    await askAndReview();
    fireEvent.click(foot().getByRole("button", { name: "Send to panel" }));
    fireEvent.click(await screen.findByRole("button", { name: "Unsend" }));
    expect(await screen.findByText("Taken off the panel")).toBeInTheDocument();
    expect(withdrawn).toEqual(["/api/panel/notify/n-1/withdraw"]);
    expect(screen.queryByRole("button", { name: "Unsend" })).not.toBeInTheDocument();
  });

  it("shows how a notice ended when Unsend comes too late", async () => {
    let reads = 0;
    fetchMock.mockImplementation(
      box({
        notice: () => {
          reads += 1;
          return json(
            reads < 3
              ? NOTICE({ state: "shown", delivered_at: "x", shown_at: "x" })
              : NOTICE({ state: "dismissed", delivered_at: "x", shown_at: "x" }),
          );
        },
        withdraw: () => json({ detail: { reason: "already_finished", state: "dismissed" } }, 409),
      }),
    );
    await askAndReview();
    fireEvent.click(foot().getByRole("button", { name: "Send to panel" }));
    fireEvent.click(await screen.findByRole("button", { name: "Unsend" }));
    expect(await screen.findAllByText("Hidden without an answer")).not.toHaveLength(0);
  });

  it("lists the week and sends one again from it", async () => {
    const sent: unknown[] = [];
    fetchMock.mockImplementation(
      box({
        sent: () =>
          json({
            notices: [NOTICE({ id: "old", state: "expired", delivered_at: "x" })],
            kept_s: 604800,
          }),
        notify: (init) => {
          sent.push(JSON.parse(String(init?.body)));
          return json({ id: "n-2", panel: "Jeff" }, 202);
        },
        notice: () => json(NOTICE({ id: "n-2" })),
      }),
    );
    render(<JpanelScreen onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole("tab", { name: "Panels" }));
    fireEvent.click(await screen.findByRole("button", { name: "All sent" }));
    expect(await screen.findByText(/keeps each one 7 days/)).toBeInTheDocument();
    fireEvent.click(
      within(screen.getByRole("main")).getByRole("button", { name: /No answer in 15 min/ }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Send again" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toEqual({
      device_id: "panel-desk",
      title: "Did the package come?",
      body: "",
      choices: ["Yes", "No"],
      chime: true,
      hide_after_s: 0,
      ttl_s: 900,
    });
  });

  /** The service worker's share cache, as `panel-share-sw.js` leaves it. */
  function shareCache(entries: Record<string, Response>): string[] {
    const deleted: string[] = [];
    vi.stubGlobal("caches", {
      open: async () => ({ match: async (key: string) => entries[key]?.clone() }),
      delete: async (name: string) => {
        deleted.push(name);
        return true;
      },
    });
    return deleted;
  }

  it("offers shared words, and puts them in the draft only when told to", async () => {
    fetchMock.mockImplementation(box());
    const deleted = shareCache({
      "/panel/shared-text": new Response("Home soon!", {
        headers: { "X-Shared-At": String(Date.now()) },
      }),
    });
    render(<JpanelScreen onClose={vi.fn()} send={{ shared: true }} />);
    expect(await screen.findByText("Use the shared words?")).toBeInTheDocument();
    expect(deleted).toEqual(["panel-share"]);
    fireEvent.click(screen.getByRole("tab", { name: /^Text/ }));
    expect(screen.getByPlaceholderText("One word or a short message")).toHaveValue("");
    fireEvent.click(screen.getByRole("button", { name: "Use it" }));
    expect(screen.getByPlaceholderText("One word or a short message")).toHaveValue("Home soon!");
  });

  it("forgets a share left lying in the cache", async () => {
    fetchMock.mockImplementation(box());
    const deleted = shareCache({
      "/panel/shared-text": new Response("planted", {
        headers: { "X-Shared-At": String(Date.now() - 10 * 60_000) },
      }),
    });
    render(<JpanelScreen onClose={vi.fn()} send={{ shared: true }} />);
    await screen.findByRole("heading", { name: "Send to Jeff’s panel" });
    await waitFor(() => expect(deleted).toEqual(["panel-share"]));
    expect(screen.queryByText("Use the shared words?")).not.toBeInTheDocument();
  });

  it("opens straight into the composer from the deep link", async () => {
    fetchMock.mockImplementation(box());
    render(<JpanelScreen onClose={vi.fn()} send={{ shared: false }} />);
    expect(
      await screen.findByRole("heading", { name: "Send to Jeff’s panel" }),
    ).toBeInTheDocument();
    expect(window.location.pathname).toBe("/panel/send");
  });
});
