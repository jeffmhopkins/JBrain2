import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type CameraStatus, type CastTv, api } from "../api/client";
import { Launcher, hasOwnOrder, hiddenTiles, resetTileOrder, showTile } from "./Launcher";

// Tiles navigate by their `target`: clicking one routes the parent to the
// matching surface. Workflow is its own first-class System card (promoted out
// of Ops), so it must render and route to the Automations surface.
describe("Launcher tile navigation", () => {
  beforeEach(() => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.reject(new Error("no network"))),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders the Workflow card and routes it to the automations surface", () => {
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    fireEvent.click(screen.getByRole("button", { name: "Workflow" }));
    expect(onNavigate).toHaveBeenCalledWith("automations");
  });

  it("still routes the sibling Ops card to ops", () => {
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    fireEvent.click(screen.getByRole("button", { name: "Ops" }));
    expect(onNavigate).toHaveBeenCalledWith("ops");
  });

  // jcode's Code tile retired with it (CODER_SESSIONS_PLAN C5): Coder is the one code tile.
  it("routes the Coder tile to the Coder screen and has no retired Code tile", () => {
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    fireEvent.click(screen.getByRole("button", { name: "Coder" }));
    expect(onNavigate).toHaveBeenCalledWith("coder");
    expect(screen.queryByRole("button", { name: "Code" })).toBeNull();
  });

  // jpanel took the pet-face preview's slot: what the owner reaches for from work is a
  // message from a four-year-old, not a hardware validation surface.
  it("routes the jpanel card to the panels surface", () => {
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    fireEvent.click(screen.getByRole("button", { name: "jpanel" }));
    expect(onNavigate).toHaveBeenCalledWith("jpanel");
  });

  // "Pet" is the phone remote for the wall and is a different feature; the two were
  // briefly adjacent sharing one icon, which made them read as one thing with two names.
  it("keeps Pet and jpanel as two separate buttons", () => {
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    fireEvent.click(screen.getByRole("button", { name: "Pet" }));
    expect(onNavigate).toHaveBeenCalledWith("petcontrol");
    fireEvent.click(screen.getByRole("button", { name: "jpanel" }));
    expect(onNavigate).toHaveBeenCalledWith("jpanel");
    expect(onNavigate).toHaveBeenCalledTimes(2);
  });

  // The flasher kept a tile of its own even though it is now jpanel's second tab: it is
  // done standing at the box with a board in hand, which is no time to hunt for a tab.
  it("keeps an Endpoints door that opens the same surface", () => {
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    expect(screen.queryByRole("button", { name: "Pet face" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Endpoints" }));
    expect(onNavigate).toHaveBeenCalledWith("endpoints");
  });

  // The widget library is its own door, no longer a row on Tasks (owner, 2026-12-29).
  it("opens the widget library from its own Widgets tile", () => {
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    fireEvent.click(screen.getByRole("button", { name: "Widgets" }));
    expect(onNavigate).toHaveBeenCalledWith("widgets");
  });

  // Cast sits beside jpanel, and its badge counts the TVs that would take a notice now.
  it("routes the Cast card and badges the TVs that are ready", async () => {
    vi.spyOn(api, "castTvs").mockResolvedValue({
      tvs: [{ castable: true }, { castable: true }, { castable: false }] as unknown as CastTv[],
    });
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    try {
      const cast = screen.getByText("Cast").closest("button") as HTMLElement;
      await waitFor(() => expect(cast.querySelector(".tile-badge")?.textContent).toBe("2"));
      fireEvent.click(cast);
      expect(onNavigate).toHaveBeenCalledWith("cast");
    } finally {
      vi.restoreAllMocks();
    }
  });

  // Cameras sits beside Home network; its line says how many answer and when jerv last looked.
  it("routes the Cameras card and says how many answer and jerv's last look", async () => {
    const cam = (id: string, online: boolean) =>
      ({ id, name: id, online, detail: "", pan_pct: 50, tilt_pct: 50 }) as CameraStatus;
    vi.spyOn(api, "camerasStatus").mockResolvedValue([cam("a", true), cam("b", true)]);
    vi.spyOn(api, "cameraActivity").mockResolvedValue([
      {
        kind: "look",
        ok: true,
        actor: "jerv",
        created_at: new Date(Date.now() - 4 * 60_000).toISOString(),
      } as never,
    ]);
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    try {
      const tile = screen.getByText("Cameras").closest("button") as HTMLElement;
      await waitFor(() =>
        expect(tile.querySelector(".mc-tile-sub")?.textContent).toBe("2 · jerv 4m ago"),
      );
      fireEvent.click(tile);
      expect(onNavigate).toHaveBeenCalledWith("cameras");
    } finally {
      vi.restoreAllMocks();
    }
  });

  it("routes the Data card to its launcher screen", () => {
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    fireEvent.click(screen.getByRole("button", { name: "Data" }));
    expect(onNavigate).toHaveBeenCalledWith("data");
  });
});

// The Image tile is configuration-gated: it appears only when image hosting is
// enabled (getImageSettings().enabled), mirroring the provider-hidden-when-unkeyed
// pattern. Enablement is fetched once per session and cached, so each case loads a
// fresh module to reset that cache.
describe("Launcher image tile gating", () => {
  beforeEach(() => {
    vi.resetModules();
    localStorage.clear();
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  function stubImageSettings(enabled: boolean): void {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const path = String(input);
        if (path.endsWith("/api/settings/image")) {
          return Promise.resolve(
            new Response(JSON.stringify({ enabled, reachable: enabled, models: [] }), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        }
        // Other launcher fetches (review/tasks badges) are unrelated here.
        return Promise.reject(new Error("no network"));
      }),
    );
  }

  it("shows the Image tile when image hosting is enabled", async () => {
    stubImageSettings(true);
    const { Launcher: Fresh } = await import("./Launcher");
    render(<Fresh open onClose={() => {}} onNavigate={() => {}} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Image" })).toBeInTheDocument());
  });

  // Regression: the icon count must not jump on open. When a prior session recorded
  // that image hosting is enabled, the tile is present on the VERY FIRST paint —
  // hydrated synchronously from localStorage, before the async settings fetch runs —
  // so swiping the launcher up never shows a grid that then grows by one tile.
  it("renders the Image tile on the first paint from the cached enablement (no flash)", async () => {
    localStorage.setItem("jb.image.enabled", "true");
    // A never-resolving fetch proves the tile is not waiting on the network.
    vi.stubGlobal(
      "fetch",
      vi.fn(() => new Promise<Response>(() => {})),
    );
    const { Launcher: Fresh } = await import("./Launcher");
    render(<Fresh open onClose={() => {}} onNavigate={() => {}} />);
    // No waitFor: it must already be in the document synchronously.
    expect(screen.getByRole("button", { name: "Image" })).toBeInTheDocument();
  });

  it("hides the Image tile when image hosting is disabled", async () => {
    stubImageSettings(false);
    const { Launcher: Fresh } = await import("./Launcher");
    render(<Fresh open onClose={() => {}} onNavigate={() => {}} />);
    // Let the (cached) settings fetch resolve, then confirm the tile stays absent.
    await waitFor(() => expect(screen.getByRole("button", { name: "Review" })).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: "Image" })).toBeNull();
  });
});

// Any close — X/grab, Escape, or the platform back gesture — clears
// `open` in the parent; the launcher then plays its slide-down retreat and
// unmounts. Closing this controlled way drops the nav depth immediately, so the
// back gesture can't fall through and exit the app mid-animation.
describe("Launcher controlled retreat", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
    // The open effect fetches the review badge count; a rejection is swallowed.
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.reject(new Error("no network"))),
    );
  });
  afterEach(() => {
    vi.runOnlyPendingTimers();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const noop = () => {};

  it("plays the retreat when open goes false, then unmounts", () => {
    const { rerender } = render(<Launcher open onClose={noop} onNavigate={noop} />);
    expect(screen.getByRole("navigation", { name: "Launcher" })).not.toHaveClass(
      "launcher-closing",
    );

    rerender(<Launcher open={false} onClose={noop} onNavigate={noop} />);
    // Still mounted, mid slide-down.
    expect(screen.getByRole("navigation", { name: "Launcher" })).toHaveClass("launcher-closing");

    act(() => vi.advanceTimersByTime(150));
    expect(screen.queryByRole("navigation", { name: "Launcher" })).toBeNull();
  });

  it("drops the retreat when reopened mid-exit", () => {
    const { rerender } = render(<Launcher open onClose={noop} onNavigate={noop} />);
    rerender(<Launcher open={false} onClose={noop} onNavigate={noop} />);
    act(() => vi.advanceTimersByTime(50));
    rerender(<Launcher open onClose={noop} onNavigate={noop} />);
    act(() => vi.advanceTimersByTime(200));
    expect(screen.getByRole("navigation", { name: "Launcher" })).not.toHaveClass(
      "launcher-closing",
    );
  });

  it("unmounts immediately when reduced motion is preferred", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    const { rerender } = render(<Launcher open onClose={noop} onNavigate={noop} />);
    rerender(<Launcher open={false} onClose={noop} onNavigate={noop} />);
    expect(screen.queryByRole("navigation", { name: "Launcher" })).toBeNull();
  });
});

