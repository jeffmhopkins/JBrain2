import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type CastTv, type OwnerDevice, api } from "../api/client";
import { publicOrigin, setPublicOrigin } from "../publicOrigin";
import {
  DevicesSettings,
  GETTING_MS,
  POLL_MS,
  TestNotification,
  seenText,
} from "./DevicesSettings";

// What has to hold: a waiting phone is a banner whose two buttons confirm or revoke it, the
// add-a-phone card counts down and shows the box's 409, a phone renames and revokes in two
// taps, the two home-network saves say where to go on a 403, and the list is polled only
// while something is about to change.

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function phone(over: Partial<OwnerDevice>): OwnerDevice {
  return {
    id: "p1",
    label: "Pixel 9",
    enrolled_at: "2026-10-01T00:00:00Z",
    last_seen_at: null,
    last_ingress: null,
    revoked: false,
    confirmed: true,
    lapsed: false,
    words: ["amber", "harbor", "willow"],
    ...over,
  };
}

const PENDING = phone({
  id: "p2",
  label: "Pixel 9 Pro",
  confirmed: false,
  words: ["ember", "falcon", "river", "lantern", "quartz"],
});

function tv(id: string, name: string, castable = true): CastTv {
  return {
    id,
    name,
    model: null,
    state: castable ? "idle" : "busy",
    why: castable ? "" : "Netflix · playing",
    castable,
    reading: { app_id: null, display_name: null, connected: true },
  };
}

const SHOW = "Show the code for 5 minutes";

interface Opts {
  app?: { version: number; size: number; held?: boolean };
  devices?: OwnerDevice[];
  armStatus?: number;
  stopStatus?: number;
  /** The TV a code is already up on when the page opens. */
  upOn?: string | undefined;
  tvs?: CastTv[];
  urlStatus?: number;
  subnetStatus?: number;
  confirmStatus?: number;
  publicUrl?: { url: string; env_url: string };
}

function fakeBox(opts: Opts = {}) {
  const state = { devices: opts.devices ?? [phone({})], lists: 0 };
  const calls: { method: string; path: string; body?: unknown }[] = [];
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path, body });
    if (path === "/api/owner-devices") {
      state.lists += 1;
      return json(state.devices);
    }
    if (path === "/api/owner-devices/app") return json(opts.app ?? null);
    if (path === "/api/owner-devices/app/held") return json({ held: body.held });
    if (path === "/api/cast/tvs") return json({ tvs: opts.tvs ?? [] });
    if (path === "/api/owner-devices/enroll/show" && method === "GET") {
      const up = opts.upOn !== undefined;
      return json({
        expires_at: up ? new Date(Date.now() + 200_000).toISOString() : null,
        tv_id: opts.upOn ?? null,
      });
    }
    if (path === "/api/owner-devices/enroll/show") {
      if (opts.armStatus === 409) return json({ detail: "That TV is in use: Netflix." }, 409);
      return json({
        expires_at: new Date(Date.now() + 300_000).toISOString(),
        qr_svg: body.tv_id ? null : "<svg/>",
      });
    }
    if (path === "/api/owner-devices/enroll/stop") {
      return new Response(null, { status: opts.stopStatus ?? 204 });
    }
    if (path === "/api/owner-devices/enroll/subnet") {
      if (method === "PUT") {
        if (opts.subnetStatus === 403) return json({ detail: "The box saw 172.18.0.1." }, 403);
        if (opts.subnetStatus === 422) return json({ detail: "not a subnet" }, 422);
        return json({ subnet: body.subnet });
      }
      return json({ subnet: "192.168.1.0/24" });
    }
    if (path === "/api/owner-devices/public-url") {
      if (method === "PUT") {
        if (opts.urlStatus === 403) return json({ detail: "The box saw 172.18.0.1." }, 403);
        return json({ url: body.url, env_url: "" });
      }
      return json(opts.publicUrl ?? { url: "", env_url: "https://env.example.net" });
    }
    const m = path.match(/^\/api\/owner-devices\/([^/]+)(\/confirm|\/revoke)?$/);
    if (m) {
      if (m[2] === "/confirm" && opts.confirmStatus) {
        return json({ detail: "the box said no" }, opts.confirmStatus);
      }
      const target = state.devices.find((d) => d.id === m[1]);
      if (target && m[2] === "/confirm") target.confirmed = true;
      if (target && m[2] === "/revoke") target.revoked = true;
      if (target && !m[2]) target.label = body.label;
      return new Response(null, { status: 204 });
    }
    return json({ detail: "unexpected" }, 500);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { state, calls };
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  setPublicOrigin(null);
});

