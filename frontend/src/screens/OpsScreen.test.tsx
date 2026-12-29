import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MetricsHistory, OpsMetrics, OpsStatus } from "../api/client";
import { engineState } from "../components/engineFixtures";
import { openEngineCard, resetEngineStore, setEngineState } from "../engineState";
import { clearLastValues, readLastValue, setLastValueOwner, writeLastValue } from "../lastValue";
import { OpsScreen, VITALS_POLL_MS, keptLabel, keptMetrics, updateScope } from "./OpsScreen";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const STATUS: OpsStatus = {
  containers: [
    {
      service: "api",
      state: "running",
      health: "healthy",
      started_at: "2026-06-10T08:00:00Z",
      image: "jbrain/api:edge",
    },
    {
      service: "worker",
      state: "exited",
      health: null,
      started_at: null,
      image: "jbrain/worker:edge",
    },
  ],
};

const METRICS: OpsMetrics = {
  mem_total_bytes: 121 * 2 ** 30,
  // free (22) + reclaimable cache (61) ≈ available (83); used ≈ 38 GB.
  mem_available_bytes: 83 * 2 ** 30,
  swap_total_bytes: 0,
  swap_free_bytes: 0,
  disk_total_bytes: 1875 * 2 ** 30,
  disk_free_bytes: 1600 * 2 ** 30,
  load_1m: 0.55,
  load_5m: 0.64,
  load_15m: 0.62,
  uptime_seconds: 5 * 3600 + 40 * 60,
  gpu_busy_percent: 41,
  apu_power_w: 28.5,
  fan_rpm: { "CPU fan": 2100, "System fan": 1850 },
  // Qwen4's weights live in GTT (33 GB), so Gufo's own RSS is small.
  gpu_mem: {
    gtt_used_bytes: 33 * 2 ** 30,
    gtt_total_bytes: 120 * 2 ** 30,
    vram_used_bytes: 2 * 2 ** 30,
    vram_total_bytes: 4 * 2 ** 30,
  },
  mem_breakdown: {
    MemFree: 22 * 2 ** 30,
    Buffers: 1 * 2 ** 30,
    Cached: 60 * 2 ** 30,
  },
  containers: [{ service: "api", mem_bytes: 87 * 2 ** 20 }],
  processes: [
    {
      service: "gufo",
      pid: 101,
      rss_bytes: 1.3 * 2 ** 30,
      command: "gufo serve --port 9000 llm --model /models/qwen4-35b-a3b-q8e/x.gguf",
    },
    { service: "api", pid: 401, rss_bytes: 87 * 2 ** 20, command: "uvicorn jbrain.main:app" },
  ],
  db: {
    db_size_bytes: 23 * 2 ** 20,
    note_count: 2,
    attachment_count: 5,
    attachment_bytes: 5 * 2 ** 20,
  },
  blobs: { file_count: 5, total_bytes: 5 * 2 ** 20 },
};

/** Default handler: status + metrics resolve, everything else 404s quietly so
 * telemetry (usage) and on-demand fetches (logs) don't error the screen. */
const HISTORY: MetricsHistory = {
  resolution: "raw",
  step_seconds: 60,
  since: "2026-06-22T00:00:00Z",
  until: "2026-06-22T02:00:00Z",
  points: [
    {
      t: "2026-06-22T00:00:00Z",
      load_1m: 0.5,
      load_1m_max: 0.8,
      load_5m: 0.5,
      load_15m: 0.5,
      mem_used_bytes: 60 * 2 ** 30,
      mem_used_max_bytes: 64 * 2 ** 30,
      mem_total_bytes: 128 * 2 ** 30,
      mem_cached_bytes: 6 * 2 ** 30,
      mem_in_use_max_bytes: 57 * 2 ** 30,
      swap_used_bytes: 0,
      disk_used_bytes: 500 * 2 ** 30,
      disk_used_max_bytes: 500 * 2 ** 30,
      disk_total_bytes: 2000 * 2 ** 30,
      gpu_busy_percent: 40,
      gpu_busy_max: 55,
      fan_rpm_max: 2100,
      power_w: 14.0,
      power_w_max: 20.0,
      net_rx_bps: 8 * 2 ** 20,
      net_tx_bps: 2 * 2 ** 20,
      disk_read_bps: 30 * 2 ** 20,
      disk_write_bps: 12 * 2 ** 20,
    },
    {
      t: "2026-06-22T01:00:00Z",
      load_1m: 1.5,
      load_1m_max: 1.9,
      load_5m: 1.2,
      load_15m: 1.0,
      mem_used_bytes: 72 * 2 ** 30,
      mem_used_max_bytes: 78 * 2 ** 30,
      mem_total_bytes: 128 * 2 ** 30,
      mem_cached_bytes: null,
      mem_in_use_max_bytes: null,
      swap_used_bytes: 0,
      disk_used_bytes: 520 * 2 ** 30,
      disk_used_max_bytes: 520 * 2 ** 30,
      disk_total_bytes: 2000 * 2 ** 30,
      gpu_busy_percent: 70,
      gpu_busy_max: 88,
      fan_rpm_max: 2600,
      power_w: 31.0,
      power_w_max: 42.0,
      net_rx_bps: 14 * 2 ** 20,
      net_tx_bps: 3 * 2 ** 20,
      disk_read_bps: 50 * 2 ** 20,
      disk_write_bps: 20 * 2 ** 20,
    },
  ],
};

/** The live misconfiguration this card exists for: `ttm.pages_limit` at 124 GiB on a
 *  121 GiB box, which DISABLES it — the GTT over-commit it refuses cannot occur above total
 *  RAM. It sat like that for weeks and the product said nothing. */
const HOST_SETTINGS_BAD = {
  settings: [
    {
      key: "ttm.pages_limit",
      current: "124 GiB",
      expected: "< 121 GiB (we set 105)",
      ok: false,
      impact:
        "DISABLED — the limit is at or above total RAM, so a GTT over-commit cannot be refused.",
      remedy: "Edit ttm.pages_limit in /etc/default/grub, run update-grub, reboot.",
      needs_host: true,
    },
    {
      key: "vm.swappiness",
      current: "10",
      expected: "<= 10",
      ok: true,
      impact: "Keeps the box out of swap.",
      remedy: "Ops -> Update applies this.",
      needs_host: false,
    },
  ],
  ok: false,
  needs_host: ["ttm.pages_limit"],
};

const HOST_SETTINGS_OK = {
  settings: [
    {
      key: "vm.swappiness",
      current: "10",
      expected: "<= 10",
      ok: true,
      impact: "Keeps the box out of swap.",
      remedy: "Ops -> Update applies this.",
      needs_host: false,
    },
  ],
  ok: true,
  needs_host: [],
};

