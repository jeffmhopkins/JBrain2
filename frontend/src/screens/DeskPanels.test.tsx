import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PanelStatusOut } from "../api/client";
import { agedBy, panelsSummary, quietWarning } from "./DeskPanels";
import { DeviceSettingsScreen } from "./DeviceSettingsScreen";

// Device settings → Desk panels: everything a panel is set up with, moved from jpanel's Panels
// tab (owner 2026-12-24), whose tests now assert it is gone there. The cases came along with the
// controls; what each guards against is unchanged.

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** The fleet: one row per UNIT, as the box collapses a panel's flashes. */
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

/** The requests each case cares about; everything else 404s, as a real box would. */
function box(
  opts: {
    panels?: unknown[];
    rename?: (init?: RequestInit) => Response;
    revoke?: () => Response;
    appearance?: unknown;
    appearancePut?: (init?: RequestInit) => Response;
    settings?: unknown;
    settingsPut?: (sent: Record<string, unknown>) => Response;
    agent?: (path: string) => Response;
    agentPut?: (path: string, init?: RequestInit) => Response;
  } = {},
) {
  return async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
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
    return new Response(null, { status: 404 });
  };
}

/** Device settings, opened on Desk panels, once the panels are listed. */
async function renderPanels(initialPanel?: string): Promise<void> {
  render(
    <DeviceSettingsScreen
      deviceLabel="Test device"
      onLogout={() => {}}
      initialCategory="panels"
      initialPanel={initialPanel}
    />,
  );
  await vi.waitFor(() => screen.getByText("the other one"));
}

/** Opens the setting line titled `title`. */
function openLine(title: string): void {
  const names = [...document.querySelectorAll(".sl-name")].filter((n) => n.textContent === title);
  if (names.length !== 1) throw new Error(`${names.length} lines titled ${title}`);
  fireEvent.click(names[0]?.closest("button") as HTMLElement);
}

function line(title: string): HTMLElement {
  const name = [...document.querySelectorAll(".sl-name")].find((n) => n.textContent === title);
  return name?.closest(".sl-line") as HTMLElement;
}

afterEach(() => {
  localStorage.clear();
});

describe("the Desk panels category", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("counts the panels and the ones not reporting on its closed row", () => {
    expect(panelsSummary(null)).toBe("");
    expect(panelsSummary([])).toBe("None");
    expect(panelsSummary(PANELS as never)).toBe("2 panels · 1 not reporting");
  });

  it("warns on a panel's line while it is not reporting, and says changes wait", async () => {
    const quiet = { ...PANELS[0], age_s: 3 * 60 * 60 };
    fetchMock.mockImplementation(box({ panels: [quiet, PANELS[1]] }));
    await renderPanels();
    expect(line("the other one")).toHaveTextContent(
      /Not reporting since .*\. Changes wait until it is back\./,
    );
    expect(line("Jeff")).toHaveTextContent("Has never reported. Changes wait until it does.");
    expect(quietWarning(PANELS[0] as never)).toBeNull();
  });

  it("shows the display's alarms and its own settings, and none on a pet panel", async () => {
    fetchMock.mockImplementation(box());
    await renderPanels();
    openLine("the other one");
    expect(screen.queryByRole("region", { name: "Panel settings" })).toBeNull();
    openLine("Jeff");
    expect(await screen.findByRole("region", { name: "Panel settings" })).toBeInTheDocument();
    expect(within(line("Jeff")).getByText("Alarms")).toBeInTheDocument();
  });

  it("opens one panel's line on arrival, as a turned-away notice asks", async () => {
    fetchMock.mockImplementation(box());
    await renderPanels("panel-desk");
    expect(line("Jeff").querySelector("button")).toHaveAttribute("aria-expanded", "true");
  });

  it("scrolls to the deep-linked Notices once, not again on a fold and reopen", async () => {
    const scroll = vi.fn();
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = scroll;
    try {
      const rest = box();
      fetchMock.mockImplementation(async (input, init) =>
        String(input) === "/api/endpoint/panels/panel-desk/settings"
          ? json({
              supported: true,
              reported: { notif_accept: 1 },
              reported_s: 40,
              online: true,
              pending: {},
              version: 0,
              zones: ["Chicago"],
              night_colors: ["Red"],
            })
          : rest(input, init),
      );
      await renderPanels("panel-desk");
      await waitFor(() => expect(scroll).toHaveBeenCalledOnce());
      openLine("Jeff");
      expect(screen.queryByRole("region", { name: "Panel settings" })).toBeNull();
      openLine("Jeff");
      expect(await screen.findByRole("region", { name: "Panel settings" })).toBeInTheDocument();
      await waitFor(() => expect(within(line("Jeff")).getByText("Alarms")).toBeInTheDocument());
      expect(scroll).toHaveBeenCalledOnce();
    } finally {
      Element.prototype.scrollIntoView = original;
    }
  });

  it("turns the debug overlay on, keeping the other knobs as they were", async () => {
    const sent: Record<string, unknown>[] = [];
    fetchMock.mockImplementation(
      box({
        settingsPut: (body) => {
          sent.push(body);
          return json(body);
        },
      }),
    );
    await renderPanels();
    // A plain on/off: its switch is the row, flipped in one tap once the settings are read.
    const overlay = await screen.findByRole("switch", { name: "Debug overlay" });
    await waitFor(() => expect(overlay).toBeEnabled());
    fireEvent.click(overlay);
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ debug_overlay: true, volume: 70, mic_gain_db: 30 });
  });
});

