import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BUILD_SHA, BUILD_TIME, buildLabel } from "../buildInfo";
import { getFontScale } from "../fontScale";
import { isLocationCaptureEnabled } from "../location";
import { getThemePref } from "../theme";
import { type DeviceCategory, DeviceSettingsScreen, WAITING_WARNING } from "./DeviceSettingsScreen";
import { readTileScheme } from "./tileScheme";

// What has to hold: every category opens in place, one at a time; the closed rows carry the
// counts and the one warning (a phone waiting to be let in); this phone's picks persist on the
// phone; the callsign saves upper-cased and only once changed; log out takes a second tap.

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const DEVICE = {
  id: "p1",
  label: "Pixel 9",
  enrolled_at: "2026-10-01T00:00:00Z",
  last_seen_at: null,
  last_ingress: null,
  revoked: false,
  confirmed: true,
  lapsed: false,
  words: ["amber"],
};

const CAMERA = { id: "c1", name: "Porch", host: "192.168.1.40", user: "root", has_password: true };

function fakeBox(
  opts: { waiting?: boolean; timezone?: string; cameras?: (typeof CAMERA)[] | "fail" } = {},
) {
  const puts: unknown[] = [];
  const state = { callsign: "", cameras: opts.cameras ?? [] };
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (path === "/api/settings") {
        if (method === "PUT") {
          const body = JSON.parse(String(init?.body));
          puts.push(body);
          state.callsign = body.owner_callsign;
        }
        return json({ owner_timezone: opts.timezone ?? null, owner_callsign: state.callsign });
      }
      if (path === "/api/owner-devices") {
        return json(
          opts.waiting
            ? [DEVICE, { ...DEVICE, id: "p2", label: "Pixel 9 Pro", confirmed: false }]
            : [DEVICE],
        );
      }
      if (path === "/api/themes") return json({ themes: [] });
      if (path === "/api/sdr/radios") return json({ radios: [] });
      if (path === "/api/jcontrol") return json({ pcs: [] });
      if (path === "/api/endpoint/status") return json({ panels: [] });
      if (path === "/api/growbot/status") return json({ service: "up", connected: 0, robots: [] });
      if (path === "/api/locations/devices") return json([]);
      if (path === "/api/settings/cameras") {
        return state.cameras === "fail"
          ? json({ detail: "down" }, 503)
          : json({ cameras: state.cameras });
      }
      return json({ detail: "unexpected" }, 500);
    }),
  );
  return { puts, state };
}

function row(title: string): HTMLElement {
  const names = [...document.querySelectorAll(".sl-name")].filter((n) => n.textContent === title);
  if (names.length !== 1) throw new Error(`${names.length} rows titled ${title}`);
  // A read-only value is no button: it doesn't open.
  return (names[0]?.closest("button") ?? names[0]?.closest(".sl-row")) as HTMLElement;
}

function tap(title: string) {
  fireEvent.click(row(title));
}

const logout = vi.fn();

function setup(initial?: DeviceCategory) {
  return render(
    <DeviceSettingsScreen deviceLabel="Test device" onLogout={logout} initialCategory={initial} />,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  logout.mockReset();
  localStorage.clear();
});