/** Open a tile's page. A tile's name leads with its title, then its one-line state. */
async function openTile(title: string) {
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^${title}:`) }));
}

function container(service: string, state = "running") {
  return {
    service,
    state,
    health: null as string | null,
    started_at: state === "running" ? "2026-06-10T08:00:00Z" : null,
    image: `jbrain2-${service}:local`,
  };
}

function baseMock(input: RequestInfo | URL): Response | null {
  const path = String(input);
  if (path === "/api/ops/status") return json(STATUS);
  if (path === "/api/ops/metrics") return json(METRICS);
  if (path.startsWith("/api/ops/metrics/history")) return json(HISTORY);
  return null;
}

/** Two panels, and deliberately not both healthy: the half of this card that matters is the
 *  one that has stopped reporting. */
const PANELS = {
  panels: [
    {
      device_id: "panel-quorra",
      name: "Quorra",
      role: "jpet",
      reported_at: "2026-09-23T17:00:00Z",
      version: "0.2.94",
      age_s: 240,
      report: { screen: "dark", uptime_ms: 7_200_000, restart_why: "ota-park", crash_phase: -1 },
    },
    {
      device_id: "panel-mabel",
      name: "the other one",
      role: "jpet",
      reported_at: "2026-09-23T08:00:00Z",
      version: "0.2.89",
      age_s: 9 * 3600,
      report: { screen: "awake", blit_fail_total: 249, blit_recov: 1, mic_peak: 0 },
    },
  ],
};

describe("OpsScreen panels", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("flags a panel that stopped reporting on its tile, and lists the fleet on its page", async () => {
    /* THE TILE HAS TO INTERRUPT OR IT IS NOT AN INSTRUMENT. Everything the page shows arrived
       in a telemetry body the owner could not read without a terminal (CLAUDE.md #10) — a tile
       that had to be opened to find a dead panel would be the same blind spot with more steps. */
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === "/api/endpoint/status") return json(PANELS);
      return baseMock(input) ?? new Response(null, { status: 404 });
    });
    const { unmount } = render(<OpsScreen />);
    expect(
      await screen.findByRole("button", { name: /^Panels: 1 not reporting/ }),
    ).toBeInTheDocument();
    await openTile("Panels");
    expect(await screen.findByText("Quorra")).toBeInTheDocument();
    expect(screen.getByText("the other one")).toBeInTheDocument();
    expect(screen.getByText("9 hours ago")).toBeInTheDocument();
    unmount();

    fetchMock.mockImplementation(async (input) => {
      if (String(input) === "/api/endpoint/status") return json({ panels: [PANELS.panels[0]] });
      return baseMock(input) ?? new Response(null, { status: 404 });
    });
    render(<OpsScreen />);
    expect(await screen.findByRole("button", { name: /^Panels: 1 reporting/ })).toBeInTheDocument();
  });

  it("shows the version, the screen stage and what is wrong", async () => {
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === "/api/endpoint/status") return json(PANELS);
      return baseMock(input) ?? new Response(null, { status: 404 });
    });
    render(<OpsScreen />);
    await openTile("Panels");

    // "Did the update land" is the question this was built for.
    expect(await screen.findByText("0.2.94")).toBeInTheDocument();
    // And the reading that stops a sleeping panel being read as a stalled render task.
    expect(screen.getByText(/screen dark/)).toBeInTheDocument();
    expect(screen.getByText(/249 failed frames/)).toBeInTheDocument();
    expect(screen.getByText(/heard nothing since the last report/)).toBeInTheDocument();
  });

  it("says a panel has never reported rather than showing it as merely old", async () => {
    /* A different fault from having gone quiet, with a different first move. */
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === "/api/endpoint/status") {
        return json({
          panels: [
            {
              device_id: "fresh",
              name: "Rae",
              reported_at: "",
              version: "",
              age_s: -1,
              report: {},
            },
          ],
        });
      }
      return baseMock(input) ?? new Response(null, { status: 404 });
    });
    render(<OpsScreen />);
    await openTile("Panels");
    expect(await screen.findByText(/has never reported/)).toBeInTheDocument();
  });

  it("refetches the fleet when the owner presses Refresh", async () => {
    /* The press right after an update is the owner asking whether the new version landed. A
       page that answered with the pre-update reading would be worse than one that made him
       reload the app. */
    let version = "0.2.93";
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === "/api/endpoint/status") {
        return json({
          panels: [{ ...PANELS.panels[0], version, report: { screen: "awake" } }],
        });
      }
      return baseMock(input) ?? new Response(null, { status: 404 });
    });
    render(<OpsScreen />);
    await openTile("Panels");
    expect(await screen.findByText("0.2.93")).toBeInTheDocument();

    version = "0.2.94";
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("0.2.94")).toBeInTheDocument();
  });

  it("badges a display, and leaves a pet unmarked", async () => {
    /* The exception is what earns a word. Every panel in the house is a pet, so badging both
       would put a label on every row answering a question nobody asked. */
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === "/api/endpoint/status") {
        return json({ panels: [{ ...PANELS.panels[0], name: "Jeff", role: "display" }] });
      }
      return baseMock(input) ?? new Response(null, { status: 404 });
    });
    render(<OpsScreen />);
    await openTile("Panels");
    expect(await screen.findByText("display")).toBeInTheDocument();
  });

  it("takes a screenshot of a C6 that is picking up", async () => {
    /* Looking at the glass was a debug token's privilege, and the owner has no terminal to
       mint one from (CLAUDE.md #10). The look is the owner's own, on the card he already reads. */
    const posted: unknown[] = [];
    fetchMock.mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/endpoint/status") {
        return json({ panels: [{ ...PANELS.panels[0], name: "Jeff", look: "online" }] });
      }
      if (path === "/api/panel/look/panel-quorra" && init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        return json({ request_id: "r1", state: "queued", expires_in_s: 60 }, 202);
      }
      if (path.startsWith("/api/panel/look/panel-quorra/r1?wait=")) {
        return json({
          request_id: "r1",
          command: "screenshot",
          state: "done",
          result: { ok: true, data: { w: 480 } },
          screenshot: "/api/panel/look/panel-quorra/r1/screenshot.png",
        });
      }
      return baseMock(input) ?? new Response(null, { status: 404 });
    });
    render(<OpsScreen />);
    await openTile("Panels");
    fireEvent.click(await screen.findByRole("button", { name: "Screenshot" }));
    const shot = await screen.findByRole("img", { name: "Screenshot of Jeff" });
    expect(shot).toHaveAttribute("src", "/api/panel/look/panel-quorra/r1/screenshot.png");
    expect(posted).toEqual([{ what: "screenshot" }]);
  });

  it("shows a snapshot, and says so when the panel is not picking up", async () => {
    fetchMock.mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/endpoint/status") {
        return json({
          panels: [
            { ...PANELS.panels[0], name: "Jeff", look: "online" },
            { ...PANELS.panels[1], look: "offline" },
          ],
        });
      }
      if (path === "/api/panel/look/panel-quorra" && init?.method === "POST") {
        return json({ request_id: "r2" }, 202);
      }
      if (path.startsWith("/api/panel/look/panel-quorra/r2")) {
        return json({
          request_id: "r2",
          command: "snapshot",
          state: "done",
          result: { ok: true, data: { net: { rssi: -51 } } },
          screenshot: null,
        });
      }
      return baseMock(input) ?? new Response(null, { status: 404 });
    });
    render(<OpsScreen />);
    await openTile("Panels");
    const snaps = await screen.findAllByRole("button", { name: "Snapshot" });
    expect(snaps).toHaveLength(2);
    expect(snaps[1]).toBeDisabled();
    expect(screen.getByText("Not picking up right now.")).toBeInTheDocument();
    fireEvent.click(snaps[0] as HTMLElement);
    const snap = await screen.findByLabelText("Snapshot of Jeff");
    expect(snap.textContent).toContain('"rssi": -51');
  });

  it("puts no look on a panel without a debug surface, and words a refusal", async () => {
    fetchMock.mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/endpoint/status") {
        return json({
          panels: [{ ...PANELS.panels[0], look: "online" }, { ...PANELS.panels[1] }],
        });
      }
      if (path === "/api/panel/look/panel-quorra" && init?.method === "POST") {
        return json({ detail: { reason: "offline", last_seen_s: 40 } }, 503);
      }
      return baseMock(input) ?? new Response(null, { status: 404 });
    });
    render(<OpsScreen />);
    await openTile("Panels");
    const buttons = await screen.findAllByRole("button", { name: "Screenshot" });
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0] as HTMLElement);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The panel isn't picking up right now.",
    );
  });

  it("does not take the whole screen down when the fleet cannot be read", async () => {
    /* One question among many on Ops; a 500 here must not cost the owner the service list
       he came for. */
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === "/api/endpoint/status") return new Response(null, { status: 500 });
      return baseMock(input) ?? new Response(null, { status: 404 });
    });
    render(<OpsScreen />);
    expect(await screen.findByRole("button", { name: /^Panels: unavailable/ })).toBeInTheDocument();
    await openTile("Services");
    expect(await screen.findByRole("button", { name: /Core/ })).toBeInTheDocument();
  });
});

describe("OpsScreen", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    resetEngineStore();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function serve(extra?: (path: string, init?: RequestInit) => Response | null) {
    fetchMock.mockImplementation(async (input, init) => {
      const hit = extra?.(String(input), init) ?? baseMock(input);
      return hit ?? new Response(null, { status: 404 });
    });
  }

  /** The Updates card opens from its one line. */
  async function openUpdates() {
    fireEvent.click(await screen.findByRole("button", { name: /^Updates/ }));
  }

  function serveContainers(
    containers: (ReturnType<typeof container> & { health_log?: string | null })[],
  ) {
    serve((path) => (path === "/api/ops/status" ? json({ containers }) : null));
  }

  it("opens on the live vitals, one Update, and no developer switches", async () => {
    serve();
    render(<OpsScreen />);

    const vitals = await screen.findByRole("region", { name: "Vitals" });
    await waitFor(() => expect(vitals).toHaveTextContent("41%"));
    // used = total - MemFree = 121 - 22 = 99 GB (~82%): page cache counts as used, the same
    // definition the LLM settings meter uses, and it is named beside the figure.
    expect(vitals).toHaveTextContent(/82%\s*99\.0 GB \/ 121\.0 GB · 61\.0 GB cache/);
    expect(vitals).toHaveTextContent("28.5");
    expect(vitals).toHaveTextContent("load 0.55 · 0.64 · 0.62 · up 5h 40m");
    // An older supervisor sends no CPU reading: no CPU tile, rather than a 0%.
    expect(vitals).not.toHaveTextContent(/CPU/);
    // Closed, Updates is one line; open, one Update now.
    expect(screen.queryByRole("button", { name: /^Update now/ })).toBeNull();
    await openUpdates();
    expect(screen.getAllByRole("button", { name: /^Update now/ })).toHaveLength(1);
    // Gufo is the only engine: the retired llama.cpp rebuild switches are gone from the PWA.
    expect(screen.queryByRole("switch", { name: /Track newest llama.cpp/ })).toBeNull();
    expect(screen.queryByRole("switch", { name: /Fast Qwen loads/ })).toBeNull();
    expect(screen.queryByRole("group", { name: "Local engine" })).toBeNull();
  });

  it("shows the chip temperatures beside the CPU and GPU, and marks a hot one", async () => {
    serve((path) =>
      path === "/api/ops/metrics"
        ? json({
            ...METRICS,
            cpu_busy_percent: 12,
            cpu_threads: 32,
            temps_c: { GPU: 96.4, CPU: 61 },
          })
        : null,
    );
    render(<OpsScreen />);

    const vitals = await screen.findByRole("region", { name: "Vitals" });
    await waitFor(() => expect(vitals).toHaveTextContent("61 °C"));
    expect(vitals).toHaveTextContent("96 °C hot");
    expect(vitals).not.toHaveTextContent("61 °C hot");
  });

  it("opens on the last visit's numbers, then swaps in the fresh read", async () => {
    setLastValueOwner("owner-1");
    writeLastValue("ops.metrics", { ...METRICS, gpu_busy_percent: 77 }, Date.now() - 3 * 60_000);
    const pending: ((r: Response) => void)[] = [];
    serve((path) => {
      if (path !== "/api/ops/metrics") return null;
      return new Promise<Response>((r) => {
        pending.push(r);
      }) as never;
    });
    try {
      render(<OpsScreen />);

      // Painted on the first render, before the box has answered, and labeled as old.
      const vitals = screen.getByRole("region", { name: "Vitals" });
      expect(vitals).toHaveTextContent("77%");
      expect(vitals).toHaveTextContent("from 3 min ago");

      await waitFor(() => expect(pending.length).toBeGreaterThan(0));
      await act(async () => {
        for (const r of pending) r(json(METRICS));
      });
      await waitFor(() => expect(vitals).toHaveTextContent("41%"));
      expect(vitals).not.toHaveTextContent("min ago");
      // The fresh read is kept for next time, without the process command lines.
      const kept = readLastValue<typeof METRICS>("ops.metrics");
      expect(kept?.value.gpu_busy_percent).toBe(41);
      expect(kept?.value.processes).toEqual([]);
    } finally {
      clearLastValues();
      setLastValueOwner(null);
    }
  });

  it("shows whole-box CPU as a percent, and the load as threads, not a percent", async () => {
    serve((path) =>
      path === "/api/ops/metrics"
        ? json({ ...METRICS, cpu_busy_percent: 31.4, cpu_threads: 32 })
        : null,
    );
    render(<OpsScreen />);

    const vitals = await screen.findByRole("region", { name: "Vitals" });
    await waitFor(() => expect(vitals).toHaveTextContent(/CPU\s*31%\s*of 32 threads/));
    expect(vitals).toHaveTextContent(
      "load 0.55 · 0.64 · 0.62 running or waiting, of 32 threads · up 5h 40m",
    );
  });

  it("gives Memory the full-width last row, with Disk in the pairs above it", async () => {
    serve((path) =>
      path === "/api/ops/metrics"
        ? json({ ...METRICS, cpu_busy_percent: 31.4, cpu_threads: 32 })
        : null,
    );
    render(<OpsScreen />);

    const vitals = await screen.findByRole("region", { name: "Vitals" });
    await waitFor(() => expect(vitals).toHaveTextContent(/CPU/));
    const keys = Array.from(vitals.querySelectorAll(".ops-vital .ops-vk"), (k) => k.textContent);
    expect(keys).toEqual(["CPU", "GPU", "Disk", "Power", "Memory"]);
    expect(vitals.querySelector(".ops-vital:last-child")).toHaveClass("ops-vital-wide");
  });

  it("re-reads the vitals on its own while they are on screen, and stops when they aren't", async () => {
    let gpu = 41;
    let reads = 0;
    serve((path) => {
      if (path !== "/api/ops/metrics") return null;
      reads += 1;
      return json({ ...METRICS, gpu_busy_percent: gpu });
    });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const setVisibility = (state: "visible" | "hidden") =>
      act(() => {
        Object.defineProperty(document, "visibilityState", { configurable: true, value: state });
        document.dispatchEvent(new Event("visibilitychange"));
      });
    try {
      render(<OpsScreen />);
      const vitals = await screen.findByRole("region", { name: "Vitals" });
      await waitFor(() => expect(vitals).toHaveTextContent("41%"));

      gpu = 77;
      await act(() => vi.advanceTimersByTimeAsync(VITALS_POLL_MS));
      await waitFor(() => expect(vitals).toHaveTextContent("77%"));

      // A backgrounded app reads nothing.
      setVisibility("hidden");
      const hidden = reads;
      await act(() => vi.advanceTimersByTimeAsync(VITALS_POLL_MS * 3));
      expect(reads).toBe(hidden);
      // Back in front, it reads at once rather than a beat later.
      gpu = 12;
      setVisibility("visible");
      await waitFor(() => expect(vitals).toHaveTextContent("12%"));

      // Nor does a page that doesn't show the numbers.
      await openTile("Storage");
      const onPage = reads;
      await act(() => vi.advanceTimersByTimeAsync(VITALS_POLL_MS * 3));
      expect(reads).toBe(onPage);
    } finally {
      setVisibility("visible");
      // Drop the override so jsdom's own getter is back for later tests.
      Reflect.deleteProperty(document, "visibilityState");
      vi.useRealTimers();
    }
  });

  it("names a down service in a banner that opens Services", async () => {
    // STATUS has worker exited: a stock service, so it is down, not off.
    serve();
    render(<OpsScreen />);
    const banner = await screen.findByRole("button", { name: /worker down/ });
    expect(screen.getByRole("button", { name: /^Services: 1 down/ })).toBeInTheDocument();
    fireEvent.click(banner);
    expect(await screen.findByRole("button", { name: /Core/ })).toHaveTextContent("down");
  });

  it("groups services by what they are for; a group expands to show state, health, and image", async () => {
    serve();
    render(<OpsScreen />);
    await openTile("Services");

    // Both api and worker land in Core.
    fireEvent.click(await screen.findByRole("button", { name: /Core/ }));
    expect(screen.getByText("api")).toBeInTheDocument();
    expect(screen.getByText("worker")).toBeInTheDocument();
    expect(screen.getByText("running")).toBeInTheDocument();
    expect(screen.getByText("healthy")).toBeInTheDocument();
    expect(screen.getByText("exited")).toBeInTheDocument();
    // Each row says what the service is, in plain words.
    expect(screen.getByText(/app server/)).toBeInTheDocument();
  });

  it("says why a service is unhealthy, in the probe's own words", async () => {
    serveContainers([
      {
        ...container("jcontrol"),
        health: "unhealthy",
        health_log: "http://172.17.0.1:19191/healthz: ConnectionRefusedError(111)",
      },
    ]);
    render(<OpsScreen />);
    await openTile("Services");
    fireEvent.click(await screen.findByRole("button", { name: /^Other/ }));
    fireEvent.click(await screen.findByRole("button", { name: /^jcontrol.*unhealthy/ }));
    expect(await screen.findByText("health check")).toBeInTheDocument();
    expect(screen.getByText(/ConnectionRefusedError/)).toBeInTheDocument();
  });

  it("files every running service under its purpose, with nothing left in Other", async () => {
    serveContainers([
      container("proxy"),
      container("gufo"),
      container("rapidocr"),
      container("byparr"),
      container("browser"),
      container("pysandbox"),
      container("videorender"),
      container("wall"),
      container("endpoint"),
      container("cast"),
      container("minecraft"),
      container("jlaunch"),
    ]);
    render(<OpsScreen />);
    await openTile("Services");

    const expected: Record<string, string[]> = {
      Core: ["proxy"],
      Models: ["gufo", "rapidocr"],
      "Assistant tools": ["byparr", "browser", "pysandbox", "videorender"],
      Devices: ["wall", "endpoint", "cast"],
      Apps: ["minecraft", "jlaunch"],
    };
    for (const [group, services] of Object.entries(expected)) {
      const head = await screen.findByRole("button", { name: new RegExp(`^${group}`) });
      fireEvent.click(head);
      const card = head.closest("section") as HTMLElement;
      for (const svc of services) expect(within(card).getByText(svc)).toBeInTheDocument();
    }
    expect(screen.queryByRole("button", { name: /^Other/ })).toBeNull();
  });

  it("lists growbot under Devices with who is connected, and links to its screen", async () => {
    const robots = [
      {
        code: "gb-3fa91c",
        name: "Quorra",
        created_at: "2026-11-01T00:00:00Z",
        rotated_at: null,
        revoked_at: null,
        last_seen_at: new Date().toISOString(),
        connected: true,
      },
      {
        code: "gb-91d0e4",
        name: "Tamsin",
        created_at: "2026-11-01T00:00:00Z",
        rotated_at: null,
        revoked_at: null,
        last_seen_at: new Date(Date.now() - 3 * 36e5).toISOString(),
        connected: false,
      },
    ];
    serve((path) =>
      path === "/api/ops/status"
        ? json({ containers: [container("endpoint"), container("growbot")] })
        : path === "/api/growbot/status"
          ? json({ service: "up", connected: 1, robots })
          : null,
    );
    const onOpenGrowbot = vi.fn();
    render(<OpsScreen onOpenGrowbot={onOpenGrowbot} />);
    await openTile("Services");
    const head = await screen.findByRole("button", { name: /^Devices/ });
    fireEvent.click(head);
    const card = head.closest("section") as HTMLElement;
    expect(within(card).getByText(/panel and robot flasher/)).toBeInTheDocument();
    expect(within(card).getByText(/desk robots/)).toBeInTheDocument();
    expect(await within(card).findByText("1 of 2 robots connected now")).toBeInTheDocument();

    fireEvent.click(within(card).getByText("growbot"));
    const list = within(card).getByRole("list", { name: "Robots" });
    expect(within(list).getByText("Quorra")).toBeInTheDocument();
    expect(within(list).getByText("not connected · last seen 3 h ago")).toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Open the GrowBot screen" }));
    expect(onOpenGrowbot).toHaveBeenCalled();
  });

  it("says a down growbot cuts every robot off", async () => {
    serve((path) =>
      path === "/api/ops/status"
        ? json({ containers: [container("growbot", "exited")] })
        : path === "/api/growbot/status"
          ? json({ service: "down", connected: 0, robots: [] })
          : null,
    );
    render(<OpsScreen />);
    await openTile("Services");
    fireEvent.click(await screen.findByRole("button", { name: /^Devices/ }));
    expect(
      await screen.findByText("Down — no robot can connect until it is back."),
    ).toBeInTheDocument();
  });

  it("shows a service switched off on purpose as gray 'off', never as down", async () => {
    // comfyui and sdr are opt-in; local-llm is a retired engine's leftover container.
    setEngineState(engineState());
    serveContainers([
      container("api"),
      container("gufo"),
      container("local-llm", "exited"),
      container("comfyui", "exited"),
      container("sdr", "exited"),
    ]);
    render(<OpsScreen />);

    expect(
      await screen.findByRole("button", { name: /^Services: 2 up · 3 off/ }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /down/ })).toBeNull();
    await openTile("Services");
    const models = await screen.findByRole("button", { name: /^Models/ });
    expect(models).toHaveTextContent("2 off");
    expect(models).toHaveTextContent("all up");
    // A group of nothing but switched-off extras reads "off", not "all up".
    expect(screen.getByRole("button", { name: /^Devices/ })).toHaveTextContent("off");
    fireEvent.click(models);
    const card = models.closest("section") as HTMLElement;
    expect(within(card).getAllByText("off")).toHaveLength(2);
    expect(card.querySelectorAll(".ops-sdot-off")).toHaveLength(2);
  });

  it("lists a retired engine's leftover container as switched off, not down", async () => {
    setEngineState(engineState());
    serveContainers([container("api"), container("gufo"), container("flash-next", "exited")]);
    render(<OpsScreen />);
    await openTile("Services");
    const models = await screen.findByRole("button", { name: /^Models/ });
    expect(models).toHaveTextContent("1 off");
    fireEvent.click(models);
    const card = models.closest("section") as HTMLElement;
    expect(within(card).getByText(/Gufo engine/)).toBeInTheDocument();
    expect(within(card).getByText(/retired engine/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /down/ })).toBeNull();
  });

  it("treats the chosen engine stopping as a failure even though it is opt-in", async () => {
    setEngineState(
      engineState({ running: [], services: { gufo: { service: "gufo", state: "exited" } } }),
    );
    serveContainers([container("api"), container("gufo", "exited")]);
    render(<OpsScreen />);
    expect(await screen.findByRole("button", { name: /gufo down/ })).toBeInTheDocument();
  });

  it("the History graphs are open on the 6h window and switch range", async () => {
    serve();
    render(<OpsScreen />);

    // Open from the start: charts render on mount, fetched over the 6h window.
    expect(await screen.findByText("CPU load (threads running or waiting)")).toBeInTheDocument();
    expect(screen.getByText("Fan")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("metrics/history?range=6h"))).toBe(
      true,
    );
    // Peak label reflects the bucket MAX band (load_1m_max 1.9), not the avg line (1.5) — so a
    // spike shorter than a bucket still shows as the peak.
    expect(screen.getByText("1.90 peak")).toBeInTheDocument();
    expect(screen.getByText("2 buckets of 1 min")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "7d" }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(([u]) => String(u).includes("metrics/history?range=7d")),
      ).toBe(true),
    );

    // Refresh means everything, the graphs included.
    const before = fetchMock.mock.calls.filter(([u]) =>
      String(u).includes("metrics/history?range=7d"),
    ).length;
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.filter(([u]) => String(u).includes("metrics/history?range=7d")).length,
      ).toBeGreaterThan(before),
    );
  });

  it("the Memory page counts page cache inside used, as a named slice", async () => {
    serve();
    render(<OpsScreen />);
    expect(await screen.findByRole("button", { name: /^Memory: 82% used/ })).toBeInTheDocument();
    await openTile("Memory");
    expect(await screen.findByText(/page cache/, { selector: "p" })).toHaveTextContent(
      /99\.0 GB used.*61\.0 GB page cache.*22\.0 GB free/,
    );
    // An engine process is named by its own binary, with its model's folder beside it.
    expect(screen.getAllByText("gufo · qwen4-35b-a3b-q8e").length).toBeGreaterThan(0);
    expect(screen.queryByText("llama-server")).toBeNull();
  });

  it("the Storage page holds the database, disk and fans that left the vitals", async () => {
    serve();
    render(<OpsScreen />);
    await openTile("Storage");
    expect(await screen.findByText("Database")).toBeInTheDocument();
    expect(screen.getByText(/2 notes · 5 files/)).toBeInTheDocument();
    expect(screen.getByText("CPU fan 2100rpm · System fan 1850rpm")).toBeInTheDocument();
  });

  it("server update: tap-again confirm, then polls running → done with Reload app", async () => {
    let started = false;
    let updatePolls = 0;
    serve((path, init) => {
      if (path === "/api/ops/updates/now" && init?.method === "POST") {
        started = true;
        return json({ server: "started" }, 202);
      }
      if (path === "/api/ops/update/status") {
        if (!started) return json({ state: "none", exit_code: null, log_tail: "" });
        updatePolls += 1;
        return updatePolls < 2
          ? json({ state: "running", exit_code: null, log_tail: "[update] building" })
          : json({ state: "exited", exit_code: 0, log_tail: "[update] done" });
      }
      return null;
    });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      render(<OpsScreen />);
      await openUpdates();
      fireEvent.click(await screen.findByRole("button", { name: /^Update now/ }));
      fireEvent.click(screen.getByRole("button", { name: /^Tap again to update/ }));

      expect(await screen.findByText("Updating…")).toBeInTheDocument();
      await act(() => vi.advanceTimersByTimeAsync(3000));
      await act(() => vi.advanceTimersByTimeAsync(3000));
      expect(screen.getByText("Update complete.")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Reload app" })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the box, the phone and the watch, their switches left to Server settings", async () => {
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue("Chrome/155 JBrainOwner/150");
    serve((path) => {
      if (path === "/api/ops/updates")
        return json({
          server: {
            sha: "abc1234",
            describe: "v0.4-120-gabc1234",
            built: "2026-12-24T15:00:00Z",
            behind: 6,
            auto: true,
          },
          phone: { version: 152, running: 149, auto: true },
          watch: { version: 163, running: 159, auto: true },
          wanted: false,
        });
      return null;
    });
    render(<OpsScreen />);
    const card = await screen.findByRole("region", { name: "Updates" });
    await openUpdates();
    expect(await within(card).findByText("6 new on main")).toBeInTheDocument();
    expect(within(card).getByText(/^Running v0\.4-120-gabc1234 · built /)).toBeInTheDocument();
    // In the phone app the page's own version wins over the box's last report.
    expect(within(card).getByText("Version 152 ready")).toBeInTheDocument();
    expect(within(card).getByText("Running 150 · box has 152")).toBeInTheDocument();
    expect(within(card).getByText("Version 163 ready")).toBeInTheDocument();
    expect(within(card).getByText("Running 159 · box has 163")).toBeInTheDocument();
    // Which of them Update now takes in is Server settings → Updates (settings sweep W2).
    expect(within(card).queryByRole("switch")).toBeNull();
    expect(within(card).getByText(/The switches: Server settings → Updates\./)).toBeInTheDocument();
  });

  it("lists the keyboard with the phone's switch, and opens its screen to update it", async () => {
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue("Chrome/155 JBrainOwner/152");
    const open = vi.fn();
    window.__jbrainKeyboard = { open };
    let keyboard = { version: 314, running: 305, auto: true };
    const updates = () => ({
      server: { sha: "abc", describe: "v1", built: "2026-12-24T15:00:00Z", behind: 0, auto: true },
      phone: { version: 152, running: 152, auto: true },
      keyboard,
      watch: { version: 163, running: 163, auto: true },
      wanted: false,
    });
    serve((path) => (path === "/api/ops/updates" ? json(updates()) : null));
    try {
      const { unmount } = render(<OpsScreen />);
      expect(await screen.findByText("New for the keyboard")).toBeInTheDocument();
      await openUpdates();
      const card = screen.getByRole("region", { name: "Updates" });
      expect(within(card).getByText("JBrain Keyboard")).toBeInTheDocument();
      expect(within(card).getByText("Running 305 · box has 314")).toBeInTheDocument();
      expect(
        within(card).getByText("The server, then the phone, the keyboard and the watch"),
      ).toBeInTheDocument();
      fireEvent.click(within(card).getByRole("button", { name: "Update the keyboard" }));
      expect(open).toHaveBeenCalledOnce();
      unmount();
      keyboard = { version: 314, running: 314, auto: true };
      render(<OpsScreen />);
      expect(await screen.findByText("All up to date")).toBeInTheDocument();
    } finally {
      window.__jbrainKeyboard = undefined;
    }
  });

  it("opens a running update's log right under the Server row", async () => {
    serve((path) => {
      if (path === "/api/ops/update/status")
        return json({ state: "running", exit_code: null, log_tail: "[update] building images" });
      if (path === "/api/ops/updates")
        return json({
          server: {
            sha: "abc",
            describe: "v1",
            built: "2026-12-24T15:00:00Z",
            behind: 2,
            auto: true,
          },
          phone: { version: 152, running: 152, auto: true },
          watch: { version: 163, running: 163, auto: true },
          wanted: false,
        });
      return null;
    });
    render(<OpsScreen />);
    expect(await screen.findByText("Update running")).toBeInTheDocument();
    await openUpdates();
    const log = await screen.findByText("[update] building images");
    const run = log.closest(".ops-update-run");
    expect(run?.previousElementSibling?.textContent).toContain("Server");
    expect(run?.nextElementSibling?.textContent).toContain("Android app");
    // The row itself says Updating…, so the run adds no second one.
    expect(screen.getAllByText("Updating…")).toHaveLength(1);
  });

  it("still says Updating… under a Server row switched off", async () => {
    serve((path) => {
      if (path === "/api/ops/update/status")
        return json({ state: "running", exit_code: null, log_tail: "[update] building images" });
      if (path === "/api/ops/updates")
        return json({
          server: {
            sha: "abc",
            describe: "v1",
            built: "2026-12-24T15:00:00Z",
            behind: 2,
            auto: false,
          },
          phone: { version: 152, running: 152, auto: true },
          watch: { version: 163, running: 163, auto: true },
          wanted: false,
        });
      return null;
    });
    render(<OpsScreen />);
    await openUpdates();
    await screen.findByText("[update] building images");
    expect(screen.getByText("Left out of Update now")).toBeInTheDocument();
    expect(screen.getAllByText("Updating…")).toHaveLength(1);
  });

  it("closed, says in one line what has an update waiting", async () => {
    const updates = (behind: number, phone: number, watchOn = true) => ({
      server: { sha: "abc", describe: "v1", built: "2026-12-24T15:00:00Z", behind, auto: true },
      phone: { version: 152, running: phone, auto: true },
      watch: { version: 164, running: 163, auto: watchOn },
      wanted: false,
    });
    let u = updates(6, 149, false);
    serve((path) => (path === "/api/ops/updates" ? json(u) : null));
    const { unmount } = render(<OpsScreen />);
    const head = await screen.findByRole("button", { name: /^Updates/ });
    expect(head).toHaveAttribute("aria-expanded", "false");
    // The watch has one too, but its switch is off: only what will update counts.
    expect(await screen.findByText("New for the server and phone · watch off")).toBeInTheDocument();
    expect(screen.queryByRole("switch")).toBeNull();
    unmount();
    u = { ...updates(0, 152), watch: { version: 163, running: 163, auto: true } };
    render(<OpsScreen />);
    expect(await screen.findByText("All up to date")).toBeInTheDocument();
  });

  it("says what Update now will do, and does nothing with every switch off", async () => {
    expect(updateScope(["server", "phone", "watch"])).toBe(
      "The server, then the phone and the watch",
    );
    expect(updateScope(["phone", "watch"])).toBe("The phone and the watch");
    expect(updateScope(["server"])).toBe("The server");
    expect(updateScope(["watch"])).toBe("The watch");
    const off = { auto: false, version: null, running: null };
    serve((path) =>
      path === "/api/ops/updates"
        ? json({
            server: { sha: "a", describe: "v1", built: "x", behind: 0, ...off, auto: false },
            phone: off,
            watch: off,
            wanted: false,
          })
        : null,
    );
    render(<OpsScreen />);
    expect(
      await screen.findByText("Every switch is off", { selector: ".ops-updates-line" }),
    ).toBeInTheDocument();
    await openUpdates();
    expect(screen.getByRole("button", { name: /^Update now/ })).toBeDisabled();
  });

  it("Update now leaves a server switched off out", async () => {
    serve((path, init) =>
      path === "/api/ops/updates/now" && init?.method === "POST"
        ? json({ server: "off" }, 202)
        : null,
    );
    render(<OpsScreen />);
    await openUpdates();
    fireEvent.click(await screen.findByRole("button", { name: /^Update now/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Tap again to update/ }));
    expect(await screen.findByText(/switch is off, so it was left out/)).toBeInTheDocument();
    expect(screen.queryByText("Updating…")).toBeNull();
  });

  it("Update now leaves a server already on the latest main alone", async () => {
    let posted = 0;
    serve((path, init) => {
      if (path === "/api/ops/updates/now" && init?.method === "POST") {
        posted += 1;
        return json({ server: "current" }, 202);
      }
      return null;
    });
    render(<OpsScreen />);
    await openUpdates();
    fireEvent.click(await screen.findByRole("button", { name: /^Update now/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Tap again to update/ }));
    expect(await screen.findByText(/already on the latest main/)).toBeInTheDocument();
    expect(posted).toBe(1);
    expect(screen.queryByText("Updating…")).toBeNull();
    expect(screen.getByRole("button", { name: /^Update now/ })).toBeInTheDocument();
  });

  it("offers the phone's install tap and the watch's update in their rows", async () => {
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue("Chrome/155 JBrainOwner/150");
    const update = vi.fn();
    window.__jbrainUpdateWatch = update;
    serve((path) =>
      path === "/api/ops/updates"
        ? json({
            server: { sha: "abc", describe: "v1", built: "x", behind: 0, auto: false },
            phone: { version: 152, running: 150, auto: true },
            watch: { version: 163, running: 160, auto: true },
            wanted: false,
          })
        : null,
    );
    try {
      render(<OpsScreen />);
      await openUpdates();
      const link = await screen.findByRole("link", { name: "Install it now" });
      expect(link).toHaveAttribute("href", "/api/owner-devices/app/jbrain.apk");
      const seen = (e: Event) => e.preventDefault();
      document.addEventListener("click", seen);
      try {
        fireEvent.click(link);
        expect(link).toHaveTextContent("Downloading…");
      } finally {
        document.removeEventListener("click", seen);
      }
      fireEvent.click(screen.getByRole("button", { name: "Update the watch" }));
      expect(update).toHaveBeenCalledOnce();
    } finally {
      window.__jbrainUpdateWatch = undefined;
    }
  });

  it("offers no watch update while the watch runs the box's build", async () => {
    window.__jbrainUpdateWatch = vi.fn();
    let running: number | null = 163;
    serve((path) =>
      path === "/api/ops/updates"
        ? json({
            server: { sha: "abc", describe: "v1", built: "x", behind: 0, auto: false },
            phone: { version: 150, running: 150, auto: true },
            watch: { version: 163, running, auto: true },
            wanted: false,
          })
        : null,
    );
    try {
      const { unmount } = render(<OpsScreen />);
      await openUpdates();
      expect(await screen.findByText("Running 163 · box has 163")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Update the watch" })).toBeNull();
      unmount();
      // A watch that hasn't said its version may still be behind.
      running = null;
      render(<OpsScreen />);
      await openUpdates();
      expect(await screen.findByRole("button", { name: "Update the watch" })).toBeInTheDocument();
    } finally {
      window.__jbrainUpdateWatch = undefined;
    }
  });

  it("updates the watch on this page where the app's bridge can", async () => {
    const native = vi.fn();
    window.__jbrainUpdateWatch = native;
    window.__jbrainNative = {
      version: 1,
      capabilities: () => ["watch.v1"],
      call: async () => ({ ok: true }),
    };
    serve((path) =>
      path === "/api/ops/updates"
        ? json({
            server: { sha: "abc", describe: "v1", built: "x", behind: 0, auto: false },
            phone: { version: 150, running: 150, auto: true },
            watch: { version: 163, running: 160, auto: true },
            wanted: false,
          })
        : null,
    );
    try {
      render(<OpsScreen />);
      await openUpdates();
      fireEvent.click(await screen.findByRole("button", { name: "Update the watch" }));
      expect(await screen.findByText("Turn on wireless debugging")).toBeInTheDocument();
      expect(screen.getByText(/Step 1 of 3/)).toBeInTheDocument();
      expect(native).not.toHaveBeenCalled();
    } finally {
      window.__jbrainUpdateWatch = undefined;
      window.__jbrainNative = undefined;
    }
  });

  it("says a target switched off is left out of Update now", async () => {
    serve((path) => {
      if (path === "/api/ops/updates")
        return json({
          server: { sha: "unknown", describe: "unknown", built: "unknown", behind: 0, auto: false },
          phone: { version: null, running: null, auto: true },
          watch: { version: null, running: null, auto: true },
          wanted: false,
        });
      return null;
    });
    render(<OpsScreen />);
    const card = await screen.findByRole("region", { name: "Updates" });
    await openUpdates();
    expect(await within(card).findByText("Left out of Update now")).toBeInTheDocument();
    expect(within(card).getAllByText("The box has none yet")).toHaveLength(2);
    expect(within(card).getByText("Version not known")).toBeInTheDocument();
    expect(within(card).getAllByText("Running version not reported yet")).toHaveLength(2);
  });

  it("says why the box refused Update now", async () => {
    serve((path, init) =>
      path === "/api/ops/updates/now" && init?.method === "POST"
        ? json({ detail: "a disk cleanup is running; try again shortly" }, 409)
        : null,
    );
    render(<OpsScreen />);
    await openUpdates();
    fireEvent.click(await screen.findByRole("button", { name: /^Update now/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Tap again to update/ }));
    expect(
      await screen.findByText("a disk cleanup is running; try again shortly"),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Update now/ })).toBeInTheDocument();
  });

  it("reopening the app attaches to an update already running", async () => {
    serve((path) =>
      path === "/api/ops/update/status"
        ? json({ state: "running", exit_code: null, log_tail: "[update] building images" })
        : null,
    );
    render(<OpsScreen />);
    // Closed, its one line says so; open, the log.
    expect(await screen.findByText("Update running")).toBeInTheDocument();
    await openUpdates();
    expect(screen.getByText("Updating…")).toBeInTheDocument();
    expect(screen.getByText("[update] building images")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Update now/ })).toBeNull();
  });

  it("opening the app while the stack restarts keeps asking until it attaches", async () => {
    let reads = 0;
    serve((path) => {
      if (path !== "/api/ops/update/status") return null;
      reads += 1;
      return reads === 1
        ? new Response(null, { status: 502 })
        : json({ state: "running", exit_code: null, log_tail: "[update] restarting stack" });
    });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      render(<OpsScreen />);
      await act(() => vi.advanceTimersByTimeAsync(3000));
      expect(await screen.findByText("Update running")).toBeInTheDocument();
      await openUpdates();
      expect(screen.getByText("[update] restarting stack")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("reopening shows a recent update's result once, until it is dismissed", async () => {
    localStorage.removeItem("jbrain.ops.update-seen");
    const finished = new Date(Date.now() - 5 * 60 * 1000).toISOString();
    serve((path) =>
      path === "/api/ops/update/status"
        ? json({
            state: "exited",
            exit_code: 1,
            log_tail: "[update] image build failed",
            finished_at: finished,
          })
        : null,
    );
    const { unmount } = render(<OpsScreen />);
    // A failure opens the card: its log says why.
    expect(await screen.findByText("Update failed — see log.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Updates/ })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(await screen.findByRole("button", { name: /^Update now/ })).toBeInTheDocument();
    unmount();

    render(<OpsScreen />);
    await openUpdates();
    expect(await screen.findByRole("button", { name: /^Update now/ })).toBeInTheDocument();
    expect(screen.queryByText("Update failed — see log.")).toBeNull();
  });

  it("an old finished update leaves the card idle on open", async () => {
    serve((path) =>
      path === "/api/ops/update/status"
        ? json({
            state: "exited",
            exit_code: 0,
            log_tail: "[update] complete",
            finished_at: "2026-01-01T00:00:00Z",
          })
        : null,
    );
    render(<OpsScreen />);
    await openUpdates();
    expect(await screen.findByRole("button", { name: /^Update now/ })).toBeInTheDocument();
    expect(screen.queryByText("Update complete.")).toBeNull();
  });

  it("a service row pulls its own log tail and copies it with one button", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    serve((path) =>
      path.startsWith("/api/ops/logs/api")
        ? new Response("api line one\napi line two", { status: 200 })
        : null,
    );

    render(<OpsScreen />);
    await openTile("Services");
    fireEvent.click(await screen.findByRole("button", { name: /Core/ }));
    fireEvent.click(screen.getByText("api"));

    expect(await screen.findByText("api line one", { exact: false })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Copy logs" }));

    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith("api line one\napi line two");
  });

  it("shows an error when the status request fails", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 500 }));
    render(<OpsScreen />);
    // History surfaces its own alert too, so assert the failure is reported, not that it's alone.
    const alerts = await screen.findAllByRole("alert");
    expect(alerts.some((el) => el.textContent?.includes("Request failed: 500"))).toBe(true);
  });

  it("offers Stop and Start but no per-service Rebuild, and stops a service", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    serve((path, init) => {
      if (path.startsWith("/api/ops/logs/")) return new Response("log", { status: 200 });
      if (path === "/api/ops/stop" && init?.method === "POST")
        return new Response(null, { status: 202 });
      return null;
    });

    render(<OpsScreen />);
    await openTile("Services");
    fireEvent.click(await screen.findByRole("button", { name: /Core/ }));
    // api is running -> Stop; worker is exited -> Start.
    fireEvent.click(screen.getByText("api"));
    expect(await screen.findByRole("button", { name: "Stop" })).toBeInTheDocument();
    fireEvent.click(screen.getByText("worker"));
    expect(await screen.findByRole("button", { name: "Start" })).toBeInTheDocument();
    // Update rebuilds everything; a per-service rebuild is no longer offered.
    expect(screen.queryByRole("button", { name: "Rebuild" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([u, i]) => String(u) === "/api/ops/stop" && (i?.method ?? "") === "POST",
        ),
      ).toBe(true),
    );
  });

  it("opens the Runs surface from its tile", async () => {
    serve((path) => {
      // The list is filtered server-side, so the client sends a query string.
      if (path === "/api/runs" || path.startsWith("/api/runs?"))
        return json([
          {
            id: "r1",
            kind: "integration",
            status: "running",
            name: "integrate_note",
            started_at: new Date().toISOString(),
            duration_ms: null,
            step_count: 3,
            cost_tokens: 4100,
            last_error: null,
            progress_note: null,
          },
        ]);
      if (path.startsWith("/api/runs/stats"))
        return json({
          active: 1,
          failed_today: 0,
          tokens_today: 4100,
          by_kind: { agent: 0, integration: 1, pipeline: 0 },
        });
      return null;
    });

    render(<OpsScreen />);
    await openTile("Runs");
    expect(await screen.findByText("Recent runs")).toBeInTheDocument();
    expect(await screen.findByText("integrate_note")).toBeInTheDocument();
  });

  it("turns the Host tile red when a setting is wrong, and explains it on its page", async () => {
    // A health panel nobody opens is not a health panel. The setting that cost a freeze was
    // invisible for weeks; a quiet tile would have kept it that way.
    serve((path) => (path === "/api/ops/host-settings" ? json(HOST_SETTINGS_BAD) : null));
    render(<OpsScreen />);

    const tile = await screen.findByRole("button", { name: /^Host: 1 issue/ });
    expect(tile.querySelector(".ops-tile-dot.bad")).not.toBeNull();
    fireEvent.click(tile);
    expect(await screen.findByText("ttm.pages_limit")).toBeInTheDocument();
    expect(screen.getByText(/124 GiB/)).toBeInTheDocument();
    expect(screen.getByText(/DISABLED/)).toBeInTheDocument();
    // And it says plainly that no button here will fix it.
    expect(screen.getByText(/Needs host access/)).toBeInTheDocument();
  });

  it("keeps the Host tile quiet when every host setting holds", async () => {
    serve((path) => (path === "/api/ops/host-settings" ? json(HOST_SETTINGS_OK) : null));
    render(<OpsScreen />);
    const tile = await screen.findByRole("button", { name: /^Host: all good/ });
    expect(tile.querySelector(".ops-tile-dot")).toBeNull();
  });

  it("counts a box health finding on the Host tile and shows its evidence", async () => {
    const health = {
      findings: [
        {
          id: "gpu.reset",
          severity: "critical",
          title: "The GPU hung or was reset (2 times)",
          advice: "Run Ops → Update, which restarts the engines.",
          evidence: ["1 h ago: amdgpu: GPU reset begin!"],
        },
      ],
      log_read: true,
      log_reaches_s: 0,
    };
    serve((path) =>
      path === "/api/ops/host-settings" ? json({ ...HOST_SETTINGS_OK, health }) : null,
    );
    render(<OpsScreen />);

    const tile = await screen.findByRole("button", { name: /^Host: 1 issue/ });
    fireEvent.click(tile);
    expect(await screen.findByText("The GPU hung or was reset (2 times)")).toBeInTheDocument();
    expect(screen.getByText("1 h ago: amdgpu: GPU reset begin!")).toBeInTheDocument();
  });

  it("shows a note without counting it as an issue", async () => {
    const health = {
      findings: [
        {
          id: "memory.fragmented",
          severity: "note",
          title: "Free memory is scattered (no action needed)",
          advice: "Nothing needs doing unless the model feels slow.",
          evidence: ["0.4 of 44.0 GiB free is in runs of 2 MiB or more"],
        },
      ],
      log_read: true,
      log_reaches_s: 0,
    };
    serve((path) =>
      path === "/api/ops/host-settings" ? json({ ...HOST_SETTINGS_OK, health }) : null,
    );
    render(<OpsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /^Host: all good/ }));
    expect(
      await screen.findByText("Free memory is scattered (no action needed)"),
    ).toBeInTheDocument();
    expect(screen.getByText(/No current problems in the kernel log/)).toBeInTheDocument();
  });

  it("says when the box is clean and when the check could not run", async () => {
    const clean = { findings: [], log_read: true, log_reaches_s: 2 * 86400 };
    serve((path) =>
      path === "/api/ops/host-settings" ? json({ ...HOST_SETTINGS_OK, health: clean }) : null,
    );
    const { unmount } = render(<OpsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /^Host: all good/ }));
    expect(
      await screen.findByText(/No problems in the kernel log \(since 2 d after boot\)/),
    ).toBeInTheDocument();
    unmount();

    serve((path) =>
      path === "/api/ops/host-settings" ? json({ ...HOST_SETTINGS_OK, health: null }) : null,
    );
    render(<OpsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /^Host: all good/ }));
    expect(await screen.findByText("The box health check could not run.")).toBeInTheDocument();
  });

  it("survives the host-settings check being unavailable", async () => {
    // Best-effort: an older box without the endpoint must not break the Ops screen.
    serve();
    render(<OpsScreen />);
    expect(await screen.findByRole("button", { name: /^Host: unavailable/ })).toBeInTheDocument();
    await openTile("Services");
    expect(await screen.findByRole("button", { name: /Core/ })).toBeInTheDocument();
  });

  it("a page climbs back to the grid", async () => {
    serve();
    render(<OpsScreen />);
    await openTile("Storage");
    expect(await screen.findByText("Database")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.queryByText("Database")).toBeNull();
  });
});

describe("OpsScreen engine", () => {
  afterEach(() => {
    resetEngineStore();
    vi.unstubAllGlobals();
  });

  function serveEngine(state = engineState()) {
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) => {
        const hit = baseMock(input);
        if (hit) return hit;
        if (String(input) === "/api/settings/llm/engine") return json(state);
        return json({ detail: "nope" }, 404);
      }),
    );
  }

  it("names the serving engine on its tile and on its page", async () => {
    resetEngineStore();
    serveEngine(engineState());
    setEngineState(engineState());
    render(<OpsScreen />);
    expect(await screen.findByRole("button", { name: /^Engine: Gufo/ })).toBeInTheDocument();
    await openTile("Engine");
    expect(await screen.findByText("Gufo · Qwen4 35B-A3B · 2M · q8_0")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Local engine" })).toBeNull();
    // Keep chats on disk and the disk budget sized the retired engines' slot files; Gufo's own
    // disk tier is fixed per model, so the page offers neither.
    expect(screen.queryByRole("switch", { name: /Keep chats on disk/ })).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Prompt cache disk budget" })).toBeNull();
  });

  it("the engine banner's Details lands on the Engine page", async () => {
    resetEngineStore();
    serveEngine();
    render(<OpsScreen />);
    await screen.findByRole("region", { name: "Vitals" });
    act(() => openEngineCard());
    expect(await screen.findByText("Gufo · Qwen4 35B-A3B · 2M · q8_0")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back" })).toHaveTextContent("Engine");
  });
});

describe("the kept Ops numbers", () => {
  it("keep no process command lines on the device", () => {
    expect(keptMetrics(METRICS).processes).toEqual([]);
    expect(keptMetrics(METRICS).gpu_busy_percent).toBe(41);
  });

  it("say how old they are in minutes, then hours", () => {
    const now = 10 * 3600_000;
    expect(keptLabel(now - 20_000, now)).toBe("from just now");
    expect(keptLabel(now - 5 * 60_000, now)).toBe("from 5 min ago");
    expect(keptLabel(now - 3 * 3600_000, now)).toBe("from 3 h ago");
  });
});