// The Review badge is a live indicator: it fetches on open and keeps polling
// while the launcher stays mounted, so a hold that lands (or clears) shows up
// without reopening the menu.
describe("Launcher review badge (live count)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
  });
  afterEach(() => {
    vi.runOnlyPendingTimers();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const noop = () => {};
  const jsonOf = (items: unknown[]) =>
    Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ items }) } as Response);
  // The badge is the sum of BOTH tabs (D4): the wiki findings and the notes tab's
  // waiting rows, so the mock has to answer the two endpoints separately.
  const serve =
    (wiki: number, notes: { live: boolean }[] = []) =>
    (input: RequestInfo | URL) =>
      String(input) === "/api/review/notes"
        ? jsonOf(notes)
        : jsonOf(Array.from({ length: wiki }, (_, i) => ({ id: `r${i}` })));
  // Flush the pending fetch microtasks (fake timers, so no findBy/waitFor).
  const flush = () => act(async () => void (await vi.advanceTimersByTimeAsync(0)));
  const tick = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

  it("polls the review count while open and updates the badge", async () => {
    let count = 2;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => serve(count)(input)),
    );
    render(<Launcher open onClose={noop} onNavigate={noop} />);

    // Immediate fetch on open paints the current count.
    await flush();
    expect(screen.getByText("2")).toBeInTheDocument();

    // A new hold lands; the next poll tick reflects it — no reopen needed.
    count = 3;
    await tick(10_000);
    expect(screen.getByText("3")).toBeInTheDocument();

    // All cleared: the badge drops away once the count hits zero.
    count = 0;
    await tick(10_000);
    expect(screen.queryByText(/^\d+$/)).toBeNull();
  });

  it("sums both tabs, and a thread still reading does not count", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(serve(5, [{ live: false }, { live: false }, { live: false }, { live: true }])),
    );
    render(<Launcher open onClose={noop} onNavigate={noop} />);
    await flush();
    // 5 wiki findings + 3 waiting; the first pass still reading is not waiting on you.
    expect(screen.getByText("8")).toBeInTheDocument();
  });

  it("still badges the wiki findings when the notes endpoint fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) =>
        String(input) === "/api/review/notes"
          ? Promise.reject(new Error("no network"))
          : serve(4)(input),
      ),
    );
    render(<Launcher open onClose={noop} onNavigate={noop} />);
    await flush();
    expect(screen.getByText("4")).toBeInTheDocument();
  });

  it("does not poll while a card is stacked over it (active=false)", async () => {
    const fetchMock = vi.fn(serve(1));
    vi.stubGlobal("fetch", fetchMock);
    // Open but covered by a card: mounted for the reveal beneath, but off-screen.
    render(<Launcher open active={false} onClose={noop} onNavigate={noop} />);
    await flush();
    await tick(30_000);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("resumes polling when the card closes and it's back on screen", async () => {
    const fetchMock = vi.fn(serve(1));
    vi.stubGlobal("fetch", fetchMock);
    const { rerender } = render(<Launcher open active={false} onClose={noop} onNavigate={noop} />);
    await flush();
    expect(fetchMock).not.toHaveBeenCalled();

    rerender(<Launcher open active={true} onClose={noop} onNavigate={noop} />);
    await flush();
    expect(screen.getByText("1")).toBeInTheDocument();
    expect(fetchMock.mock.calls.length).toBeGreaterThan(0);
  });

  it("stops polling once closed", async () => {
    const fetchMock = vi.fn(serve(1));
    vi.stubGlobal("fetch", fetchMock);
    const { rerender } = render(<Launcher open onClose={noop} onNavigate={noop} />);
    await flush();
    expect(screen.getByText("1")).toBeInTheDocument();
    const callsWhileOpen = fetchMock.mock.calls.length;

    rerender(<Launcher open={false} onClose={noop} onNavigate={noop} />);
    await tick(150); // play out the retreat + unmount
    await tick(30_000);
    expect(fetchMock.mock.calls.length).toBe(callsWhileOpen);
  });
});