describe("DeviceSettingsScreen categories", () => {
  it("opens with every category closed, This phone under no heading of its own", () => {
    fakeBox();
    setup();
    // A "This phone" heading over the lone "This phone" category only said it twice.
    expect(screen.queryByRole("heading", { name: "This phone" })).toBeNull();
    expect(screen.getByRole("heading", { name: /^Your other devices/ })).toBeInTheDocument();
    for (const title of [
      "This phone",
      "Phones & watch",
      "Cameras",
      "Desk panels",
      "Radios",
      "GrowBots",
      "PCs",
      "Location trackers",
    ]) {
      expect(row(title)).toHaveAttribute("aria-expanded", "false");
    }
  });

  it("opens a category in place, and only one at a time", () => {
    fakeBox();
    setup();
    tap("This phone");
    expect(row("This phone")).toHaveAttribute("aria-expanded", "true");
    expect(row("Theme")).toBeInTheDocument();
    tap("Radios");
    expect(row("This phone")).toHaveAttribute("aria-expanded", "false");
    expect([...document.querySelectorAll(".sl-name")].some((n) => n.textContent === "Theme")).toBe(
      false,
    );
  });

  it("offers the phone keyboard only inside the app, and hands it to the app's screen", () => {
    fakeBox();
    setup();
    tap("This phone");
    expect(screen.queryByText("Phone keyboard")).toBeNull();
    cleanup();
    const open = vi.fn();
    window.__jbrainKeyboard = { open };
    try {
      fakeBox();
      setup();
      tap("This phone");
      tap("Phone keyboard");
      fireEvent.click(screen.getByRole("button", { name: "Set up the keyboard" }));
      expect(open).toHaveBeenCalledOnce();
    } finally {
      window.__jbrainKeyboard = undefined;
    }
  });

  it("opens on the category a link asked for", () => {
    fakeBox();
    setup("radio");
    expect(row("Radios")).toHaveAttribute("aria-expanded", "true");
    expect(row("Amateur callsign")).toBeInTheDocument();
  });

  it("counts phones on the closed row and warns there when one is waiting", async () => {
    fakeBox();
    const first = setup();
    await waitFor(() => expect(row("Phones & watch")).toHaveTextContent("1 phone"));
    expect(screen.queryByText(WAITING_WARNING)).toBeNull();
    first.unmount();
    fakeBox({ waiting: true });
    setup();
    expect(await screen.findByText(WAITING_WARNING)).toBeInTheDocument();
    // The warning is for the closed row; open, the banner itself says it.
    tap("Phones & watch");
    expect(screen.queryByText(WAITING_WARNING)).toBeNull();
    expect(await screen.findByRole("region", { name: "Pixel 9 Pro wants in" })).toBeInTheDocument();
  });

  it("reads the phones again when the category folds, so a phone let in clears the warning", async () => {
    // Read per request, so flipping it stands in for a Let in tap inside the category.
    const box = { waiting: true };
    fakeBox(box);
    setup();
    expect(await screen.findByText(WAITING_WARNING)).toBeInTheDocument();
    tap("Phones & watch");
    box.waiting = false;
    tap("Phones & watch");
    await waitFor(() => expect(screen.queryByText(WAITING_WARNING)).toBeNull());
    expect(row("Phones & watch")).toHaveTextContent("1 phone");
  });

  it("counts radios and PCs on their closed rows", async () => {
    fakeBox();
    setup();
    await waitFor(() => expect(row("Radios")).toHaveTextContent("0 radios"));
    await waitFor(() => expect(row("PCs")).toHaveTextContent("0 paired"));
  });

  it("says none on the closed rows of panels, robots and trackers", async () => {
    fakeBox();
    setup();
    await waitFor(() => expect(row("Desk panels")).toHaveTextContent("None"));
    await waitFor(() => expect(row("GrowBots")).toHaveTextContent("None"));
    await waitFor(() => expect(row("Location trackers")).toHaveTextContent("None"));
  });
});

