import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GrowbotOverview, GrowbotPersona, GrowbotRobot, GrowbotStatus } from "../api/client";
import { GB_CAL_DEFAULTS } from "../components/GrowbotBodyControls";
import { SettingsCategory } from "../components/SettingsList";
import { THIS_PHONE_KEY } from "../growbot";
import { DeviceGrowbots } from "./DeviceGrowbots";

// Device settings → GrowBots: who wears each robot and its legs' calibration, moved from the
// GrowBot screen (whose tests now assert they are gone there). Every move still says what moved,
// in the GrowBot screen's own words.

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const NOW = Date.now();
const iso = (ago: number) => new Date(NOW - ago).toISOString();

function robot(over: Partial<GrowbotRobot> = {}): GrowbotRobot {
  return {
    code: "gb-e3b6d8",
    name: "Fish",
    created_at: iso(7 * 864e5),
    rotated_at: null,
    revoked_at: null,
    last_seen_at: iso(20_000),
    connected: true,
    ...over,
  };
}

const ME = "phone-me-0000000000001";
const P6A = "phone-p6a-000000000002";
const TAB = "phone-tab-000000000003";
const SPROUT = "00000000-0000-4000-8000-000000000001";
const BOLT = "00000000-0000-4000-8000-000000000002";
const BUDDY = "00000000-0000-4000-8000-000000000003";

function persona(over: Partial<GrowbotPersona>): GrowbotPersona {
  return {
    id: SPROUT,
    name: "Sprout",
    version: 1,
    made_from: "a fresh creature",
    phone: null,
    last_phone: null,
    opened_at: null,
    created_at: iso(30 * 864e5),
    updated_at: iso(0),
    checkpoints: 0,
    memories: 0,
    wearing: null,
    face: "lantern",
    voice: "",
    prefs: {},
    explore: true,
    ...over,
  };
}

function overview(): GrowbotOverview {
  return {
    personas: [
      persona({ phone: P6A, last_phone: P6A, opened_at: iso(120_000), wearing: "gb-e3b6d8" }),
      persona({ id: BOLT, name: "Captain Bolt", phone: ME, last_phone: ME, opened_at: iso(9e5) }),
      persona({ id: BUDDY, name: "Quorra's buddy", last_phone: TAB, opened_at: iso(2 * 864e5) }),
    ],
    phones: [
      { id: ME, label: "Pixel 8", created_at: iso(864e5), last_seen_at: iso(60_000) },
      { id: P6A, label: "Pixel 6a", created_at: iso(864e5), last_seen_at: iso(20_000) },
      { id: TAB, label: "Tamsin's tablet", created_at: iso(864e5), last_seen_at: iso(2 * 864e5) },
    ],
    body: [{ code: "gb-e3b6d8", persona: SPROUT, since: iso(120_000) }],
  };
}

const UP: GrowbotStatus = { service: "up", connected: 1, robots: [robot()] };

type Call = { path: string; method: string; body?: unknown };

function serve(status: GrowbotStatus = UP, put?: (body: unknown) => Response): { calls: Call[] } {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ path, method, body });
      if (path === "/api/growbot/status") return json(status);
      if (path === "/api/growbot/personas") return json(overview());
      if (path === "/api/growbot/body/gb-e3b6d8" && method === "PUT") {
        return put ? put(body) : json(overview());
      }
      if (path.endsWith("/cal")) return json({ cal: GB_CAL_DEFAULTS, saved: false });
      return new Response(null, { status: 404 });
    }),
  );
  return { calls };
}

function renderCategory() {
  return render(
    <SettingsCategory title="GrowBots" open onToggle={() => {}}>
      <DeviceGrowbots />
    </SettingsCategory>,
  );
}

async function openFish() {
  renderCategory();
  const name = await screen.findByText("Fish");
  fireEvent.click(name.closest("button") as HTMLElement);
}

beforeEach(() => localStorage.clear());
afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("Device settings → GrowBots", () => {
  it("reads each robot's rider on its line, and opens to the pick and its legs", async () => {
    serve();
    renderCategory();
    const name = await screen.findByText("Fish");
    const line = name.closest("button") as HTMLElement;
    await waitFor(() => expect(line).toHaveTextContent("Sprout"));
    fireEvent.click(line);
    const pick = screen.getByRole("group", { name: "Who wears Fish" });
    expect(within(pick).getByRole("radio", { name: /Sprout/ })).toBeChecked();
    expect(within(pick).getByRole("radio", { name: /Nobody/ })).toHaveAccessibleName(
      /Fish stands still\./,
    );
    expect(screen.getByText("The one it leaves carries on alone on its phone.")).toBeTruthy();
    // Calibration came along with it.
    expect(await screen.findByRole("button", { name: "Move left leg" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reset calibration" })).toBeInTheDocument();
  });

  it("hands the legs to a persona open on a phone, and says what moved", async () => {
    localStorage.setItem(THIS_PHONE_KEY, ME);
    const moved = overview();
    moved.personas = moved.personas.map((p) =>
      p.id === BOLT
        ? { ...p, wearing: "gb-e3b6d8" }
        : p.id === SPROUT
          ? { ...p, wearing: null }
          : p,
    );
    moved.body = [{ code: "gb-e3b6d8", persona: BOLT, since: iso(0) }];
    const s = serve(UP, () => json(moved));
    await openFish();
    fireEvent.click(screen.getByRole("radio", { name: /Captain Bolt/ }));
    expect(
      await screen.findByText(
        "Captain Bolt is wearing Fish on this phone. Sprout let go of Fish and carries on alone on Pixel 6a.",
      ),
    ).toBeInTheDocument();
    expect(s.calls.find((c) => c.method === "PUT")?.body).toEqual({ persona: BOLT });
    expect(screen.getByRole("radio", { name: /Captain Bolt/ })).toBeChecked();
  });

  it("lets go of the body for Nobody", async () => {
    const idle = overview();
    idle.personas = idle.personas.map((p) => ({ ...p, wearing: null }));
    idle.body = [{ code: "gb-e3b6d8", persona: null, since: iso(0) }];
    const s = serve(UP, () => json(idle));
    await openFish();
    fireEvent.click(screen.getByRole("radio", { name: /Nobody/ }));
    expect(
      await screen.findByText(
        "Sprout let go of Fish and carries on alone on Pixel 6a. Fish stands still until a persona connects.",
      ),
    ).toBeInTheDocument();
    expect(s.calls.find((c) => c.method === "PUT")?.body).toEqual({ persona: null });
  });

  it("leaves opening a persona that isn't open anywhere to the GrowBot screen", async () => {
    const s = serve();
    await openFish();
    const buddy = screen.getByRole("radio", { name: /Quorra's buddy/ });
    expect(buddy).toBeDisabled();
    expect(
      screen.getByText("not open — open it on the GrowBot screen, wearing Fish"),
    ).toBeInTheDocument();
    fireEvent.click(buddy);
    expect(s.calls.some((c) => c.method === "PUT")).toBe(false);
  });

  it("says so when the box won't change hands", async () => {
    serve(UP, () => json({ detail: "growbot is down" }, 503));
    await openFish();
    fireEvent.click(screen.getByRole("radio", { name: /Captain Bolt/ }));
    expect(await screen.findByText(/^Fish didn't change hands — /)).toBeInTheDocument();
  });

  it("marks a revoked robot and offers nothing to set on it", async () => {
    serve({ ...UP, robots: [robot({ revoked_at: iso(0) })] });
    renderCategory();
    expect(
      await screen.findByText("Its key is revoked. Reflash it from GrowBot → Body."),
    ).toBeInTheDocument();
  });
});