// The Tasks badge counts tasks whose latest run hasn't been opened on THIS device
// (the jb.tasks.viewedRunAt markers that also drive each card's NEW band) — not
// runs since Tasks was last opened. Opening the screen no longer clears it; only
// opening a task's session does.
describe("Launcher tasks badge (unviewed count)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
    localStorage.clear();
  });
  afterEach(() => {
    vi.runOnlyPendingTimers();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  const noop = () => {};
  const flush = () => act(async () => void (await vi.advanceTimersByTimeAsync(0)));

  // Only `id` + `latest_run.started_at` feed the count; keep the rest minimal.
  const task = (id: string, startedAt: string | null) => ({
    id,
    latest_run: startedAt === null ? null : { id: `${id}-run`, started_at: startedAt },
  });

  // The launcher fires two badge fetches: the review queue and the tasks list.
  function stubFetch(tasks: unknown[], future: unknown[] = []): void {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const path = String(input);
        const body = path.includes("/api/tasks")
          ? tasks
          : path.includes("/api/future-tasks")
            ? { upcoming: [], ran: future, open: 0, max: 50, hidden: 0 }
            : { items: [] };
        return Promise.resolve({
          ok: true,
          status: 200,
          json: () => Promise.resolve(body),
        } as Response);
      }),
    );
  }

  it("counts tasks with an unviewed latest run, ignoring viewed and never-run ones", async () => {
    const T1 = "2026-07-07T05:00:00.000Z";
    const T2 = "2026-07-06T08:30:00.000Z";
    // "opened" was viewed on this device at its latest run; "never" has no run.
    localStorage.setItem("jb.tasks.viewedRunAt", JSON.stringify({ opened: T1 }));
    stubFetch([
      task("a", T1), // no marker → unviewed
      task("b", T2), // no marker → unviewed
      task("opened", T1), // marker == latest → viewed, not counted
      task("never", null), // never ran → not counted
    ]);
    render(<Launcher open onClose={noop} onNavigate={noop} />);

    await flush();
    expect(screen.getByText("2")).toBeInTheDocument();
  });

  it("adds finished future tasks whose chat hasn't been opened here since", async () => {
    const done = "2026-07-07T05:00:00.000Z";
    // The heater chat was opened after its run finished; the garden chat never was.
    localStorage.setItem(
      "jb.tasks.viewedRunAt",
      JSON.stringify({ "ft:c-heater": "2026-07-07T06:00:00.000Z" }),
    );
    stubFetch(
      [task("a", done)],
      [
        { session_id: "c-heater", finished_at: done },
        { session_id: "c-garden", finished_at: done },
      ],
    );
    render(<Launcher open onClose={noop} onNavigate={noop} />);

    await flush();
    expect(screen.getByText("2")).toBeInTheDocument();
  });

  it("shows no badge when every task's latest run has been opened", async () => {
    const T1 = "2026-07-07T05:00:00.000Z";
    localStorage.setItem("jb.tasks.viewedRunAt", JSON.stringify({ a: T1, b: T1 }));
    stubFetch([task("a", T1), task("b", T1)]);
    render(<Launcher open onClose={noop} onNavigate={noop} />);

    await flush();
    expect(screen.queryByText(/^\d+$/)).toBeNull();
  });
});