describe("a panel's name, and retiring it", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  async function openPanels(): Promise<void> {
    await renderPanels();
    openLine("the other one");
  }

  it("names a panel that has never had one, with no cable", async () => {
    /* THE ROUTE HAD NO UI AT ALL. A unit enrolled without a name answers to "the other one"
       forever — in the PWA thread and in its sibling's pop-up — and until this the only way to
       correct it was to re-flash over USB, which is a terminal by another name (CLAUDE.md #10). */
    const sent: string[] = [];
    fetchMock.mockImplementation(
      box({
        rename: (init) => {
          sent.push(JSON.parse(String(init?.body)).name);
          return json({ device_id: "panel-quorra", name: "Quorra", keys: 4 });
        },
      }),
    );
    await openPanels();

    fireEvent.click(screen.getAllByRole("button", { name: "Rename" })[0] as HTMLElement);
    const input = screen.getByLabelText(/Call it/);
    fireEvent.change(input, { target: { value: "Quorra" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(sent).toEqual(["Quorra"]));
  });

  it("says how many device keys moved with the name", async () => {
    /* Routinely not one: every flash mints a fresh key and nothing retires the old one, and they
       all have to move together or the roster grows a second "the other one". */
    fetchMock.mockImplementation(
      box({ rename: () => json({ device_id: "panel-quorra", name: "NORA", keys: 3 }) }),
    );
    await openPanels();
    fireEvent.click(screen.getAllByRole("button", { name: "Rename" })[0] as HTMLElement);
    fireEvent.change(screen.getByLabelText(/Call it/), { target: { value: "Nora" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(
      await screen.findByText("Now NORA — 3 device keys moved (every flash mints one)."),
    ).toBeInTheDocument();
  });

  it("refuses a name the panel's font cannot draw, before asking the box", async () => {
    /* `font.c` has 5x7 cells for A-Z, the digits, space, hyphen and full stop, and a character
       it does not have draws as NOTHING — so "O'Brien" would reach a four-year-old as a pop-up
       from someone missing a letter. The box refuses it too; this is so the owner finds out
       while still typing rather than after a round trip. */
    fetchMock.mockImplementation(box());
    await openPanels();

    fireEvent.click(screen.getAllByRole("button", { name: "Rename" })[0] as HTMLElement);
    fireEvent.change(screen.getByLabelText(/Call it/), { target: { value: "O'Brien" } });
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.change(screen.getByLabelText(/Call it/), { target: { value: "Quorra" } });
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(
      false,
    );

    // Nothing was asked of the box while the name was unusable.
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/name"))).toBe(false);
  });

  it("revokes only on the second tap", async () => {
    /* One tap must not retire a panel on a child's wall. The same two-step the phone rail uses,
       because the consequence is the same and the owner should not learn two idioms for it. */
    let revoked = 0;
    fetchMock.mockImplementation(
      box({
        revoke: () => {
          revoked += 1;
          return json({ name: "the other one", keys: 2 });
        },
      }),
    );
    await openPanels();

    const [revoke] = screen.getAllByRole("button", { name: "Revoke" });
    fireEvent.click(revoke as HTMLElement);
    expect(screen.getByRole("button", { name: "Tap again to revoke" })).toBeInTheDocument();
    expect(revoked).toBe(0);

    fireEvent.click(screen.getByRole("button", { name: "Tap again to revoke" }));
    await waitFor(() => expect(revoked).toBe(1));
  });

  it("disarms a revoke that is walked away from", async () => {
    /* IT NEVER DISARMED. An owner who tapped "Revoke", thought better of it and put the phone
       down left a panel one stray tap from retirement — and that tap, minutes later, would not
       have looked like the confirmation of anything. Walking away should mean canceling. */
    vi.useFakeTimers();
    try {
      let revoked = 0;
      fetchMock.mockImplementation(
        box({
          revoke: () => {
            revoked += 1;
            return json({ name: "Quorra", keys: 13 });
          },
        }),
      );
      await openPanels();

      fireEvent.click(screen.getAllByRole("button", { name: "Revoke" })[0] as HTMLElement);
      expect(screen.getByRole("button", { name: "Tap again to revoke" })).toBeInTheDocument();

      await act(async () => {
        vi.advanceTimersByTime(3_000);
      });

      // Back to the resting label, and the next tap arms rather than revoking.
      expect(screen.queryByRole("button", { name: "Tap again to revoke" })).toBeNull();
      fireEvent.click(screen.getAllByRole("button", { name: "Revoke" })[0] as HTMLElement);
      expect(revoked).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("the pet on a panel", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  async function openPet(): Promise<void> {
    await renderPanels();
    openLine("the other one");
    fireEvent.click(screen.getAllByRole("button", { name: "Its pet" })[0] as HTMLElement);
  }

  it("renames the pet and picks its body in one save", async () => {
    /* THE NAME IS THE WAKE WORD. `vocab.c` builds its listen phrase as `hey <name>` and the
       label above the pet's head is the last word of it, so this changes what a four-year-old
       SAYS to the thing on her wall — which is why the file asked for it and why a rebuild,
       being a cable, was never an answer. Both fields go in one PUT because they are one
       question; two saves would let the owner walk away half-changed. */
    const sent: unknown[] = [];
    fetchMock.mockImplementation(
      box({
        appearance: { pet_name: "", form: "ostrich" },
        appearancePut: (init) => {
          sent.push(JSON.parse(String(init?.body)));
          return json({ pet_name: "Pip", form: "robot" });
        },
      }),
    );
    await openPet();

    const name = await screen.findByLabelText(/Its name/);
    fireEvent.change(name, { target: { value: "Pip" } });
    fireEvent.click(screen.getByRole("radio", { name: "Robot" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(sent).toEqual([{ pet_name: "Pip", form: "robot" }]));
  });

  it("shows what they will have to say, as they type it", async () => {
    /* The owner is choosing a word two four-year-olds must be able to say and a speech model
       must be able to hear. Showing the phrase makes that concrete while there is still time to
       pick a different one. */
    fetchMock.mockImplementation(box({ appearance: { pet_name: "", form: "ostrich" } }));
    await openPet();
    fireEvent.change(await screen.findByLabelText(/Its name/), { target: { value: "Pip" } });
    expect(screen.getByText(/hey pip/i)).toBeInTheDocument();
  });

  it("refuses a name the font cannot draw and the model cannot hear", async () => {
    /* Two unrelated systems constrain this and the stricter wins: the 5x7 font has no glyph for
       an apostrophe and draws it as NOTHING, and MultiNet matches phonemes, so digits are not
       sayable at all. Caught while typing rather than after a round trip. */
    fetchMock.mockImplementation(box({ appearance: { pet_name: "", form: "ostrich" } }));
    await openPet();
    const name = await screen.findByLabelText(/Its name/);

    fireEvent.change(name, { target: { value: "R2D2" } });
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.change(name, { target: { value: "Pip" } });
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(
      false,
    );
  });

  it("allows an empty name, which keeps the one the firmware shipped with", async () => {
    /* Empty must not mean "no name": a blank would leave a child saying something the panel
       cannot hear at all. It means "leave it alone", and the box reads it the same way. */
    fetchMock.mockImplementation(box({ appearance: { pet_name: "Pip", form: "robot" } }));
    await openPet();
    fireEvent.change(await screen.findByLabelText(/Its name/), { target: { value: "" } });
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(
      false,
    );
  });

  it("opens on what the panel actually has, not on a default", async () => {
    /* Opening on a default would overwrite a real setting the moment the owner pressed save,
       without ever showing him what he was replacing. */
    fetchMock.mockImplementation(box({ appearance: { pet_name: "Nim", form: "robot" } }));
    await openPet();
    expect(((await screen.findByLabelText(/Its name/)) as HTMLInputElement).value).toBe("Nim");
    expect((screen.getByRole("radio", { name: "Robot" }) as HTMLInputElement).checked).toBe(true);
  });
});

describe("the shared panel knobs", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  async function openPanels(line: string): Promise<void> {
    await renderPanels();
    openLine(line);
  }

  it("takes the save note back down, so it cannot be read as confirming the next knob", async () => {
    /* "Saved." went up on the first save and stayed up for the life of the screen. Turn the
       brightness minutes later and a note about the volume is still sitting under it, which is
       the one thing a confirmation must never do — confirm something it did not witness. */
    vi.useFakeTimers();
    try {
      fetchMock.mockImplementation(box());
      await openPanels("Volume");

      const vol = screen.getByLabelText(/Speaker volume/);
      fireEvent.change(vol, { target: { value: "40" } });
      fireEvent.pointerUp(vol);
      await vi.waitFor(() => screen.getByText(/^Saved\./));

      await act(async () => {
        vi.advanceTimersByTime(4_000);
      });
      expect(screen.queryByText(/^Saved\./)).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("holds the lines' places while the settings are still in flight", async () => {
    /* It rendered `null` until the settings landed, so the knobs popped into existence a beat
       after the panel list had already painted — and shoved every row down the screen, under a
       thumb that was by then already moving towards one of them. */
    // Typed up front rather than inferred: TypeScript narrows an assignment made inside a
    // Promise executor to the initializer, and `release?.()` below then reads as `never`.
    let release: () => void = () => {};
    const held = new Promise<void>((r) => {
      release = r;
    });
    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === "/api/endpoint/settings") {
        await held;
      }
      return box()(input, init);
    });
    await openPanels("Volume");

    // The lines are on screen before the numbers are, so nothing below them moves.
    expect(screen.getByText("Microphone")).toBeInTheDocument();
    expect(screen.getByText("Reading the settings…")).toBeInTheDocument();

    release();
    expect(await screen.findByLabelText(/Speaker volume/)).toBeInTheDocument();
    expect(screen.queryByText("Reading the settings…")).toBeNull();
  });

  it("turns the microphone AGC on, which nothing outside the debug console could do", async () => {
    /* The owner: "we need the auto gain control from panel mic too, it was way too quiet."
       Both panels run the same gain and their last readings were a clipping 32767 and a
       near-silent 814 — one constant cannot serve both. Reachable from the PWA because the
       owner has no terminal, and a setting he cannot reach is a setting he does not have. */
    const sent: Record<string, unknown>[] = [];
    fetchMock.mockImplementation(
      box({
        settingsPut: (body) => {
          sent.push(body);
          return json(body);
        },
      }),
    );
    await openPanels("Microphone");

    const agc = (await screen.findByRole("checkbox", {
      name: /Automatic microphone gain/,
    })) as HTMLInputElement;
    expect(agc.checked).toBe(false);
    fireEvent.click(agc);

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]?.mic_agc).toBe(true);
    // The other knobs ride along unchanged rather than being reset to defaults by a partial PUT.
    expect(sent[0]?.volume).toBe(70);
    expect(sent[0]?.mic_gain_db).toBe(30);
  });

  it("shows what the box CLAMPED, not what was asked for", async () => {
    /* The box clamps rather than rejects. Echoing the typed number back would let a value that
       was silently capped read as a control that ignored you. */
    fetchMock.mockImplementation(
      box({
        settings: {
          volume: 70,
          mic_gain_db: 30,
          brightness: 255,
          debug_overlay: false,
          mic_agc: false,
          dim_percent: 25,
        },
        settingsPut: () =>
          json({
            volume: 70,
            mic_gain_db: 42,
            brightness: 255,
            debug_overlay: false,
            mic_agc: false,
            dim_percent: 25,
          }),
      }),
    );
    await openPanels("Microphone");

    const gain = (await screen.findByLabelText(/Microphone gain/)) as HTMLInputElement;
    fireEvent.change(gain, { target: { value: "99" } });
    fireEvent.pointerUp(gain);

    // On the knob and on the line's value alike.
    await waitFor(() => expect(screen.getAllByText("42 dB")).toHaveLength(2));
  });
});

describe("how dim dim is", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows the resulting brightness, not just the percentage", async () => {
    /* THE WHOLE REASON THIS CONTROL EXISTS. The owner: "the bird was sleeping when I saw it this
       morning I think, but the screen wasn't dimmed." It WAS — a quarter of 255 is 63, and 63
       does not read as dim in a bedroom. A percentage alone would hide exactly the number that
       misled us, so the control shows what the panel will actually be set to. */
    const sent: Record<string, unknown>[] = [];
    fetchMock.mockImplementation(
      box({
        settings: {
          volume: 70,
          mic_gain_db: 30,
          brightness: 255,
          debug_overlay: false,
          mic_agc: false,
          dim_percent: 25,
        },
        settingsPut: (body) => {
          sent.push(body);
          return json(body);
        },
      }),
    );
    await renderPanels();
    openLine("Screen");

    // 25% of 255 is 63 — the number that looked like "not dimmed" on a bedroom wall.
    expect(await screen.findByText(/\(63 of 255\)/)).toBeInTheDocument();

    const dim = screen.getByLabelText(/Dimmed to/);
    fireEvent.change(dim, { target: { value: "10" } });
    fireEvent.pointerUp(dim);

    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]?.dim_percent).toBe(10);
  });
});

describe("the desk panel's reach into the real agents", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  async function openPanels(): Promise<void> {
    await renderPanels();
    openLine("Jeff");
  }

  it("offers the switch on the display only, reads it, and saves a flip", async () => {
    /* A pet panel never gets the agents — the box refuses it too — so the switch is drawn once,
       on the owner's own display, and opens on the box's answer rather than a default. */
    const asked: string[] = [];
    const sent: unknown[] = [];
    fetchMock.mockImplementation(
      box({
        agent: (path) => {
          asked.push(path);
          return json({ agent_access: false });
        },
        agentPut: (path, init) => {
          sent.push([path, JSON.parse(String(init?.body))]);
          return json({ agent_access: true });
        },
      }),
    );
    await openPanels();
    const toggle = await screen.findByRole("checkbox", { name: "Talks to the full Jerv and Dave" });
    expect(
      screen.getAllByRole("checkbox", { name: "Talks to the full Jerv and Dave" }),
    ).toHaveLength(1);
    await waitFor(() => expect(toggle).not.toBeDisabled());
    expect(asked).toEqual(["/api/endpoint/panels/panel-desk/agent"]);
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).toBeChecked());
    expect(sent).toEqual([["/api/endpoint/panels/panel-desk/agent", { agent_access: true }]]);
  });

  it("says so when the box cannot be read or refuses the change", async () => {
    fetchMock.mockImplementation(box({ agent: () => json({ detail: "nope" }, 500) }));
    await openPanels();
    expect(
      await screen.findByText("Could not read whether this panel reaches Jerv."),
    ).toBeInTheDocument();
  });

  it("keeps the switch where it was when a save fails", async () => {
    fetchMock.mockImplementation(
      box({ agentPut: () => json({ detail: "only a display panel can reach the agents" }, 409) }),
    );
    await openPanels();
    const toggle = await screen.findByRole("checkbox", { name: "Talks to the full Jerv and Dave" });
    await waitFor(() => expect(toggle).not.toBeDisabled());
    fireEvent.click(toggle);
    expect(await screen.findByText(/only a display panel|Could not change it/)).toBeInTheDocument();
    expect(toggle).not.toBeChecked();
  });
});

describe("the fleet kept from the last visit", () => {
  it("is aged by the time since it was kept", () => {
    const now = 1_000_000;
    const kept = [
      { device_id: "a", age_s: 5 },
      { device_id: "b", age_s: -1 },
    ] as PanelStatusOut[];

    const shown = agedBy(kept, now - 120_000, now);

    expect(shown?.map((p) => p.age_s)).toEqual([125, -1]);
    expect(agedBy(kept, null, now)).toBe(kept);
  });
});