describe("DevicesSettings", () => {
  it("offers the box's certificate as a same-origin download", async () => {
    fakeBox({ devices: [phone({})] });
    render(<DevicesSettings />);
    const link = await screen.findByRole("link", { name: "Download the box's certificate" });
    expect(link).toHaveAttribute("href", "/api/lan/root.crt");
    expect(link).toHaveAttribute("download", "jbrain-box-root.crt");
  });

  it("shows a waiting phone as a banner with its words, and Confirm confirms it", async () => {
    const { calls } = fakeBox({ devices: [phone({}), { ...PENDING }] });
    render(<DevicesSettings />);
    const banner = await screen.findByRole("region", { name: "Pixel 9 Pro wants in" });
    expect(within(banner).getByText("quartz")).toBeInTheDocument();
    expect(within(banner).getByText(/can't reach your box until you confirm/)).toBeInTheDocument();
    // The box's owner key is shown once and not kept, so nothing here may ask for it.
    expect(within(banner).queryByRole("textbox")).toBeNull();
    expect(within(banner).queryByLabelText(/owner key/i)).toBeNull();
    fireEvent.click(within(banner).getByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: "POST",
        path: "/api/owner-devices/p2/confirm",
      }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("region", { name: "Pixel 9 Pro wants in" })).toBeNull(),
    );
    expect(screen.getByText("Your phones · 2")).toBeInTheDocument();
  });

  it("keeps one waiting phone's error out of the other's banner", async () => {
    const stranger = { ...PENDING, id: "p3", label: "Stranger" };
    fakeBox({ devices: [{ ...PENDING }, stranger], confirmStatus: 403 });
    render(<DevicesSettings />);
    const mine = await screen.findByRole("region", { name: "Pixel 9 Pro wants in" });
    const other = screen.getByRole("region", { name: "Stranger wants in" });
    fireEvent.click(within(mine).getByRole("button", { name: "Confirm" }));
    // Held while it is on its way, so a double tap can't send it twice.
    expect(within(mine).getByRole("button", { name: "Confirm" })).toBeDisabled();
    expect(await within(mine).findByText("the box said no")).toBeInTheDocument();
    expect(within(other).queryByText("the box said no")).toBeNull();
  });

  it("revokes a waiting phone on Not mine", async () => {
    const { calls } = fakeBox({ devices: [{ ...PENDING }] });
    render(<DevicesSettings />);
    const banner = await screen.findByRole("region", { name: "Pixel 9 Pro wants in" });
    fireEvent.click(within(banner).getByRole("button", { name: "Not mine" }));
    await waitFor(() =>
      expect(calls).toContainEqual(
        expect.objectContaining({ method: "POST", path: "/api/owner-devices/p2/revoke" }),
      ),
    );
    expect(await screen.findByText("Revoked: Pixel 9 Pro")).toBeInTheDocument();
  });

  it("shows the code here when there is no TV, and Stop takes it down", async () => {
    const { calls } = fakeBox();
    render(<DevicesSettings />);
    fireEvent.click(await screen.findByRole("button", { name: SHOW }));
    expect(await screen.findByRole("img", { name: "Pairing code" })).toHaveAttribute(
      "src",
      expect.stringContaining("data:image/svg+xml"),
    );
    expect(screen.getByLabelText(/^(299|300) seconds left$/)).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: "POST",
      path: "/api/owner-devices/enroll/show",
      body: { tv_id: null },
    });
    fireEvent.click(screen.getByRole("button", { name: "Stop showing it" }));
    expect(await screen.findByRole("button", { name: SHOW })).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/api/owner-devices/enroll/stop")).toBe(true);
  });

  it("keeps Stop within reach when the box didn't hear it", async () => {
    fakeBox({ stopStatus: 502 });
    render(<DevicesSettings />);
    fireEvent.click(await screen.findByRole("button", { name: SHOW }));
    fireEvent.click(await screen.findByRole("button", { name: "Stop showing it" }));
    expect(await screen.findByText("Could not reach the box to take it down.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Stop showing it" })).toBeInTheDocument();
  });

  it("offers the TVs, skips one in use, and names the one showing the code", async () => {
    const { calls } = fakeBox({ tvs: [tv("t1", "Office TV", false), tv("t2", "Living Room TV")] });
    render(<DevicesSettings />);
    // The first TV that would take it is picked, not the first in the list.
    const living = await screen.findByRole("button", { name: "Living Room TV" });
    expect(living).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /Office TV · Netflix/ })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "This screen" }));
    expect(living).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(living);
    fireEvent.click(screen.getByRole("button", { name: SHOW }));
    // The place can't change under a cast on its way.
    expect(living).toBeDisabled();
    expect(await screen.findByText("The code is on Living Room TV")).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "Pairing code" })).toBeNull();
    expect(calls).toContainEqual(expect.objectContaining({ body: { tv_id: "t2" } }));
  });

  it("still offers Stop for a code left up, even with an earlier phone waiting", async () => {
    const { calls } = fakeBox({
      upOn: "t2",
      tvs: [tv("t2", "Living Room TV", false)],
      devices: [PENDING],
    });
    render(<DevicesSettings />);
    expect(await screen.findByText("The code is on Living Room TV")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Stop showing it" }));
    expect(await screen.findByRole("button", { name: SHOW })).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/api/owner-devices/enroll/stop")).toBe(true);
  });

  it("drops a code it found up once the box says it has ended", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const opts: Opts = { upOn: "t2", tvs: [tv("t2", "Living Room TV", false)] };
    const { state } = fakeBox(opts);
    render(<DevicesSettings />);
    expect(await screen.findByText("The code is on Living Room TV")).toBeInTheDocument();
    const lists = state.lists;
    opts.upOn = undefined;
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
    expect(screen.getByRole("button", { name: SHOW })).toBeInTheDocument();
    // Its poll, then once more now the code has ended: a phone that scanned it is there.
    expect(state.lists).toBe(lists + 2);
  });

  it("says why when the box won't show the code", async () => {
    fakeBox({ armStatus: 409 });
    render(<DevicesSettings />);
    fireEvent.click(await screen.findByRole("button", { name: SHOW }));
    expect(await screen.findByText("That TV is in use: Netflix.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: SHOW })).toBeEnabled();
  });

  it("drops a phone nobody confirmed in time from the banners, and can remove it", async () => {
    const { calls } = fakeBox({ devices: [{ ...PENDING, lapsed: true }] });
    render(<DevicesSettings />);
    const lapsed = await screen.findByRole("list", { name: "Not confirmed in time" });
    expect(screen.queryByRole("region", { name: "Pixel 9 Pro wants in" })).toBeNull();
    fireEvent.click(within(lapsed).getByRole("button", { name: "Remove" }));
    expect(await screen.findByText("Revoked: Pixel 9 Pro")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Not confirmed in time" })).toBeNull();
    expect(calls.some((c) => c.path === "/api/owner-devices/p2/revoke")).toBe(true);
  });

  it("lists confirmed phones with last-seen, and says None yet when there are none", async () => {
    fakeBox({
      devices: [
        phone({ last_seen_at: new Date(Date.now() - 120_000).toISOString(), last_ingress: "lan" }),
        phone({ id: "old", label: "Old Pixel 6", revoked: true }),
      ],
    });
    const { unmount } = render(<DevicesSettings />);
    expect(await screen.findByText("last seen 2 min ago · via lan")).toBeInTheDocument();
    expect(screen.getByText("connected")).toBeInTheDocument();
    expect(screen.getByText("Revoked: Old Pixel 6")).toBeInTheDocument();
    unmount();
    fakeBox({ devices: [] });
    render(<DevicesSettings />);
    expect(await screen.findByText("None yet.")).toBeInTheDocument();
  });

  it("renames a phone inline, refusing a blank name", async () => {
    const { calls } = fakeBox();
    render(<DevicesSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Rename" }));
    const input = screen.getByLabelText("Phone name");
    fireEvent.change(input, { target: { value: "  " } });
    const row = input.closest("li") as HTMLElement;
    expect(within(row).getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.change(input, { target: { value: "Quorra's Pixel" } });
    fireEvent.click(within(row).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: "PATCH",
        path: "/api/owner-devices/p1",
        body: { label: "Quorra's Pixel" },
      }),
    );
    expect(await screen.findByText("Quorra's Pixel")).toBeInTheDocument();
  });

  it("revokes a phone only on the second tap", async () => {
    const { calls } = fakeBox();
    render(<DevicesSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Revoke" }));
    expect(calls.some((c) => c.path.endsWith("/revoke"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Tap to confirm" }));
    await waitFor(() =>
      expect(calls).toContainEqual(
        expect.objectContaining({ method: "POST", path: "/api/owner-devices/p1/revoke" }),
      ),
    );
    expect(await screen.findByText("None yet.")).toBeInTheDocument();
  });

  it("names the setup address when no public address is set", async () => {
    fakeBox();
    render(<DevicesSettings />);
    expect(
      await screen.findByText("Using https://env.example.net from the box's setup."),
    ).toBeInTheDocument();
  });

  it("saves the public address and updates the link origin", async () => {
    const { calls } = fakeBox();
    render(<DevicesSettings />);
    const input = await screen.findByLabelText("Public address");
    fireEvent.change(input, { target: { value: "https://brain.example.com" } });
    const card = input.closest("section") as HTMLElement;
    fireEvent.click(within(card).getByRole("button", { name: "Save" }));
    expect(await within(card).findByText("Saved.")).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: "PUT",
      path: "/api/owner-devices/public-url",
      body: { url: "https://brain.example.com" },
    });
    expect(publicOrigin()).toBe("https://brain.example.com");
  });

  it("shows the box's reason when the public address is changed from elsewhere", async () => {
    fakeBox({ urlStatus: 403 });
    render(<DevicesSettings />);
    const input = await screen.findByLabelText("Public address");
    const card = input.closest("section") as HTMLElement;
    fireEvent.click(within(card).getByRole("button", { name: "Save" }));
    expect(await within(card).findByText("The box saw 172.18.0.1.")).toBeInTheDocument();
    expect(publicOrigin()).toBe(window.location.origin);
  });

  it("saves the home subnet, and shows a 403 and a 422 in its words", async () => {
    const ok = fakeBox();
    const { unmount } = render(<DevicesSettings />);
    let input = await screen.findByLabelText("Home subnet");
    await waitFor(() => expect(input).toHaveValue("192.168.1.0/24"));
    fireEvent.change(input, { target: { value: "10.0.0.0/8" } });
    let card = input.closest("section") as HTMLElement;
    fireEvent.click(within(card).getByRole("button", { name: "Save" }));
    expect(await within(card).findByText("Saved.")).toBeInTheDocument();
    expect(ok.calls).toContainEqual({
      method: "PUT",
      path: "/api/owner-devices/enroll/subnet",
      body: { subnet: "10.0.0.0/8" },
    });
    unmount();

    fakeBox({ subnetStatus: 403 });
    const second = render(<DevicesSettings />);
    input = await screen.findByLabelText("Home subnet");
    card = input.closest("section") as HTMLElement;
    fireEvent.click(within(card).getByRole("button", { name: "Save" }));
    expect(await within(card).findByText("The box saw 172.18.0.1.")).toBeInTheDocument();
    second.unmount();

    fakeBox({ subnetStatus: 422 });
    render(<DevicesSettings />);
    input = await screen.findByLabelText("Home subnet");
    card = input.closest("section") as HTMLElement;
    fireEvent.click(within(card).getByRole("button", { name: "Save" }));
    expect(await within(card).findByText("not a subnet")).toBeInTheDocument();
  });

  it("polls the list while a phone waits, stops once it is confirmed, and cleans up", async () => {
    vi.useFakeTimers();
    const { state } = fakeBox({ devices: [{ ...PENDING }] });
    const flush = () => act(async () => vi.advanceTimersByTimeAsync(0));
    const { unmount } = render(<DevicesSettings />);
    await flush();
    expect(state.lists).toBe(1);
    await act(async () => vi.advanceTimersByTimeAsync(POLL_MS));
    expect(state.lists).toBe(2);

    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await flush();
    const settled = state.lists;
    await act(async () => vi.advanceTimersByTimeAsync(POLL_MS * 3));
    expect(state.lists).toBe(settled);

    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("polls while armed and ends the countdown when a phone scans", async () => {
    vi.useFakeTimers();
    const { state } = fakeBox({ devices: [] });
    const flush = () => act(async () => vi.advanceTimersByTimeAsync(0));
    render(<DevicesSettings />);
    await flush();
    expect(state.lists).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: SHOW }));
    await flush();
    expect(screen.getByText("Scan it with the new app")).toBeInTheDocument();
    state.devices = [{ ...PENDING }];
    await act(async () => vi.advanceTimersByTimeAsync(POLL_MS));
    expect(state.lists).toBe(2);
    expect(screen.getByRole("region", { name: "Pixel 9 Pro wants in" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: SHOW })).toBeInTheDocument();
  });

  it("does not poll when nothing is waiting", async () => {
    vi.useFakeTimers();
    const { state } = fakeBox();
    render(<DevicesSettings />);
    await act(async () => vi.advanceTimersByTimeAsync(POLL_MS * 3));
    expect(state.lists).toBe(1);
  });
});

describe("seenText", () => {
  const now = Date.parse("2026-10-19T12:00:00Z");
  it("reads recent times relatively and older ones as a date", () => {
    expect(seenText("2026-10-19T11:59:30Z", now)).toBe("just now");
    expect(seenText("2026-10-19T11:56:00Z", now)).toBe("4 min ago");
    expect(seenText("2026-10-19T09:00:00Z", now)).toBe("3 h ago");
    expect(seenText("2026-10-10T09:00:00Z", now)).toBe(
      new Date("2026-10-10T09:00:00Z").toLocaleString(),
    );
  });
});

describe("the Android app", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  const inApp = (version: number) =>
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue(`Chrome/155 JBrainOwner/${version}`);

  it("is offered in a browser, with its size", async () => {
    fakeBox({ app: { version: 7, size: 14_998_264 } });
    render(<DevicesSettings />);
    const link = await screen.findByRole("link", { name: "Get the Android app" });
    expect(link).toHaveAttribute("href", "/api/owner-devices/app/jbrain.apk");
    expect(link.parentElement).toHaveTextContent("Version 7 · 15 MB");
    // Above the code: the app has to be there before it can scan.
    const show = screen.getByRole("button", { name: "Show the code for 5 minutes" });
    expect(link.compareDocumentPosition(show)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("holds the apps' own updates, and lets them go again", async () => {
    const { calls } = fakeBox({ app: { version: 7, size: 1, held: false } });
    render(<DevicesSettings />);
    const on = await screen.findByRole("switch", { name: "Apps update by themselves" });
    expect(on).toHaveAttribute("aria-checked", "true");
    fireEvent.click(on);
    await waitFor(() => expect(on).toHaveAttribute("aria-checked", "false"));
    fireEvent.click(on);
    await waitFor(() => expect(on).toHaveAttribute("aria-checked", "true"));
    const held = calls.filter((c) => c.path === "/api/owner-devices/app/held");
    expect(held.map((c) => [c.method, c.body])).toEqual([
      ["PUT", { held: true }],
      ["PUT", { held: false }],
    ]);
  });

  it("offers itself an update only when the box has a newer one", async () => {
    inApp(6);
    fakeBox({ app: { version: 7, size: 1 } });
    const { unmount } = render(<DevicesSettings />);
    expect(await screen.findByRole("link", { name: "Update this app" })).toBeInTheDocument();
    unmount();
    inApp(7);
    render(<DevicesSettings />);
    expect(await screen.findByText("Up to date · version 7")).toBeInTheDocument();
  });

  it("says at once that an update is coming, and fetches it only once", async () => {
    inApp(6);
    fakeBox({ app: { version: 7, size: 30_000_000 } });
    render(<DevicesSettings />);
    const link = await screen.findByRole("link", { name: "Update this app" });
    // Whether the page let each tap's download go; jsdom itself can't follow it.
    const went: boolean[] = [];
    const seen = (e: Event) => {
      went.push(!e.defaultPrevented);
      e.preventDefault();
    };
    document.addEventListener("click", seen);
    try {
      fireEvent.click(link);
      expect(link).toHaveTextContent("Downloading…");
      expect(link.parentElement).toHaveTextContent("the installer opens when it's done");
      fireEvent.click(link);
      expect(went).toEqual([true, false]);
      expect(link).toHaveAccessibleName("Downloading the update");
    } finally {
      document.removeEventListener("click", seen);
    }
  });

  it("offers the update again a while after a tap, which may have failed", async () => {
    inApp(6);
    fakeBox({ app: { version: 7, size: 30_000_000 } });
    render(<DevicesSettings />);
    const link = await screen.findByRole("link", { name: "Update this app" });
    vi.useFakeTimers();
    const seen = (e: Event) => e.preventDefault();
    document.addEventListener("click", seen);
    try {
      fireEvent.click(link);
      expect(link).toHaveTextContent("Downloading…");
      act(() => {
        vi.advanceTimersByTime(GETTING_MS);
      });
      expect(link).toHaveTextContent("Update");
      expect(link).toHaveAccessibleName("Update this app");
    } finally {
      document.removeEventListener("click", seen);
      vi.useRealTimers();
    }
  });

  it("opens Add a watch from inside the app only", async () => {
    fakeBox({ app: { version: 7, size: 1 } });
    const { unmount } = render(<DevicesSettings />);
    await screen.findByRole("link", { name: "Get the Android app" });
    expect(screen.queryByRole("button", { name: "Add a watch" })).not.toBeInTheDocument();
    expect(screen.queryByText("Pixel Watch")).not.toBeInTheDocument();
    unmount();
    const open = vi.fn();
    window.__jbrainAddWatch = open;
    try {
      inApp(7);
      render(<DevicesSettings />);
      await screen.findByText("Up to date · version 7");
      expect(
        screen.queryByRole("button", { name: "Already added? Update the watch" }),
      ).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Add a watch" }));
      expect(open).toHaveBeenCalledOnce();
    } finally {
      window.__jbrainAddWatch = undefined;
    }
  });

  it("opens Update the watch, the watch's own words, where the app offers it", async () => {
    const open = vi.fn();
    const update = vi.fn();
    window.__jbrainAddWatch = open;
    window.__jbrainUpdateWatch = update;
    try {
      fakeBox({ app: { version: 7, size: 1 } });
      inApp(7);
      render(<DevicesSettings />);
      await screen.findByRole("button", { name: "Add a watch" });
      fireEvent.click(screen.getByRole("button", { name: "Already added? Update the watch" }));
      expect(update).toHaveBeenCalledOnce();
      expect(open).not.toHaveBeenCalled();
    } finally {
      window.__jbrainAddWatch = undefined;
      window.__jbrainUpdateWatch = undefined;
    }
  });

  it("opens an older app's watch test under the new name", async () => {
    const open = vi.fn();
    window.__jbrainWatchTest = open;
    try {
      fakeBox({ app: { version: 7, size: 1 } });
      inApp(7);
      render(<DevicesSettings />);
      fireEvent.click(await screen.findByRole("button", { name: "Add a watch" }));
      expect(open).toHaveBeenCalledOnce();
    } finally {
      window.__jbrainWatchTest = undefined;
    }
  });

  it("keeps its place while the box is asked, and when it doesn't answer", async () => {
    fakeBox();
    vi.spyOn(api, "ownerApp").mockRejectedValue(new Error("offline"));
    render(<DevicesSettings />);
    expect(screen.getByText("Checking…")).toBeInTheDocument();
    expect(await screen.findByText(/The box didn't say/)).toBeInTheDocument();
  });

  it("says how to get one when the box has none", async () => {
    fakeBox();
    render(<DevicesSettings />);
    expect(await screen.findByText(/The box has none yet/)).toBeInTheDocument();
  });
});

describe("the test notification", () => {
  afterEach(() => vi.restoreAllMocks());

  it("turns the answer notifications off and on", async () => {
    vi.spyOn(api, "notificationSettings").mockResolvedValue({ replies: true });
    const set = vi
      .spyOn(api, "setNotificationSettings")
      .mockImplementation(async (b) => ({ replies: b.replies }));
    render(<TestNotification />);
    const sw = screen.getByRole("switch", { name: "Notify when jerv answers" });
    await waitFor(() => expect(sw).toHaveAttribute("aria-checked", "true"));
    fireEvent.click(sw);
    await waitFor(() => expect(sw).toHaveAttribute("aria-checked", "false"));
    expect(set).toHaveBeenCalledWith({ replies: false });
  });

  it("says whether a phone was listening for it", async () => {
    vi.spyOn(api, "notificationSettings").mockResolvedValue({ replies: true });
    const send = vi
      .spyOn(api, "sendTestNotification")
      .mockResolvedValueOnce({ channel: "replies", listening: 1 })
      .mockResolvedValueOnce({ channel: "replies", listening: 0 })
      .mockRejectedValueOnce(new Error("down"));
    render(<TestNotification />);
    const button = screen.getByRole("button", { name: "Send a test notification" });
    fireEvent.click(button);
    expect(await screen.findByText(/so it should pop up now/)).toBeInTheDocument();
    fireEvent.click(button);
    expect(await screen.findByText(/No phone is listening right now/)).toBeInTheDocument();
    fireEvent.click(button);
    expect(await screen.findByText("Couldn't send one.")).toBeInTheDocument();
    expect(send).toHaveBeenCalledTimes(3);
  });
});