// Minecraft is a SYSTEM destination; its tile carries the state word and flags an update.
describe("Launcher Minecraft tile", () => {
  beforeEach(() => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("routes to the Minecraft screen and flags a waiting update", async () => {
    const { mcBehind, mcStatus } = await import("../minecraftFixtures");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input);
        const body =
          path === "/api/minecraft"
            ? mcStatus()
            : path.startsWith("/api/minecraft/version")
              ? mcBehind()
              : null;
        return body
          ? new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } })
          : new Response(null, { status: 404 });
      }),
    );
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);
    const tile = screen.getByRole("button", { name: /Minecraft/ });
    await waitFor(() => expect(tile).toHaveTextContent("update"));
    fireEvent.click(tile);
    expect(onNavigate).toHaveBeenCalledWith("minecraft");
  });
});

// The grid arranges like a phone home screen: a long-press enters edit mode, where a
// tile drags to a new slot and its × hides it; hidden tiles sit behind a "Hidden" tile.
describe("Launcher arranging", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    localStorage.clear();
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.reject(new Error("no network"))),
    );
  });
  afterEach(() => {
    vi.runOnlyPendingTimers();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  const tile = (name: string) => screen.getByRole("button", { name });
  const pt = (x = 0, y = 0) => ({ pointerId: 1, button: 0, clientX: x, clientY: y });

  function longPress(name: string) {
    fireEvent.pointerDown(tile(name), pt());
    act(() => vi.advanceTimersByTime(500));
    fireEvent.pointerUp(tile(name), pt());
    fireEvent.click(tile(name));
  }

  function rect(el: HTMLElement, left: number, top: number) {
    el.getBoundingClientRect = () =>
      ({ left, top, right: left + 100, bottom: top + 100, width: 100, height: 100 }) as DOMRect;
  }

  it("has no section headers", () => {
    render(<Launcher open onClose={() => {}} onNavigate={() => {}} />);
    expect(screen.queryByText("Knowledge")).toBeNull();
    expect(screen.queryByText("System")).toBeNull();
  });

  it("enters edit mode on long-press without navigating; taps don't navigate until Done", () => {
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    longPress("Pet");
    expect(tile("Pet")).toHaveClass("tile-editing");
    fireEvent.click(tile("Ops"));
    expect(onNavigate).not.toHaveBeenCalled();

    fireEvent.click(tile("Done"));
    expect(tile("Pet")).not.toHaveClass("tile-editing");
    fireEvent.click(tile("Ops"));
    expect(onNavigate).toHaveBeenCalledWith("ops");
  });

  it("a short tap still navigates", () => {
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    fireEvent.pointerDown(tile("Pet"), pt());
    act(() => vi.advanceTimersByTime(200));
    fireEvent.pointerUp(tile("Pet"), pt());
    fireEvent.click(tile("Pet"));
    act(() => vi.advanceTimersByTime(1_000));
    expect(onNavigate).toHaveBeenCalledWith("petcontrol");
    expect(screen.queryByRole("button", { name: "Done" })).toBeNull();
  });

  it("a press that drifts is a scroll, not an edit", () => {
    render(<Launcher open onClose={() => {}} onNavigate={() => {}} />);
    fireEvent.pointerDown(tile("Pet"), pt(0, 0));
    fireEvent.pointerMove(tile("Pet"), pt(0, 40));
    act(() => vi.advanceTimersByTime(1_000));
    expect(screen.queryByRole("button", { name: "Done" })).toBeNull();
  });

  it("drags a tile onto another's slot and remembers the order", () => {
    render(<Launcher open onClose={() => {}} onNavigate={() => {}} />);
    rect(tile("Search"), 0, 0);
    rect(tile("Wiki"), 200, 0);

    // Long-press Search and, without lifting, carry it over Wiki.
    fireEvent.pointerDown(tile("Search"), pt(50, 50));
    act(() => vi.advanceTimersByTime(500));
    fireEvent.pointerMove(tile("Search"), pt(250, 50));
    fireEvent.pointerUp(tile("Search"), pt(250, 50));

    const order = JSON.parse(localStorage.getItem("jb.launcher.order") ?? "[]");
    expect(order.slice(0, 3)).toEqual(["research", "wiki", "search"]);
    const names = screen.getAllByRole("button").map((b) => b.textContent);
    expect(names.indexOf("Search")).toBeGreaterThan(names.indexOf("Wiki"));
  });

  it("hides with ×, collects behind Hidden, and + restores the tile", () => {
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);

    longPress("Pet");
    fireEvent.click(tile("Hide Pet"));
    expect(JSON.parse(localStorage.getItem("jb.launcher.hidden") ?? "[]")).toEqual(["petcontrol"]);
    // In edit mode the hidden tray is open with a + to restore.
    expect(tile("Show Pet")).toBeInTheDocument();

    fireEvent.click(tile("Done"));
    expect(screen.queryByRole("button", { name: "Pet" })).toBeNull();
    fireEvent.click(tile("Hidden 1"));
    fireEvent.click(tile("Pet"));
    expect(onNavigate).toHaveBeenCalledWith("petcontrol");

    longPress("Ops");
    fireEvent.click(tile("Show Pet"));
    expect(localStorage.getItem("jb.launcher.hidden")).toBe("[]");
    fireEvent.click(tile("Done"));
    expect(screen.queryByRole("button", { name: /Hidden/ })).toBeNull();
    expect(tile("Pet")).toBeInTheDocument();
  });

  it("follows Device settings bringing a tile back and resetting the order", () => {
    // Device settings → This phone → Launcher edits the same layout while the grid sits beneath.
    localStorage.setItem("jb.launcher.hidden", JSON.stringify(["petcontrol"]));
    localStorage.setItem("jb.launcher.order", JSON.stringify(["ops", "search"]));
    render(<Launcher open onClose={() => {}} onNavigate={() => {}} />);
    expect(screen.queryByRole("button", { name: "Pet" })).toBeNull();
    expect(hiddenTiles()).toEqual(["petcontrol"]);
    expect(hasOwnOrder()).toBe(true);
    act(() => showTile("petcontrol"));
    expect(tile("Pet")).toBeInTheDocument();
    expect(hiddenTiles()).toEqual([]);
    act(() => resetTileOrder());
    expect(hasOwnOrder()).toBe(false);
    const names = screen.getAllByRole("button").map((b) => b.textContent);
    expect(names.indexOf("Search")).toBeLessThan(names.indexOf("Ops"));
  });

  it("restores a saved order and appends tiles it has never seen", () => {
    localStorage.setItem("jb.launcher.order", JSON.stringify(["ops", "bogus", "search"]));
    render(<Launcher open onClose={() => {}} onNavigate={() => {}} />);
    const names = screen.getAllByRole("button").map((b) => b.textContent);
    const tiles = names.filter((n) => n === "Ops" || n === "Search" || n === "Research");
    expect(tiles).toEqual(["Ops", "Search", "Research"]);
  });

  it("puts both settings tiles where a saved layout had the one Settings tile", () => {
    localStorage.setItem("jb.launcher.order", JSON.stringify(["ops", "settings", "search"]));
    render(<Launcher open onClose={() => {}} onNavigate={() => {}} />);
    const names = screen.getAllByRole("button").map((b) => b.textContent);
    const tiles = names.filter((n) =>
      ["Ops", "Server settings", "Device settings", "Search"].includes(n ?? ""),
    );
    expect(tiles).toEqual(["Ops", "Server settings", "Device settings", "Search"]);
  });

  it("keeps both settings tiles hidden where the one Settings tile was hidden", () => {
    localStorage.setItem("jb.launcher.hidden", JSON.stringify(["settings"]));
    render(<Launcher open onClose={() => {}} onNavigate={() => {}} />);
    expect(screen.queryByRole("button", { name: "Server settings" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Device settings" })).toBeNull();
    expect(tile("Hidden 2")).toBeInTheDocument();
  });

  it("Escape leaves edit mode before it closes the launcher", () => {
    const onClose = vi.fn();
    render(<Launcher open onClose={onClose} onNavigate={() => {}} />);
    longPress("Pet");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Done" })).toBeNull();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });

  it("leaves Escape to the card stacked over it, and is out of Tab's reach there", () => {
    // A picked card opens over the still-open launcher (owner, 2026-12-10).
    const onClose = vi.fn();
    render(<Launcher open active={false} onClose={onClose} onNavigate={() => {}} />);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    expect((screen.getByRole("navigation", { hidden: true }) as HTMLElement).inert).toBe(true);
  });

  // Only back, Escape and ✕ close the launcher; a swipe down never does (owner, 2026-12-23).
  describe("without a swipe-down dismiss", () => {
    const swipeDown = (el: HTMLElement) => {
      fireEvent.touchStart(el, { touches: [{ clientX: 0, clientY: 0 }] });
      fireEvent.touchMove(el, { touches: [{ clientX: 0, clientY: 200 }] });
    };

    it("a swipe down, on a tile or the open grid, leaves it open", () => {
      const onClose = vi.fn();
      render(<Launcher open onClose={onClose} onNavigate={() => {}} />);
      swipeDown(tile("Pet"));
      swipeDown(screen.getByRole("navigation", { name: "Launcher" }));
      expect(onClose).not.toHaveBeenCalled();
    });

    it("closing by ✕ mid-press doesn't reopen in edit mode", () => {
      const { rerender } = render(<Launcher open onClose={() => {}} onNavigate={() => {}} />);
      fireEvent.pointerDown(tile("Pet"), pt());
      rerender(<Launcher open={false} onClose={() => {}} onNavigate={() => {}} />);
      act(() => vi.advanceTimersByTime(1_000));
      rerender(<Launcher open onClose={() => {}} onNavigate={() => {}} />);
      expect(screen.queryByRole("button", { name: "Done" })).toBeNull();
    });

    it("dragging a tile downward moves it, not the launcher", () => {
      const onClose = vi.fn();
      render(<Launcher open onClose={onClose} onNavigate={() => {}} />);
      fireEvent.pointerDown(tile("Pet"), pt());
      act(() => vi.advanceTimersByTime(500));
      swipeDown(tile("Pet"));
      expect(onClose).not.toHaveBeenCalled();
    });

    it("in edit mode ✕ still closes", () => {
      const onClose = vi.fn();
      render(<Launcher open onClose={onClose} onNavigate={() => {}} />);
      longPress("Pet");
      fireEvent.click(screen.getAllByRole("button", { name: "Close launcher" })[1] as HTMLElement);
      expect(onClose).toHaveBeenCalled();
    });
  });

  // In the shell, edit mode is a back-gesture layer (Android back leaves it before it
  // closes the launcher), so the launcher reports it rather than keeping it to itself.
  it("reports edit mode to an owning shell, which can end it", () => {
    const onEditingChange = vi.fn();
    const { rerender } = render(
      <Launcher
        open
        onClose={() => {}}
        onNavigate={() => {}}
        editing={false}
        onEditingChange={onEditingChange}
      />,
    );
    longPress("Pet");
    expect(onEditingChange).toHaveBeenLastCalledWith(true);

    rerender(
      <Launcher
        open
        onClose={() => {}}
        onNavigate={() => {}}
        editing
        onEditingChange={onEditingChange}
      />,
    );
    expect(tile("Pet")).toHaveClass("tile-editing");
    fireEvent.click(tile("Done"));
    expect(onEditingChange).toHaveBeenLastCalledWith(false);

    // The shell's back gesture flips the prop; the grid follows.
    rerender(
      <Launcher
        open
        onClose={() => {}}
        onNavigate={() => {}}
        editing={false}
        onEditingChange={onEditingChange}
      />,
    );
    expect(tile("Pet")).not.toHaveClass("tile-editing");
  });

  it("a throwing vibrate (Android WebView without the permission) still enters edit mode", () => {
    vi.stubGlobal("navigator", {
      ...navigator,
      vibrate: () => {
        throw new Error("SecurityException");
      },
    });
    render(<Launcher open onClose={() => {}} onNavigate={() => {}} />);
    longPress("Pet");
    expect(tile("Pet")).toHaveClass("tile-editing");
  });
});

// GrowBot is opened every day, so its tile says who is connected without being opened.
describe("Launcher GrowBot tile", () => {
  beforeEach(() => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function serveGrowbot(body: unknown, personas?: unknown) {
    const ok = (b: unknown) =>
      new Response(JSON.stringify(b), { headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) =>
        String(input) === "/api/growbot/status"
          ? ok(body)
          : String(input) === "/api/growbot/personas" && personas
            ? ok(personas)
            : new Response(null, { status: 404 }),
      ),
    );
  }
  const robot = (name: string, connected: boolean) => ({
    code: `gb-${name.toLowerCase()}`,
    name,
    created_at: "2026-11-01T00:00:00Z",
    rotated_at: null,
    revoked_at: null,
    last_seen_at: null,
    connected,
  });

  it("names the robots connected now, and routes to the GrowBot screen", async () => {
    serveGrowbot({
      service: "up",
      connected: 1,
      robots: [robot("Quorra", true), robot("Tamsin", false)],
    });
    const onNavigate = vi.fn();
    render(<Launcher open onClose={() => {}} onNavigate={onNavigate} />);
    const tile = screen.getByRole("button", { name: /GrowBot/ });
    await waitFor(() => expect(tile).toHaveTextContent("Quorra connected"));
    fireEvent.click(tile);
    expect(onNavigate).toHaveBeenCalledWith("growbot");
  });

  it("says who wears the body, or that nobody does", async () => {
    const status = { service: "up", connected: 1, robots: [robot("Fish", true)] };
    serveGrowbot(status, {
      personas: [{ id: "p1", name: "Sprout", wearing: "gb-fish" }],
      phones: [],
      body: [{ code: "gb-fish", persona: "p1", since: "2026-11-01T00:00:00Z" }],
    });
    const { unmount } = render(<Launcher open onClose={() => {}} onNavigate={vi.fn()} />);
    const tile = screen.getByRole("button", { name: /GrowBot/ });
    await waitFor(() => expect(tile).toHaveTextContent("Sprout is wearing Fish"));
    unmount();
    serveGrowbot(status, { personas: [], phones: [], body: [] });
    render(<Launcher open onClose={() => {}} onNavigate={vi.fn()} />);
    const idle = screen.getByRole("button", { name: /GrowBot/ });
    await waitFor(() => expect(idle).toHaveTextContent("nobody is wearing Fish"));
  });

  it("says when no robot is connected", async () => {
    serveGrowbot({ service: "up", connected: 0, robots: [robot("Tamsin", false)] });
    render(<Launcher open onClose={() => {}} onNavigate={vi.fn()} />);
    const tile = screen.getByRole("button", { name: /GrowBot/ });
    await waitFor(() => expect(tile).toHaveTextContent("no robot connected"));
  });

  it("says growbot is down rather than that nobody is connected", async () => {
    serveGrowbot({ service: "down", connected: 0, robots: [robot("Quorra", false)] });
    render(<Launcher open onClose={() => {}} onNavigate={vi.fn()} />);
    const tile = screen.getByRole("button", { name: /GrowBot/ });
    await waitFor(() => expect(tile).toHaveTextContent("growbot is down"));
  });

  it("shows no line at all on a box without GrowBot", async () => {
    serveGrowbot({ detail: "Not Found" });
    render(<Launcher open onClose={() => {}} onNavigate={vi.fn()} />);
    const tile = screen.getByRole("button", { name: /GrowBot/ });
    await new Promise((r) => setTimeout(r, 20));
    expect(tile).toHaveTextContent(/^GrowBot$/);
  });
});

// A training run takes hours: the Jobs tile says one is going without being opened.
describe("Launcher Jobs tile", () => {
  beforeEach(() => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  async function freshLauncher(jobs: unknown[]) {
    const ok = (b: unknown) =>
      new Response(JSON.stringify(b), { headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) =>
        String(input) === "/api/jlaunch/specs"
          ? ok([])
          : String(input) === "/api/jlaunch/jobs"
            ? ok(jobs)
            : new Response(null, { status: 404 }),
      ),
    );
    // The launcher-enabled probe is cached per module: a fresh copy probes this box.
    vi.resetModules();
    return (await import("./Launcher")).Launcher;
  }

  it("dots the tile while a run is live", async () => {
    const Fresh = await freshLauncher([
      { id: "a", state: "running" },
      { id: "b", state: "failed" },
    ]);
    render(<Fresh open onClose={() => {}} onNavigate={vi.fn()} />);
    const tile = await screen.findByRole("button", { name: /Jobs/ });
    await waitFor(() => expect(tile).toHaveTextContent("running"));
    expect(tile.querySelector(".mc-tile-dot.run")).not.toBeNull();
  });

  it("shows nothing when no run is live", async () => {
    const Fresh = await freshLauncher([{ id: "b", state: "succeeded" }]);
    render(<Fresh open onClose={() => {}} onNavigate={vi.fn()} />);
    const tile = await screen.findByRole("button", { name: /Jobs/ });
    await waitFor(() =>
      expect(vi.mocked(fetch).mock.calls.some(([u]) => String(u) === "/api/jlaunch/jobs")).toBe(
        true,
      ),
    );
    await new Promise((r) => setTimeout(r, 0));
    expect(tile).toHaveTextContent(/^Jobs$/);
  });
});

// A drill runs for a long while on the box: the tile says one is going, or how the last went.
describe("Launcher Drills tile", () => {
  beforeEach(() => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  function serveDrills(runs: unknown) {
    const ok = (b: unknown) =>
      new Response(JSON.stringify(b), { headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) =>
        String(input) === "/api/drills?limit=5" ? ok(runs) : new Response(null, { status: 404 }),
      ),
    );
  }

  it("dots the tile while a drill runs", async () => {
    serveDrills([{ number: 1, status: "running", score: {} }]);
    render(<Launcher open onClose={() => {}} onNavigate={vi.fn()} />);
    const tile = screen.getByRole("button", { name: /Drills/ });
    await waitFor(() => expect(tile).toHaveTextContent("running"));
    expect(tile.querySelector(".mc-tile-dot.run")).not.toBeNull();
  });

  it("names the last run's tally", async () => {
    serveDrills([
      {
        number: 1,
        status: "done",
        score: {
          judge: {
            dimensions: {
              consent: { rating: "good", evidence: "" },
              proportion: { rating: "poor", evidence: "" },
            },
          },
        },
      },
    ]);
    render(<Launcher open onClose={() => {}} onNavigate={vi.fn()} />);
    const tile = screen.getByRole("button", { name: /Drills/ });
    await waitFor(() => expect(tile).toHaveTextContent("1 good · 1 poor"));
    expect(tile.querySelector(".mc-tile-dot")).toBeNull();
  });

  it("keeps the last tally when the newest run was stopped", async () => {
    serveDrills([
      { number: 2, status: "stopped", score: {} },
      {
        number: 1,
        status: "done",
        score: { judge: { dimensions: { consent: { rating: "good", evidence: "" } } } },
      },
    ]);
    render(<Launcher open onClose={() => {}} onNavigate={vi.fn()} />);
    const tile = screen.getByRole("button", { name: /Drills/ });
    await waitFor(() => expect(tile).toHaveTextContent("1 good"));
  });

  it("shows no line on a box without drills", async () => {
    serveDrills(null);
    vi.mocked(fetch).mockResolvedValue(new Response(null, { status: 503 }));
    render(<Launcher open onClose={() => {}} onNavigate={vi.fn()} />);
    const tile = screen.getByRole("button", { name: /Drills/ });
    await new Promise((r) => setTimeout(r, 20));
    expect(tile).toHaveTextContent(/^Drills$/);
  });
});