describe("DeviceSettingsScreen this phone", () => {
  it("saves the theme and text size on this phone", () => {
    vi.stubGlobal("matchMedia", () => ({
      matches: true,
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    fakeBox();
    setup("phone");
    tap("Theme");
    expect(row("Theme")).toHaveTextContent("Follow phone");
    fireEvent.click(
      within(screen.getByRole("group", { name: "Theme mode" })).getByRole("button", {
        name: "One theme",
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Dark+" }));
    expect(getThemePref()).toBe("dark-bright");
    expect(row("Theme")).toHaveTextContent("Dark+");
    tap("Text size");
    fireEvent.click(
      within(screen.getByRole("group", { name: "Text size" })).getByRole("button", {
        name: "90%",
      }),
    );
    expect(getFontScale()).toBe(90);
    expect(row("Text size")).toHaveTextContent("90%");
  });

  it("sorts this phone into four groups, each heading over two or more lines", () => {
    fakeBox();
    setup("phone");
    const headings = [...document.querySelectorAll(".sl-nest > .sl-nsec")].map(
      (h) => h.textContent,
    );
    expect(headings).toEqual(["Look", "Launcher & map", "Notes & reading", "This device"]);
    for (const h of document.querySelectorAll(".sl-nest > .sl-nsec")) {
      let lines = 0;
      for (let n = h.nextElementSibling; n && !n.matches(".sl-nsec"); n = n.nextElementSibling)
        if (n.matches(".sl-line")) lines++;
      expect(lines).toBeGreaterThanOrEqual(2);
    }
  });

  it("tags notes with where you are by default, and remembers Off in one tap", () => {
    fakeBox();
    const first = setup("phone");
    const sw = screen.getByRole("switch", { name: "Tag notes with where you are" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    // A plain on/off flips on the row: it opens nothing.
    expect(sw).not.toHaveAttribute("aria-expanded");
    fireEvent.click(sw);
    expect(localStorage.getItem("jbrain.captureLocation")).toBe("off");
    expect(isLocationCaptureEnabled()).toBe(false);
    first.unmount();
    setup("phone");
    expect(screen.getByRole("switch", { name: "Tag notes with where you are" })).toHaveAttribute(
      "aria-checked",
      "false",
    );
  });

  it("brings a hidden launcher tile back, and starts the tile order over on a second tap", () => {
    fakeBox();
    localStorage.setItem("jb.launcher.hidden", JSON.stringify(["coder", "rpg"]));
    localStorage.setItem("jb.launcher.order", JSON.stringify(["ops", "search"]));
    setup("phone");
    expect(row("Hidden tiles")).toHaveTextContent("2 hidden");
    tap("Hidden tiles");
    fireEvent.click(screen.getByRole("button", { name: "Show Coder" }));
    expect(JSON.parse(localStorage.getItem("jb.launcher.hidden") ?? "[]")).toEqual(["rpg"]);
    expect(row("Hidden tiles")).toHaveTextContent("1 hidden");
    expect(row("Tile order")).toHaveTextContent("Your own");
    tap("Tile order");
    fireEvent.click(screen.getByRole("button", { name: "Back to the default order" }));
    expect(localStorage.getItem("jb.launcher.order")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to reset" }));
    expect(localStorage.getItem("jb.launcher.order")).toBeNull();
    expect(row("Tile order")).toHaveTextContent("Default");
    // Hidden stays hidden.
    expect(JSON.parse(localStorage.getItem("jb.launcher.hidden") ?? "[]")).toEqual(["rpg"]);
  });

  it("picks the map style on this phone, for the Location map", () => {
    fakeBox();
    setup("phone");
    expect(row("Map style")).toHaveTextContent("Dark");
    tap("Map style");
    fireEvent.click(
      within(screen.getByRole("group", { name: "Map style" })).getByRole("button", {
        name: "Light",
      }),
    );
    expect(readTileScheme()).toBe("light");
    expect(row("Map style")).toHaveTextContent("Light");
  });

  it("reads answers out loud on this phone, the chat's own auto-play switch", () => {
    fakeBox();
    const heard: boolean[] = [];
    const listen = (e: Event) => heard.push((e as CustomEvent<boolean>).detail);
    window.addEventListener("jb-readaloud-autoplay", listen);
    setup("phone");
    const sw = screen.getByRole("switch", { name: "Read answers out loud" });
    expect(sw).toHaveAttribute("aria-checked", "false");
    fireEvent.click(sw);
    expect(sw).toHaveAttribute("aria-checked", "true");
    expect(localStorage.getItem("readAloudAutoPlay")).toBe("1");
    // A chat already open follows it.
    expect(heard).toEqual([true]);
    window.removeEventListener("jb-readaloud-autoplay", listen);
  });

  it("shows the stored owner time zone", async () => {
    fakeBox({ timezone: "America/New_York" });
    setup("phone");
    await waitFor(() =>
      expect(screen.getByLabelText("Time zone")).toHaveTextContent("America/New_York"),
    );
  });

  it("logs out only on the second tap", () => {
    fakeBox();
    setup("phone");
    // Who is signed in only reads: no chevron, nothing to open. Log out sits last, on its own.
    expect(row("Signed in as")).toHaveTextContent("Test device");
    expect(row("Signed in as").tagName).not.toBe("BUTTON");
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(logout).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to log out" }));
    expect(logout).toHaveBeenCalledOnce();
  });

  it("disarms Log out when the owner taps away", () => {
    fakeBox();
    setup("phone");
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    fireEvent.pointerDown(document.body);
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(logout).not.toHaveBeenCalled();
  });
});

describe("DeviceSettingsScreen amateur callsign", () => {
  it("saves a callsign upper-cased", async () => {
    const { puts } = fakeBox();
    setup("radio");
    tap("Amateur callsign");
    const field = screen.getByLabelText("Callsign") as HTMLInputElement;
    await waitFor(() => expect(row("Amateur callsign")).toHaveTextContent("Not set"));
    fireEvent.change(field, { target: { value: "ke8xyz-9" } });
    // Upper-cased as it is typed: it is how a callsign travels on the air, and seeing it that
    // way is the confirmation the value is understood.
    expect(field.value).toBe("KE8XYZ-9");
    fireEvent.click(screen.getByRole("button", { name: "Save callsign" }));
    await waitFor(() => expect(puts).toContainEqual({ owner_callsign: "KE8XYZ-9" }));
    await waitFor(() => expect(row("Amateur callsign")).toHaveTextContent("KE8XYZ-9"));
  });

  it("cannot save until the value changes", async () => {
    fakeBox();
    setup("radio");
    tap("Amateur callsign");
    await waitFor(() => expect(row("Amateur callsign")).toHaveTextContent("Not set"));
    // Unset and untouched: Save is inert rather than writing an empty value over an empty one.
    expect(screen.getByRole("button", { name: "Save callsign" })).toBeDisabled();
  });
});

describe("DeviceSettingsScreen cameras", () => {
  it("counts the box's cameras on the closed row, from the list the category shows", async () => {
    fakeBox({ cameras: [CAMERA, { ...CAMERA, id: "c2", name: "Garage" }] });
    setup();
    await waitFor(() => expect(row("Cameras")).toHaveTextContent("2 set up"));
    tap("Cameras");
    expect(row("Porch")).toBeInTheDocument();
    expect(row("Garage")).toBeInTheDocument();
  });

  // A failed read used to land as an empty list, so a box with cameras read "None".
  it("says a failed read failed, never None, and reads again as the category folds", async () => {
    const { state } = fakeBox({ cameras: "fail" });
    setup();
    await waitFor(() => expect(row("Cameras")).toHaveTextContent("Couldn't read"));
    expect(row("Cameras")).not.toHaveTextContent("None");
    tap("Cameras");
    expect(await screen.findByText(/Couldn't read the cameras/)).toBeInTheDocument();
    state.cameras = [CAMERA];
    tap("Cameras");
    await waitFor(() => expect(row("Cameras")).toHaveTextContent("1 set up"));
  });
});

describe("DeviceSettingsScreen app build", () => {
  it("shows the build's stamp, never a bare unknown", () => {
    fakeBox();
    setup("phone");
    expect(row("App build")).toHaveTextContent(buildLabel(BUILD_SHA, BUILD_TIME));
    expect(row("App build")).not.toHaveTextContent(/unknown/i);
    expect(row("App build").querySelector(".sl-chev")).toBeNull();
  });
});
