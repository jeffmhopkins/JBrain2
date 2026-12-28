import {
  act,
  createEvent,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type ListOut, type PlanOut, api } from "../../api/client";
import type { ViewPayload } from "../types";
import { resetEditViewMode } from "./editViewMode";
import { resetLiveLists } from "./liveList";
import { STEP_VIEWS, ToolView, isKnownView, usePlanState } from "./registry";

// Leaflet needs a real layout engine; mock the hurricane_card map glue so the Track
// tab's React behavior (mounting, the legend, the NHC link) is what's under test, and
// the spy lets us assert the real lat/lon geometry handed to Leaflet — never rendered
// tiles (mirrors locationViews.test.tsx / screens/LocationScreen.test.tsx).
const { huMapSpy } = vi.hoisted(() => ({ huMapSpy: vi.fn() }));
vi.mock("./hurricaneMap", () => ({
  renderHurricaneMap: (...args: unknown[]) => {
    huMapSpy(...args);
    return { invalidate: vi.fn(), destroy: vi.fn() };
  },
}));

function payload(over: Partial<ViewPayload>): ViewPayload {
  return { view: "", surface: "inline", data: {}, refs: [], ...over };
}

function listOut(over: Partial<ListOut> = {}): ListOut {
  return { id: "L1", title: "Groceries", domain: "general", archived: false, items: [], ...over };
}

function planOut(over: Partial<PlanOut> = {}): PlanOut {
  return {
    plan_id: "p1",
    session_id: "s1",
    body: "",
    status: "in_work",
    updated_at: "2026-08-06T00:00:00Z",
    results: [],
    continuation_due_at: null,
    awaiting_owner: false,
    continuations_used: 0,
    max_continuations: 20,
    ...over,
  };
}

const PLAN_BODY = [
  "# Buying guide — budget keyboards",
  "",
  "- [ ] Search for current budget keyboards",
  "- [ ] Compare switches and build",
].join("\n");

// Keep the shared live-list store (and api spies) from leaking across cases.
afterEach(() => {
  resetLiveLists();
  resetEditViewMode();
  huMapSpy.mockClear();
  vi.restoreAllMocks();
});

describe("ToolView registry", () => {
  it("renders nothing for an unknown component name (the invariant)", () => {
    const { container } = render(<ToolView payload={payload({ view: "evil_widget" })} />);
    expect(container.firstChild).toBeNull();
    expect(isKnownView("evil_widget")).toBe(false);
  });

  it("minecraft_map is registered, and a payload it can't trust renders no map", () => {
    expect(isKnownView("minecraft_map")).toBe(true);
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const { container, getByText } = render(
      <ToolView
        payload={payload({
          view: "minecraft_map",
          data: { slot: "javascript:alert(1)", url: "https://evil.example/tile.png" },
        })}
      />,
    );
    expect(getByText("This map can't be shown.")).toBeInTheDocument();
    expect(container.querySelector("canvas, img, a, iframe")).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("renders a stat_block from data-only slots", () => {
    const { getByText } = render(
      <ToolView
        payload={payload({
          view: "stat_block",
          data: { label: "LDL", value: "118", unit: "mg/dL", tone: "warn" },
        })}
      />,
    );
    expect(getByText("LDL")).toBeInTheDocument();
    expect(getByText("118")).toBeInTheDocument();
    expect(getByText("mg/dL")).toBeInTheDocument();
  });

  it("renders a data_table with header and rows", () => {
    const { getByText } = render(
      <ToolView
        payload={payload({
          view: "data_table",
          data: { columns: ["date", "value"], rows: [["2026-01-01", "5.4"]] },
        })}
      />,
    );
    expect(getByText("date")).toBeInTheDocument();
    expect(getByText("2026-01-01")).toBeInTheDocument();
    expect(getByText("5.4")).toBeInTheDocument();
  });

  it("renders citation chips from refs, pointer-not-copy", () => {
    const { getByText } = render(
      <ToolView
        payload={payload({
          view: "citation_card",
          data: { title: "Sources" },
          refs: [
            { kind: "note", note_id: "n1", label: "lab note" },
            { kind: "entity", entity_id: "e1", label: "Dr. Lin", domain: "health" },
          ],
        })}
      />,
    );
    expect(getByText("Sources")).toBeInTheDocument();
    expect(getByText("lab note")).toBeInTheDocument();
    expect(getByText("Dr. Lin")).toBeInTheDocument();
  });

  function listCard(items: { id: string; body: string; checked: boolean }[]) {
    return payload({
      view: "list_card",
      data: { list_id: "L1", title: "Groceries", items },
    });
  }

  it("renders a list_card checklist with checked state", () => {
    vi.spyOn(api, "getList").mockRejectedValue(new Error("offline")); // keep the snapshot
    const { getByText } = render(
      <ToolView
        payload={listCard([
          { id: "a", body: "eggs", checked: false },
          { id: "b", body: "milk", checked: true },
        ])}
      />,
    );
    expect(getByText("Groceries")).toBeInTheDocument();
    expect(getByText("eggs")).toBeInTheDocument();
    // The checked item carries the checked row class (theme draws the tick).
    expect(getByText("milk").closest(".tv-list-row")).toHaveClass("checked");
  });

  it("tapping a list_card checkbox toggles the item via the API", async () => {
    vi.spyOn(api, "getList").mockRejectedValue(new Error("offline"));
    const setChecked = vi.spyOn(api, "setListItemChecked").mockResolvedValue();
    const { getByLabelText, getByText } = render(
      <ToolView payload={listCard([{ id: "a", body: "eggs", checked: false }])} />,
    );
    fireEvent.click(getByLabelText("Check eggs"));
    // Optimistic: the row flips immediately, and the write is sent.
    expect(getByText("eggs").closest(".tv-list-row")).toHaveClass("checked");
    await waitFor(() => expect(setChecked).toHaveBeenCalledWith("a", true));
    expect(getByLabelText("Uncheck eggs")).toBeInTheDocument();
  });

  it("reverts a list_card toggle when the write fails", async () => {
    vi.spyOn(api, "getList").mockRejectedValue(new Error("offline"));
    vi.spyOn(api, "setListItemChecked").mockRejectedValue(new Error("boom"));
    const { getByLabelText, getByText } = render(
      <ToolView payload={listCard([{ id: "a", body: "eggs", checked: false }])} />,
    );
    fireEvent.click(getByLabelText("Check eggs"));
    // It flips optimistically, then snaps back once the write rejects.
    await waitFor(() =>
      expect(getByText("eggs").closest(".tv-list-row")).not.toHaveClass("checked"),
    );
  });

  it("replaces the snapshot with live list state", async () => {
    // The card's payload says milk is open, but the live list has it checked.
    vi.spyOn(api, "getList").mockResolvedValue(
      listOut({ items: [{ id: "b", body: "milk", checked: true }] }),
    );
    const { getByText } = render(
      <ToolView payload={listCard([{ id: "b", body: "milk", checked: false }])} />,
    );
    await waitFor(() => expect(getByText("milk").closest(".tv-list-row")).toHaveClass("checked"));
  });

  it("keeps two cards of the same list in sync on a toggle", async () => {
    vi.spyOn(api, "getList").mockRejectedValue(new Error("offline"));
    vi.spyOn(api, "setListItemChecked").mockResolvedValue();
    const card = listCard([{ id: "a", body: "eggs", checked: false }]);
    // Two cards of list L1 in the same transcript.
    const { container } = render(
      <>
        <ToolView payload={card} />
        <ToolView payload={card} />
      </>,
    );
    const rows = () => [...container.querySelectorAll(".tv-list-row")];
    expect(rows()).toHaveLength(2);
    // Toggle the first card; the second must follow (shared live store).
    fireEvent.click(rows()[0]?.querySelector("button") as HTMLElement);
    await waitFor(() => expect(rows().every((r) => r.classList.contains("checked"))).toBe(true));
  });

  it("renders an appointment_card with status flag, location, repeat, attendees", () => {
    const { getByText } = render(
      <ToolView
        payload={payload({
          view: "appointment_card",
          data: {
            id: "A1",
            title: "Dentist",
            start: "2026-06-15T14:00:00+00:00",
            status: "tentative",
            location: "123 Main St",
            recurring: true,
            attendees: ["Dr. Nguyen"],
          },
        })}
      />,
    );
    expect(getByText("Dentist")).toBeInTheDocument();
    expect(getByText("123 Main St")).toBeInTheDocument();
    expect(getByText("repeats")).toBeInTheDocument();
    expect(getByText("with Dr. Nguyen")).toBeInTheDocument();
    // Status is a flag enum the theme colors, never a model-authored color.
    expect(getByText("tentative")).toHaveClass("flag-tentative");
  });

  it("renders a generate generated_image with the by-id src and sizing", () => {
    const { container } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "img_7fa1",
            kind: "generate",
            prompt: "A watercolor lighthouse at dusk",
            width: 768,
            height: 1024,
            model: "qwen-image",
          },
        })}
      />,
    );
    const img = container.querySelector("img") as HTMLImageElement;
    // Data-only: the component BUILDS the src from image_id (no model URL). The card shows
    // the box's small version; the full render loads only in the full-screen viewer.
    expect(img.getAttribute("src")).toBe("/api/images/generated/img_7fa1/small/1280");
    expect(img).toHaveAttribute("alt", "A watercolor lighthouse at dusk");
    // Sized from width/height to avoid layout shift.
    expect(img).toHaveAttribute("width", "768");
    expect(img).toHaveAttribute("height", "1024");
    const frame = container.querySelector(".tv-genimg-frame") as HTMLElement;
    expect(frame.style.aspectRatio).toBe("768 / 1024");
    // A generate has no before/after compare.
    expect(container.querySelector(".tv-genimg-cmp")).toBeNull();
    fireEvent.click(frame);
    const full = [...document.querySelectorAll("img")].map((i) => i.getAttribute("src"));
    expect(full).toContain("/api/images/generated/img_7fa1");
  });

  it("renders a video_analysis card, building the chat-attachment src by id", () => {
    const { container } = render(
      <ToolView
        payload={payload({
          view: "video_analysis",
          data: {
            attachment_id: "att_123",
            source: "chat",
            media: "video",
            filename: "meeting.mp4",
            summary: "A short standup.",
            duration_ms: 8000,
            frames: [{ t_ms: 0, caption: "A title card.", thumb_id: "sha-deadbeef" }],
            transcript: {
              text: "Hello team",
              words: [{ text: "Hello", start_ms: 0, end_ms: 500, confidence: 0.95 }],
            },
          },
        })}
      />,
    );
    const video = container.querySelector("video") as HTMLVideoElement;
    // Data-only: the component BUILDS the src from attachment_id + source (no URL).
    expect(video.getAttribute("src")).toBe("/api/chat-attachments/att_123");
    // …and each frame's thumbnail src from its blob id under the attachment.
    const thumb = container.querySelector<HTMLImageElement>(".tv-vid-frame-img");
    expect(thumb?.getAttribute("src")).toBe("/api/chat-attachments/att_123/thumb/sha-deadbeef");
    expect(container.querySelector(".tv-vid")).not.toBeNull();
    expect(screen.getByText("meeting.mp4")).toBeInTheDocument();
    expect(screen.getByText("A short standup.")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Transcript" })).toBeInTheDocument();
  });

  it("renders a video_analysis card for a stream source with no <video> or thumbs", () => {
    // analyze_stream emits source:"stream" and no attachment_id — the card must not
    // fabricate a broken <video> src or thumbnail fetch; it shows summary + captions.
    const { container } = render(
      <ToolView
        payload={payload({
          view: "video_analysis",
          data: {
            source: "stream",
            media: "video",
            filename: "Starship Live",
            stream_url: "https://youtube.com/live/xyz",
            is_live: true,
            mode: "window",
            summary: "The booster is still on the mount.",
            frames: [
              {
                t_ms: 0,
                caption: "Rocket on the mount.",
                thumb_id: "sha-x",
                thumb_data_uri: "data:image/jpeg;base64,AAAA",
              },
            ],
            transcript: null,
          },
        })}
      />,
    );
    expect(container.querySelector("video")).toBeNull(); // no playable local video
    // The frame's still is the server-inlined data URI (no served-thumb route for a
    // stream), rendered directly as the <img> src — no external fetch (#9).
    const img = container.querySelector<HTMLImageElement>(".tv-vid-frame-img");
    expect(img?.getAttribute("src")).toBe("data:image/jpeg;base64,AAAA");
    expect(screen.getByText("Starship Live")).toBeInTheDocument();
    expect(screen.getByText("The booster is still on the mount.")).toBeInTheDocument();
  });

  it("embeds the YouTube player when a stream carries a youtube_id", () => {
    const { container } = render(
      <ToolView
        payload={payload({
          view: "video_analysis",
          data: {
            source: "stream",
            media: "video",
            filename: "Starship Live",
            youtube_id: "dQw4w9WgXcQ",
            is_live: true,
            stream_url: "https://youtube.com/live/xyz",
            summary: "On the pad.",
            frames: [
              { t_ms: 0, caption: "On the pad.", thumb_data_uri: "data:image/jpeg;base64,AA" },
            ],
            transcript: null,
          },
        })}
      />,
    );
    const iframe = container.querySelector("iframe");
    expect(iframe?.getAttribute("src")).toContain("youtube-nocookie.com/embed/dQw4w9WgXcQ");
    expect(container.querySelector("video")).toBeNull();
    // is_live + stream_url flow through to the header LIVE badge and source chip.
    expect(screen.getByText("LIVE")).toBeInTheDocument();
    expect(container.querySelector(".tv-vid-src")).not.toBeNull();
  });

  it("renders a weather_card from data-only slots (hero + hourly strip)", () => {
    const { container } = render(
      <ToolView
        payload={payload({
          view: "weather_card",
          data: {
            place: "Cocoa, Florida, United States",
            as_of: "1:14 PM",
            tz: "EDT",
            alert: {
              event: "Heat Advisory",
              tone: "advisory",
              headline: "Heat Advisory in effect until 8 PM EDT",
              more: 1,
            },
            now: {
              temp_f: 90,
              feels_f: 102,
              feels_hi_f: 110,
              feels_lo_f: 84,
              cond: "storm",
              is_day: true,
              label: "Thunderstorms",
              wind_mph: 8,
              wind_dir: "SE",
            },
            hi_f: 92,
            lo_f: 80,
            hours: [
              { label: "1p", temp_f: 90, feels_f: 102, cond: "storm", is_day: true, pop: 20 },
              { label: "12a", temp_f: 80, feels_f: 86, cond: "clear", is_day: false, pop: 0 },
            ],
          },
        })}
      />,
    );
    expect(container.querySelector(".tv-wx")).not.toBeNull();
    expect(container.querySelector(".tv-wx-cap")?.textContent).toContain(
      "Cocoa, Florida, United States",
    );
    // The official NWS alert banners at the top — advisory tone, event + "+N more".
    const banner = container.querySelector(".tv-wx-alert");
    expect(banner?.className).toContain("advisory");
    expect(banner?.textContent).toContain("Heat Advisory");
    expect(banner?.textContent).toContain("+1 more");
    expect(container.querySelector(".tv-wx-temp")?.textContent).toBe("90°F");
    expect(screen.getByText("feels 102°")).toBeInTheDocument();
    // A hot current feels-like (≥ the warn line) reads amber; the day's peak heat index
    // surfaces its own callout — the heat-advisory number the air high hides.
    expect(container.querySelector(".tv-wx-feels")?.className).toContain("hot");
    expect(container.querySelector(".tv-wx-heat")?.textContent).toContain("up to 110°");
    expect(screen.getByText("H 92°")).toBeInTheDocument();
    // The first hour is relabeled "Now"; later hours keep their clock label.
    expect(screen.getByText("Now")).toBeInTheDocument();
    expect(screen.getByText("12a")).toBeInTheDocument();
    // A zero precip-chance cell is hidden, not shown as "0%".
    const pops = container.querySelectorAll(".tv-wx-pop");
    expect(pops).toHaveLength(2);
    expect(String(pops[0]?.className)).not.toContain("none");
    expect(String(pops[1]?.className)).toContain("none");
    // No URL/markup rides the payload (#9) — glyphs are inline SVG.
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelectorAll(".tv-wx-svg").length).toBeGreaterThan(0);
  });

  const huUsData = {
    place: "Tampa, Florida, United States",
    as_of: "Sep 10, 3:00 PM UTC",
    active_count: 2,
    coverage: "us",
    storm: {
      name: "Elena",
      kind: "hurricane",
      cat: "3",
      sustained_mph: 120,
      sustained_level: "extreme",
      gust_mph: 150,
      gust_level: "extreme",
      pressure_mb: 948,
      pressure_level: "high",
      moving: "NNE 14 mph",
    },
    distance_mi: 215,
    bearing: "SSW",
    proximity: "near",
    alert: {
      level: "warning",
      kind: "hurricane",
      event: "Hurricane Warning",
      headline: "Hurricane Warning for Tampa Bay <b>now</b>",
    },
    track: [
      { lat: 25.5, lon: -85.0, label: "Now", cat: "3", past: false },
      { lat: 27.5, lon: -84.0, label: "+24h", cat: "2", past: false },
    ],
    cone: [
      { lat: 25.0, lon: -86.0 },
      { lat: 28.0, lon: -83.0 },
      { lat: 28.0, lon: -86.0 },
    ],
    you: { lat: 27.9475, lon: -82.4584 },
    nhc_url: "https://www.nhc.noaa.gov/graphics_at2.shtml",
    timeline: [
      { label: "9 PM", wind_mph: 35, gust_mph: 50, rain_in: 0.2, peak: false },
      { label: "12 AM", wind_mph: 70, gust_mph: 100, rain_in: 0.4, peak: true },
    ],
    arrival: { ts_force: "Wed 9 PM", hurricane_force: "Thu 2 AM" },
    impact: {
      wind: { mph: 70, gust: 100, level: "high" },
      surge: { band: "Up to 9 ft", level: "high" },
      rain: { in: 8, level: "moderate" },
      timing: { onset: "Wed 9 PM", peak: "Thu 4 AM", clear: "Thu 1 PM" },
    },
  };

  it("renders a hurricane_card with the NWS warning banner, hero, and tabs", () => {
    const { container } = render(
      <ToolView payload={payload({ view: "hurricane_card", data: huUsData })} />,
    );
    expect(container.querySelector(".tv-hu-cap")?.textContent).toContain(
      "Tampa, Florida, United States",
    );
    expect(container.querySelector(".tv-hu-cap")?.textContent).toContain("2 active");
    expect(screen.getByText("Elena")).toBeInTheDocument();
    expect(screen.getByText("Cat 3")).toBeInTheDocument();
    // A real warning shows the rose danger banner (not amber watch).
    const banner = container.querySelector(".tv-hu-alert");
    expect(String(banner?.className)).toContain("warning");
    expect(banner?.textContent).toContain("Hurricane Warning");
    // The upstream headline renders as ESCAPED text — no injected <b> element (#9).
    expect(banner?.querySelector("b")?.textContent).toBe("Hurricane Warning");
    expect(banner?.innerHTML).toContain("&lt;b&gt;now&lt;/b&gt;");
    // All three tabs are offered; Timeline is the default pane.
    const tabs = Array.from(container.querySelectorAll(".tv-hu-tabs button")).map(
      (b) => b.textContent,
    );
    expect(tabs).toEqual(["Timeline", "Track", "Impact"]);
    expect(container.querySelector(".tv-hu-strip")).not.toBeNull();
    expect(container.querySelector(".tv-hu-cell.peak")?.textContent).toContain("100");
    // No injected <img> host: tiles come from the on-box proxy (mounted only on the
    // Track tab) and the only URL is the public NHC link, rendered as an <a>.
    expect(container.querySelector("img")).toBeNull();
  });

  it("does NOT rebuild the map when the card re-renders", () => {
    // The reported bug, and the reason it was maddening rather than cosmetic: the card
    // rebuilds track/cone/you with `.flatMap` on every render, so the memo guarding the
    // map effect saw new identities every time and tore Leaflet down and back up. The
    // surface re-renders about once a second, which reset the owner's zoom and pan on
    // that cadence — a map you cannot pan for a whole second.
    const view = payload({ view: "hurricane_card", data: huUsData });
    const { container, rerender } = render(<ToolView payload={view} />);
    const [, trackBtn] = container.querySelectorAll(".tv-hu-tabs button");
    fireEvent.click(trackBtn as Element);
    expect(huMapSpy).toHaveBeenCalledTimes(1);

    // A fresh payload object carrying identical data, which is what every poll tick
    // hands this card.
    rerender(<ToolView payload={payload({ view: "hurricane_card", data: huUsData })} />);
    rerender(<ToolView payload={payload({ view: "hurricane_card", data: huUsData })} />);

    expect(huMapSpy).toHaveBeenCalledTimes(1);
  });

  it("rebuilds it when the storm actually moves", () => {
    // The other half: the guard must not be so sticky that a real forecast update
    // leaves a stale picture on screen.
    const { container, rerender } = render(
      <ToolView payload={payload({ view: "hurricane_card", data: huUsData })} />,
    );
    const [, trackBtn] = container.querySelectorAll(".tv-hu-tabs button");
    fireEvent.click(trackBtn as Element);
    expect(huMapSpy).toHaveBeenCalledTimes(1);

    const moved = {
      ...huUsData,
      track: [{ lat: 26.5, lon: -86.0, cat: "3", label: "now", past: false }],
    };
    rerender(<ToolView payload={payload({ view: "hurricane_card", data: moved })} />);

    expect(huMapSpy).toHaveBeenCalledTimes(2);
  });

  it("switches hurricane_card tabs to the Track map and Impact grid", () => {
    const { container } = render(
      <ToolView payload={payload({ view: "hurricane_card", data: huUsData })} />,
    );
    const [, trackBtn, impactBtn] = container.querySelectorAll(".tv-hu-tabs button");
    fireEvent.click(trackBtn as Element);
    // The Track tab mounts the Leaflet map (mocked) and hands it the REAL lat/lon
    // geometry — the public track + cone and the city-center `you` pin. Tiles come from
    // the on-box proxy, so there is still no <img> host on the payload.
    expect(container.querySelector(".tv-hu-map")).not.toBeNull();
    const mapArgs = huMapSpy.mock.calls[0];
    if (!mapArgs) throw new Error("renderHurricaneMap was not called");
    const mapData = mapArgs[1] as {
      track: { lat: number; lon: number; cat: string }[];
      cone: { lat: number; lon: number }[];
      you: { lat: number; lon: number } | null;
    };
    expect(mapData.track).toHaveLength(2);
    expect(mapData.track[0]).toMatchObject({ lat: 25.5, lon: -85.0, cat: "3" });
    expect(mapData.cone).toHaveLength(3);
    expect(mapData.you).toMatchObject({ lat: 27.9475, lon: -82.4584 });
    // The card links out to the storm's official NHC page.
    const nhc = container.querySelector(".tv-hu-nhc") as HTMLAnchorElement | null;
    expect(nhc?.getAttribute("href")).toBe("https://www.nhc.noaa.gov/graphics_at2.shtml");
    expect(nhc?.getAttribute("target")).toBe("_blank");
    fireEvent.click(impactBtn as Element);
    expect(container.querySelector(".tv-hu-grid")).not.toBeNull();
    expect(screen.getByText("Up to 9 ft")).toBeInTheDocument();
    // The Impact toggle flips to the storm's own stats, and the gauges are toned from
    // the backend severity tiers (not fixed decoration): Sustained 120 mph reads
    // extreme; Movement is a heading, so it carries no gauge bar.
    fireEvent.click(screen.getByText("Storm stats"));
    const sustained = screen.getByText("Sustained").closest(".tv-hu-icell");
    expect(String(sustained?.className)).toContain("lv-extreme");
    expect(sustained?.querySelector(".tv-hu-gauge")).not.toBeNull();
    const movement = screen.getByText("Movement").closest(".tv-hu-icell");
    expect(String(movement?.className)).toContain("lv-info");
    expect(movement?.querySelector(".tv-hu-gauge")).toBeNull();
  });

  it("degrades a global (out-of-coverage) hurricane_card to hero + Track only", () => {
    const { container } = render(
      <ToolView
        payload={payload({
          view: "hurricane_card",
          data: {
            place: "San Andrés, Colombia",
            coverage: "global",
            storm: {
              name: "Bret",
              kind: "tropical-storm",
              cat: "",
              sustained_mph: 60,
              moving: "W 12 mph",
            },
            distance_mi: 120,
            bearing: "E",
            proximity: "near",
            alert: null,
            track: [{ lat: 13.2, lon: -81.7, label: "Now", cat: "", past: false }],
            cone: [],
            you: { lat: 12.58, lon: -81.7 },
            nhc_url: "",
            timeline: [],
            arrival: { ts_force: null, hurricane_force: null },
            impact: {},
          },
        })}
      />,
    );
    // No alert banner; no category → the kind label is the badge.
    expect(container.querySelector(".tv-hu-alert")).toBeNull();
    expect(screen.getByText("Tropical Storm")).toBeInTheDocument();
    expect(screen.queryByText(/Cat /)).toBeNull();
    // Only the Track tab is offered (Timeline/Impact are empty and hidden), and the
    // Track pane renders its inline SVG map by default (the §4 "hero + Track only" path).
    const tabs = Array.from(container.querySelectorAll(".tv-hu-tabs button")).map(
      (b) => b.textContent,
    );
    expect(tabs).toEqual(["Track"]);
    // The Track pane mounts the (mocked) Leaflet map with the single forecast point.
    expect(container.querySelector(".tv-hu-map")).not.toBeNull();
    const mapArgs = huMapSpy.mock.calls[0];
    if (!mapArgs) throw new Error("renderHurricaneMap was not called");
    expect((mapArgs[1] as { track: unknown[] }).track).toHaveLength(1);
    // A global storm carries no NHC bin slot, so no external link is shown.
    expect(container.querySelector(".tv-hu-nhc")).toBeNull();
    expect(container.querySelector(".tv-hu-foot")?.textContent).toContain("NWS/NHC");
  });

  it("renders a weather_card week view as a daily list, not the hourly strip", () => {
    const { container } = render(
      <ToolView
        payload={payload({
          view: "weather_card",
          data: {
            place: "Portland, Oregon, United States",
            as_of: "9:30 AM",
            tz: "PDT",
            range: "week",
            now: {
              temp_f: 64,
              feels_f: 62,
              feels_hi_f: 79,
              feels_lo_f: 55,
              cond: "cloudy",
              is_day: true,
              label: "Overcast",
            },
            hi_f: 78,
            lo_f: 55,
            hours: [],
            days: [
              // Sun's heat index (105°) outruns its air high — a heat day; the others don't.
              {
                label: "Today",
                cond: "cloudy",
                hi_f: 78,
                lo_f: 55,
                feels_hi_f: 79,
                pop: 10,
                wind_mph: 8,
              },
              {
                label: "Sat",
                cond: "clear",
                hi_f: 80,
                lo_f: 56,
                feels_hi_f: 81,
                pop: 0,
                wind_mph: 7,
              },
              {
                label: "Sun",
                cond: "rain",
                hi_f: 71,
                lo_f: 52,
                feels_hi_f: 105,
                pop: 60,
                wind_mph: 12,
              },
            ],
          },
        })}
      />,
    );
    expect(container.querySelector(".tv-wx-days")).not.toBeNull();
    expect(container.querySelector(".tv-wx-strip")).toBeNull(); // no hourly strip for a week
    expect(container.querySelector(".tv-wx-alert")).toBeNull(); // no alert → no banner
    const rows = container.querySelectorAll(".tv-wx-day");
    expect(rows).toHaveLength(3);
    expect(screen.getByText("Today")).toBeInTheDocument();
    expect(screen.getByText("Sun")).toBeInTheDocument();
    expect(screen.getByText("80°")).toBeInTheDocument(); // Saturday's high
    // A mild current feels-like stays neutral (not amber), and no heat callout shows.
    expect(container.querySelector(".tv-wx-feels")?.className).not.toContain("hot");
    expect(container.querySelector(".tv-wx-heat")).toBeNull();
    // Only the heat day carries a peak-feels marker; the mild days don't.
    const feelsMarks = container.querySelectorAll(".tv-wx-dfeels");
    expect(feelsMarks).toHaveLength(1);
    expect(feelsMarks[0]?.textContent).toContain("105°");
    // The dry day hides its precip cell; the wet day shows it.
    const pops = container.querySelectorAll(".tv-wx-dpop");
    expect(String(pops[1]?.className)).toContain("none");
    expect(String(pops[2]?.className)).not.toContain("none");
    expect(container.querySelector("img")).toBeNull(); // inline glyphs only (#9)
  });

  it("shows the seed on the card so the owner can reuse it", () => {
    const withSeed = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: { image_id: "img_1", kind: "generate", width: 768, height: 768, seed: 4242 },
        })}
      />,
    );
    expect(withSeed.getByText("768 × 768 · seed 4242")).toBeInTheDocument();
    withSeed.unmount();
    // Absent seed simply omits it (older images carry no seed in the view).
    const noSeed = render(
      <ToolView
        payload={payload({ view: "generated_image", data: { image_id: "x", kind: "generate" } })}
      />,
    );
    expect(noSeed.queryByText(/seed/)).not.toBeInTheDocument();
    expect(noSeed.container.querySelector(".tv-genimg-cap")?.textContent).toBe("512 × 512");
  });

  it("labels a provenanced still by its origin, never 'seed 0 · <source>'", () => {
    // A grabbed frame / fetched web image reuses the generated_image card but is not a
    // render — its seed/model are 0/'web_fetch' sentinels that must not leak into the meta.
    const grabbed = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "f1",
            kind: "generate",
            width: 640,
            height: 360,
            seed: 0,
            model: "ffmpeg",
            provenance: "ffmpeg",
          },
        })}
      />,
    );
    expect(grabbed.getByText("640 × 360 · grabbed from video")).toBeInTheDocument();
    expect(grabbed.queryByText(/seed/)).not.toBeInTheDocument();
    grabbed.unmount();
    const fetched = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "w1",
            kind: "generate",
            width: 800,
            height: 800,
            seed: 0,
            model: "web_fetch",
            provenance: "web_fetch",
          },
        })}
      />,
    );
    expect(fetched.getByText("800 × 800 · fetched from web")).toBeInTheDocument();
    expect(fetched.queryByText(/web_fetch/)).not.toBeInTheDocument();
    fetched.unmount();
    const studio = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "j1",
            kind: "generate",
            width: 1280,
            height: 720,
            seed: 0,
            model: "jstream",
            provenance: "jstream",
          },
        })}
      />,
    );
    expect(studio.getByText("1280 × 720 · from JStream")).toBeInTheDocument();
    studio.unmount();
    const compare = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "c1",
            kind: "generate",
            width: 148,
            height: 40,
            seed: 0,
            model: "compare",
            provenance: "compare",
          },
        })}
      />,
    );
    expect(compare.getByText("148 × 40 · side-by-side comparison")).toBeInTheDocument();
    compare.unmount();
    // A render_html page: same card again, so the meta must not read "seed 0 · htmlrender".
    const rendered = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "h1",
            kind: "generate",
            width: 1800,
            height: 562,
            seed: 0,
            model: "htmlrender",
            provenance: "html",
          },
        })}
      />,
    );
    expect(rendered.getByText("1800 × 562 · rendered page")).toBeInTheDocument();
    expect(rendered.queryByText(/htmlrender/)).not.toBeInTheDocument();
  });

  it("a generate image drops the kind pill and offers a full-screen expand", () => {
    const { container, getByLabelText } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "img_7fa1",
            kind: "generate",
            prompt: "a fox",
            width: 768,
            height: 768,
          },
        })}
      />,
    );
    // The "generated" pill is gone; the frame is a button that opens the viewer.
    expect(container.querySelector(".tv-genimg-kind")).toBeNull();
    expect(getByLabelText("Expand image to full screen").tagName).toBe("BUTTON");
  });

  it("expanding a generate image opens a full-screen viewer, dismissable", () => {
    const { getByLabelText } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "img_7fa1",
            kind: "generate",
            prompt: "a fox",
            width: 768,
            height: 768,
          },
        })}
      />,
    );
    expect(document.querySelector(".fb-lightbox")).toBeNull();
    fireEvent.click(getByLabelText("Expand image to full screen"));
    const viewer = document.querySelector(".fb-lightbox");
    expect(viewer).not.toBeNull();
    // The viewer shows the by-id full image (never a model-authored URL).
    expect(viewer?.querySelector("img")?.getAttribute("src")).toBe(
      "/api/images/generated/img_7fa1",
    );
    fireEvent.click(getByLabelText("Close image"));
    expect(document.querySelector(".fb-lightbox")).toBeNull();
  });

  it("holds the live preview as a placeholder until the full image loads", () => {
    const { container } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "img_7fa1",
            kind: "generate",
            width: 768,
            height: 768,
            placeholder_data_uri: "data:image/jpeg;base64,AAA",
          },
        })}
      />,
    );
    const ph = container.querySelector(".tv-genimg-ph") as HTMLImageElement;
    expect(ph.getAttribute("src")).toBe("data:image/jpeg;base64,AAA");
    // Once the full image decodes it fades in OVER the placeholder, which is dropped only
    // when that fade ends (so the fade never runs through an empty frame).
    const img = container.querySelector(".tv-genimg-img") as HTMLImageElement;
    fireEvent.load(img);
    expect(container.querySelector(".tv-genimg-ph")).not.toBeNull();
    fireEvent.transitionEnd(img);
    expect(container.querySelector(".tv-genimg-ph")).toBeNull();
  });

  it("opens a fresh edit on its live frame, then the whole before, then wipes to the after", () => {
    vi.useFakeTimers();
    try {
      const { container } = render(
        <ToolView
          payload={payload({
            view: "generated_image",
            data: {
              image_id: "img_9c30",
              kind: "edit",
              width: 768,
              height: 1024,
              placeholder_data_uri: "data:image/jpeg;base64,AAA",
            },
          })}
        />,
      );
      const wrap = container.querySelector(".tv-genimg-cmpwrap") as HTMLElement;
      const cmp = container.querySelector(".tv-genimg-cmp") as HTMLElement;
      const ph = cmp.querySelector(".tv-genimg-ph") as HTMLImageElement;
      expect(ph.getAttribute("src")).toBe("data:image/jpeg;base64,AAA");
      // The whole BEFORE first, so the slide reveals the edit rather than stopping half way.
      expect(wrap.style.getPropertyValue("--pos")).toBe("100%");
      const [before, after] = [...cmp.querySelectorAll(".tv-genimg-img")] as HTMLImageElement[];
      fireEvent.load(after as HTMLImageElement);
      // Both pictures must be in before the placeholder lifts.
      expect(ph.classList.contains("gone")).toBe(false);
      fireEvent.load(before as HTMLImageElement);
      expect(ph.classList.contains("gone")).toBe(true);
      act(() => {
        vi.advanceTimersByTime(1000);
      });
      expect(wrap.style.getPropertyValue("--pos")).toBe("0%");
      expect(wrap.classList.contains("revealing")).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  // Fails the compare's BEFORE picture every time it is fetched, letting each retry fire.
  function failBeforeEveryTime(container: HTMLElement, times: number): void {
    for (let i = 0; i < times; i++) {
      const img = container.querySelector(".tv-genimg-cmp > .tv-genimg-img") as HTMLImageElement;
      fireEvent.error(img);
      act(() => {
        vi.advanceTimersByTime(15000);
      });
    }
  }

  const freshEdit = payload({
    view: "generated_image",
    data: {
      image_id: "img_9c30",
      kind: "edit",
      width: 768,
      height: 1024,
      placeholder_data_uri: "data:image/jpeg;base64,AAA",
    },
  });

  it("retries a picture that failed to load, without ever showing its alt text", () => {
    vi.useFakeTimers();
    try {
      const { container } = render(<ToolView payload={freshEdit} />);
      const cmp = container.querySelector(".tv-genimg-cmp") as HTMLElement;
      const before = cmp.querySelector(":scope > .tv-genimg-img") as HTMLImageElement;
      expect(before.getAttribute("src")).toBe("/api/images/generated/img_9c30/source");
      fireEvent.error(before);
      // Hidden while the retry waits: a broken <img> would lay out the whole instruction.
      expect(cmp.querySelector(":scope > .tv-genimg-img")).toBeNull();
      // The live frame holds while it retries.
      expect(cmp.querySelector(".tv-genimg-ph")?.classList.contains("gone")).toBe(false);
      act(() => {
        vi.advanceTimersByTime(1500);
      });
      const again = cmp.querySelector(":scope > .tv-genimg-img") as HTMLImageElement;
      expect(again.getAttribute("src")).toBe("/api/images/generated/img_9c30/source?retry=1");
      fireEvent.load(again);
      fireEvent.load(cmp.querySelector(".tv-genimg-after .tv-genimg-img") as HTMLImageElement);
      expect(cmp.querySelector(".tv-genimg-ph")?.classList.contains("gone")).toBe(true);
      expect(cmp.querySelector(".tv-genimg-fail")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("gives up after its retries to a Retry notice and lifts the live frame", () => {
    vi.useFakeTimers();
    try {
      const { container, getByRole } = render(<ToolView payload={freshEdit} />);
      fireEvent.load(
        container.querySelector(".tv-genimg-after .tv-genimg-img") as HTMLImageElement,
      );
      failBeforeEveryTime(container, 4);
      expect(container.querySelector(".tv-genimg-cmp > .tv-genimg-img")).toBeNull();
      expect(getByRole("status")).toHaveTextContent("Picture didn't load");
      expect(container.querySelector(".tv-genimg-ph")?.classList.contains("gone")).toBe(true);
      fireEvent.click(getByRole("button", { name: "Retry" }));
      const back = container.querySelector(".tv-genimg-cmp > .tv-genimg-img") as HTMLImageElement;
      expect(back.getAttribute("src")).toBe("/api/images/generated/img_9c30/source?retry=4");
      expect(container.querySelector(".tv-genimg-fail")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("a Retry after giving up doesn't fade the live frame back over the loaded half", () => {
    vi.useFakeTimers();
    try {
      const { container, getByRole } = render(<ToolView payload={freshEdit} />);
      fireEvent.load(
        container.querySelector(".tv-genimg-after .tv-genimg-img") as HTMLImageElement,
      );
      failBeforeEveryTime(container, 4);
      fireEvent.click(getByRole("button", { name: "Retry" }));
      expect(container.querySelector(".tv-genimg-ph")?.classList.contains("gone")).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a picture that changes mid-retry starts clean, with no stale retry", () => {
    vi.useFakeTimers();
    try {
      const edit = (id: string) =>
        payload({
          view: "generated_image",
          data: { image_id: id, kind: "edit", width: 768, height: 1024 },
        });
      const { container, rerender } = render(<ToolView payload={edit("img_a")} />);
      fireEvent.error(
        container.querySelector(".tv-genimg-cmp > .tv-genimg-img") as HTMLImageElement,
      );
      rerender(<ToolView payload={edit("img_b")} />);
      act(() => {
        vi.advanceTimersByTime(15000);
      });
      const img = container.querySelector(".tv-genimg-cmp > .tv-genimg-img") as HTMLImageElement;
      expect(img.getAttribute("src")).toBe("/api/images/generated/img_b/source");
    } finally {
      vi.useRealTimers();
    }
  });

  it("an edit card follows a mode picked in another tab", () => {
    const { container } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: { image_id: "img_a", kind: "edit", width: 768, height: 1024 },
        })}
      />,
    );
    act(() => {
      localStorage.setItem("jbrain.editViewMode", "edited");
      window.dispatchEvent(new StorageEvent("storage", { key: "jbrain.editViewMode" }));
    });
    expect(container.querySelector(".tv-genimg-cmp")).toBeNull();
  });

  it("tries a failed picture again when the network comes back", () => {
    vi.useFakeTimers();
    try {
      const { container } = render(<ToolView payload={freshEdit} />);
      failBeforeEveryTime(container, 4);
      expect(container.querySelector(".tv-genimg-fail")).not.toBeNull();
      act(() => {
        window.dispatchEvent(new Event("online"));
      });
      expect(container.querySelector(".tv-genimg-fail")).toBeNull();
      expect(container.querySelector(".tv-genimg-cmp > .tv-genimg-img")).not.toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("a generated picture that keeps failing shows the Retry notice, not a blank frame", () => {
    vi.useFakeTimers();
    try {
      const { container, getByRole } = render(
        <ToolView
          payload={payload({
            view: "generated_image",
            data: { image_id: "img_7fa1", kind: "generate", width: 768, height: 768 },
          })}
        />,
      );
      for (let i = 0; i < 4; i++) {
        fireEvent.error(container.querySelector(".tv-genimg-img") as HTMLImageElement);
        act(() => {
          vi.advanceTimersByTime(15000);
        });
      }
      expect(getByRole("status")).toHaveTextContent("Picture didn't load");
      // Not inside the zoom button: a button can't hold a button.
      expect(container.querySelector("button.tv-genimg-frame")).toBeNull();
      fireEvent.click(getByRole("button", { name: "Retry" }));
      expect(container.querySelector("button.tv-genimg-frame .tv-genimg-img")).not.toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("Edited on one edit card shows every edit edited-only, and stays until Compare", () => {
    const edit = (id: string) =>
      payload({
        view: "generated_image",
        data: { image_id: id, kind: "edit", width: 768, height: 1024 },
      });
    const first = render(<ToolView payload={edit("img_a")} />);
    const second = render(<ToolView payload={edit("img_b")} />);
    fireEvent.click(within(first.container).getByLabelText("Edited"));
    for (const card of [first, second]) {
      expect(card.container.querySelector(".tv-genimg-cmp")).toBeNull();
      expect(card.container.querySelector(".tv-genimg-frame")).not.toBeNull();
      expect(within(card.container).getByLabelText("Edited")).toHaveAttribute(
        "aria-pressed",
        "true",
      );
    }
    expect(localStorage.getItem("jbrain.editViewMode")).toBe("edited");
    // A card that arrives later (a new edit, another chat) opens edited-only too.
    const later = render(<ToolView payload={edit("img_c")} />);
    expect(later.container.querySelector(".tv-genimg-cmp")).toBeNull();
    // Compare on any one of them turns it back for all.
    fireEvent.click(within(second.container).getByLabelText("Compare"));
    for (const card of [first, second, later]) {
      expect(card.container.querySelector(".tv-genimg-cmp")).not.toBeNull();
    }
    expect(localStorage.getItem("jbrain.editViewMode")).toBe("compare");
  });

  it("a fresh edit while Edited is set hands the live frame straight to the result", () => {
    const { container } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: { image_id: "img_z", kind: "edit", width: 768, height: 1024 },
        })}
      />,
    );
    fireEvent.click(within(container).getByLabelText("Edited"));
    const fresh = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "img_9c30",
            kind: "edit",
            width: 768,
            height: 1024,
            placeholder_data_uri: "data:image/jpeg;base64,AAA",
          },
        })}
      />,
    );
    expect(container.querySelector(".tv-genimg-cmp")).toBeNull();
    const ph = fresh.container.querySelector(".tv-genimg-frame .tv-genimg-ph") as HTMLImageElement;
    expect(ph.getAttribute("src")).toBe("data:image/jpeg;base64,AAA");
    // Back on Compare it opens mid-wipe: the hand-off already played.
    fireEvent.click(within(fresh.container).getByLabelText("Compare"));
    const wrap = fresh.container.querySelector(".tv-genimg-cmpwrap") as HTMLElement;
    expect(wrap.style.getPropertyValue("--pos")).toBe("50%");
  });

  it("plays the edit's hand-off once: back on Compare it opens mid-wipe", () => {
    const { container, getByLabelText } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "img_9c30",
            kind: "edit",
            width: 768,
            height: 1024,
            placeholder_data_uri: "data:image/jpeg;base64,AAA",
          },
        })}
      />,
    );
    fireEvent.click(getByLabelText("Edited"));
    fireEvent.click(getByLabelText("Compare"));
    const wrap = container.querySelector(".tv-genimg-cmpwrap") as HTMLElement;
    expect(wrap.style.getPropertyValue("--pos")).toBe("50%");
    expect(wrap.querySelector(".tv-genimg-ph")).toBeNull();
  });

  it("drops a cached picture's placeholder even when no fade runs", () => {
    vi.useFakeTimers();
    try {
      const { container } = render(
        <ToolView
          payload={payload({
            view: "generated_image",
            data: {
              image_id: "img_7fa1",
              kind: "generate",
              width: 768,
              height: 768,
              placeholder_data_uri: "data:image/jpeg;base64,AAA",
            },
          })}
        />,
      );
      fireEvent.load(container.querySelector(".tv-genimg-img") as HTMLImageElement);
      act(() => {
        vi.advanceTimersByTime(1500);
      });
      expect(container.querySelector(".tv-genimg-ph")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("a reopened edit (no live frame) opens mid-wipe with no placeholder", () => {
    const { container } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: { image_id: "img_9c30", kind: "edit", width: 768, height: 1024 },
        })}
      />,
    );
    const wrap = container.querySelector(".tv-genimg-cmpwrap") as HTMLElement;
    expect(wrap.style.getPropertyValue("--pos")).toBe("50%");
    expect(wrap.querySelector(".tv-genimg-ph")).toBeNull();
  });

  it("renders an edit generated_image as a before/after compare with the source src", () => {
    const { container, getByText } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: {
            image_id: "img_9c30",
            kind: "edit",
            prompt: "Make the sky stormy",
            width: 768,
            height: 1024,
            model: "qwen-image-edit",
          },
        })}
      />,
    );
    const imgs = [...container.querySelectorAll("img")] as HTMLImageElement[];
    const srcs = imgs.map((i) => i.getAttribute("src"));
    // Before = the source bytes resolved by id; after = the result, both by id.
    expect(srcs).toContain("/api/images/generated/img_9c30/source");
    expect(srcs).toContain("/api/images/generated/img_9c30");
    // Labeled on the picture and at the scrub bar's two ends.
    expect(container.querySelector(".tv-genimg-lbl.b")).toHaveTextContent("BEFORE");
    expect(container.querySelector(".tv-genimg-lbl.a")).toHaveTextContent("AFTER");
    expect(container.querySelector(".tv-genimg-end.b")).toHaveTextContent("BEFORE");
    expect(getByText("768 × 1024 · qwen-image-edit")).toBeInTheDocument();
    // No corner kind pill — the BEFORE/AFTER labels already say it's an edit.
    expect(container.querySelector(".tv-genimg-kind")).toBeNull();
  });

  it("the edit toggle switches between Compare (slider) and a zoomable Edited view", () => {
    const { container, getByLabelText } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: { image_id: "img_9c30", kind: "edit", width: 768, height: 1024 },
        })}
      />,
    );
    // The toggle is icon-only (text labels overflowed); the modes carry aria-labels.
    expect(container.querySelector(".tv-genimg-cmp")).not.toBeNull();
    expect(container.querySelector(".tv-genimg-frame")).toBeNull();
    expect(getByLabelText("Compare")).toHaveAttribute("aria-pressed", "true");

    // "Edited" drops the slider for a single clickable frame of the result, which
    // opens the full-screen viewer (the same as a generated image).
    fireEvent.click(getByLabelText("Edited"));
    expect(container.querySelector(".tv-genimg-cmp")).toBeNull();
    const frame = container.querySelector(".tv-genimg-frame") as HTMLElement;
    expect(frame.tagName).toBe("BUTTON");
    expect(frame.querySelector("img")?.getAttribute("src")).toBe("/api/images/generated/img_9c30");
    fireEvent.click(frame);
    expect(document.querySelector(".fb-lightbox")).not.toBeNull();

    // …and back to the slider.
    fireEvent.click(getByLabelText("Compare"));
    expect(container.querySelector(".tv-genimg-cmp")).not.toBeNull();
  });

  it("the picture is not a drag surface; the scrub bar under it moves the wipe", () => {
    const { container, getByRole } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: { image_id: "img_9c30", kind: "edit", width: 768, height: 1024 },
        })}
      />,
    );
    const wrap = container.querySelector(".tv-genimg-cmpwrap") as HTMLElement;
    const cmp = container.querySelector(".tv-genimg-cmp") as HTMLElement;
    const bar = getByRole("slider", { name: "Before/after position" });
    // jsdom has no layout, so stub the picture's rect the bar measures against.
    cmp.getBoundingClientRect = () =>
      ({ left: 0, width: 200, top: 0, height: 200, right: 200, bottom: 200 }) as DOMRect;
    // jsdom's synthetic PointerEvent drops clientX from the init dict, so build
    // each event and define the coordinate the drag handler reads on it.
    function pointer(
      el: Element,
      make: (el: Element) => Event,
      clientX: number,
      clientY = 0,
    ): void {
      const ev = make(el);
      Object.defineProperty(ev, "clientX", { value: clientX });
      Object.defineProperty(ev, "clientY", { value: clientY });
      fireEvent(el, ev);
    }
    const pos = () => wrap.style.getPropertyValue("--pos");

    // A finger on the picture leaves the wipe alone, so the page can scroll.
    pointer(cmp, (el) => createEvent.pointerDown(el, { pointerId: 1 }), 20);
    pointer(cmp, (el) => createEvent.pointerMove(el, { pointerId: 1 }), 180);
    expect(pos()).toBe("50%");

    // A sideways drag on the bar moves it: 50 / 200 → 25%, 150 / 200 → 75%.
    pointer(bar, (el) => createEvent.pointerDown(el, { pointerId: 2 }), 100);
    pointer(bar, (el) => createEvent.pointerMove(el, { pointerId: 2 }), 50);
    expect(pos()).toBe("25%");
    pointer(bar, (el) => createEvent.pointerMove(el, { pointerId: 2 }), 150);
    expect(pos()).toBe("75%");
    pointer(bar, (el) => createEvent.pointerUp(el, { pointerId: 2 }), 150);
    expect(bar).toHaveAttribute("aria-valuenow", "75");

    // A vertical swipe on the bar is a scroll: the moves inside the browser's touch slop
    // and its pointercancel leave the line alone.
    pointer(bar, (el) => createEvent.pointerDown(el, { pointerId: 3 }), 10, 0);
    pointer(bar, (el) => createEvent.pointerMove(el, { pointerId: 3 }), 13, 12);
    fireEvent.pointerCancel(bar, { pointerId: 3 });
    expect(pos()).toBe("75%");
    // …and one that ends without a cancel isn't taken as a tap either.
    pointer(bar, (el) => createEvent.pointerDown(el, { pointerId: 5 }), 10, 0);
    pointer(bar, (el) => createEvent.pointerUp(el, { pointerId: 5 }), 12, 40);
    expect(pos()).toBe("75%");
    // A jitter under the sideways threshold doesn't start a drag.
    pointer(bar, (el) => createEvent.pointerDown(el, { pointerId: 6 }), 100, 0);
    pointer(bar, (el) => createEvent.pointerMove(el, { pointerId: 6 }), 104, 0);
    expect(pos()).toBe("75%");
    fireEvent.pointerCancel(bar, { pointerId: 6 });

    // A tap jumps to where it landed.
    pointer(bar, (el) => createEvent.pointerDown(el, { pointerId: 4 }), 20);
    pointer(bar, (el) => createEvent.pointerUp(el, { pointerId: 4 }), 20);
    expect(pos()).toBe("10%");
  });

  it("a mouse drags the bar at any angle, and a right-click is ignored", () => {
    const { container, getByRole } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: { image_id: "img_9c30", kind: "edit", width: 768, height: 1024 },
        })}
      />,
    );
    const wrap = container.querySelector(".tv-genimg-cmpwrap") as HTMLElement;
    const cmp = container.querySelector(".tv-genimg-cmp") as HTMLElement;
    const bar = getByRole("slider", { name: "Before/after position" });
    cmp.getBoundingClientRect = () =>
      ({ left: 0, width: 200, top: 0, height: 200, right: 200, bottom: 200 }) as DOMRect;
    function pointer(make: (el: Element) => Event, x: number, y: number): void {
      const ev = make(bar);
      Object.defineProperty(ev, "clientX", { value: x });
      Object.defineProperty(ev, "clientY", { value: y });
      Object.defineProperty(ev, "pointerType", { value: "mouse" });
      fireEvent(bar, ev);
    }
    pointer((el) => createEvent.pointerDown(el, { pointerId: 1, button: 2 }), 20, 0);
    pointer((el) => createEvent.pointerUp(el, { pointerId: 1, button: 2 }), 20, 0);
    expect(wrap.style.getPropertyValue("--pos")).toBe("50%");
    pointer((el) => createEvent.pointerDown(el, { pointerId: 1, button: 0 }), 100, 0);
    pointer((el) => createEvent.pointerMove(el, { pointerId: 1 }), 140, 30);
    expect(wrap.style.getPropertyValue("--pos")).toBe("70%");
  });

  it("the scrub bar is keyboard-operable and clamps to 0–100", () => {
    const { container, getByRole } = render(
      <ToolView
        payload={payload({
          view: "generated_image",
          data: { image_id: "img_9c30", kind: "edit", width: 768, height: 1024 },
        })}
      />,
    );
    const wrap = container.querySelector(".tv-genimg-cmpwrap") as HTMLElement;
    const bar = getByRole("slider", { name: "Before/after position" });
    fireEvent.keyDown(bar, { key: "ArrowRight" });
    expect(wrap.style.getPropertyValue("--pos")).toBe("52%");
    fireEvent.keyDown(bar, { key: "ArrowLeft", shiftKey: true });
    expect(wrap.style.getPropertyValue("--pos")).toBe("42%");
    fireEvent.keyDown(bar, { key: "End" });
    fireEvent.keyDown(bar, { key: "ArrowRight" });
    expect(bar).toHaveAttribute("aria-valuenow", "100");
    // The end label under the thumb fades out.
    expect(container.querySelector(".tv-genimg-end.a")).toHaveClass("hide");
    fireEvent.keyDown(bar, { key: "Home" });
    expect(bar).toHaveAttribute("aria-valuenow", "0");
    expect(container.querySelector(".tv-genimg-end.b")).toHaveClass("hide");
    // Other keys pass through.
    fireEvent.keyDown(bar, { key: "a" });
    expect(bar).toHaveAttribute("aria-valuenow", "0");
  });

  it("renders a server_metrics view as a labeled sparkline stack", () => {
    const point = (over: Record<string, unknown>) => ({
      t: "2026-06-22T00:00:00Z",
      load_1m: 0.5,
      mem_used_bytes: 60 * 2 ** 30,
      mem_total_bytes: 128 * 2 ** 30,
      disk_used_bytes: 500 * 2 ** 30,
      disk_total_bytes: 2000 * 2 ** 30,
      gpu_busy_percent: 40,
      fan_rpm_max: 2100,
      power_w: 14.0,
      ...over,
    });
    const { getByText } = render(
      <ToolView
        payload={payload({
          view: "server_metrics",
          data: {
            range: "24h",
            resolution: "raw",
            points: [
              point({ load_1m: 0.5 }),
              point({ load_1m: 1.5, fan_rpm_max: 2600, power_w: 31.0 }),
            ],
          },
        })}
      />,
    );
    expect(getByText("Server health · 24h")).toBeInTheDocument();
    expect(getByText("2 buckets of 30 s")).toBeInTheDocument();
    expect(getByText("CPU load (threads running or waiting)")).toBeInTheDocument();
    expect(getByText("APU power")).toBeInTheDocument();
    // Peak readout reflects the higher bucket (load 1.5, fan 2600, power 31W).
    expect(getByText("1.50 peak")).toBeInTheDocument();
    expect(getByText("2600 rpm peak")).toBeInTheDocument();
    expect(getByText("31.0 W peak")).toBeInTheDocument();
  });

  it("server_metrics with no points states it, no crash", () => {
    const { getByText } = render(
      <ToolView payload={payload({ view: "server_metrics", data: { points: [] } })} />,
    );
    expect(getByText("No host-metrics samples recorded.")).toBeInTheDocument();
  });

  it("renders a not_approved plan_card with the title, checklist, and owner Approve", async () => {
    expect(isKnownView("plan_card")).toBe(true);
    // The mount reconcile pulls server truth; here it agrees with the seed (still a draft).
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "not_approved", body: PLAN_BODY }),
    );
    const approve = vi.spyOn(api, "approvePlan").mockResolvedValue(planOut({ status: "in_work" }));
    const onPlanChanged = vi.fn();
    const { getByText, getByRole } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: {
            plan_id: "p1",
            session_id: "s1",
            body: PLAN_BODY,
            status: "not_approved",
            updated_at: "2026-08-06T00:00:00Z",
          },
        })}
        onPlanChanged={onPlanChanged}
      />,
    );
    // Title from the heading, both steps, and the flag-enum chip (never a model color).
    expect(getByText("Buying guide — budget keyboards")).toBeInTheDocument();
    expect(getByText("Search for current budget keyboards")).toBeInTheDocument();
    expect(getByText("Awaiting approval")).toHaveClass("flag-not_approved");
    // The owner-only Approve gesture POSTs approve, then signals the surface to refresh.
    fireEvent.click(getByRole("button", { name: "Approve" }));
    // It names the write the owner was looking at, so a newer rewrite is refused, not approved.
    await waitFor(() =>
      expect(approve).toHaveBeenCalledWith("p1", { seenUpdatedAt: "2026-08-06T00:00:00Z" }),
    );
    expect(onPlanChanged).toHaveBeenCalled();
  });

  it("Run in background approves the plan with the larger ceilings", async () => {
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "not_approved", body: PLAN_BODY }),
    );
    const approve = vi
      .spyOn(api, "approvePlan")
      .mockResolvedValue(planOut({ status: "in_work", background: true }));
    const { getByRole } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "not_approved" },
        })}
      />,
    );
    await waitFor(() => expect(api.getPlan).toHaveBeenCalled());
    fireEvent.click(getByRole("button", { name: "Run in background" }));
    await waitFor(() =>
      expect(approve).toHaveBeenCalledWith("p1", {
        background: true,
        seenUpdatedAt: "2026-08-06T00:00:00Z",
      }),
    );
  });

  it("a plan jerv rewrote since the owner looked is re-read, not approved", async () => {
    const get = vi
      .spyOn(api, "getPlan")
      .mockResolvedValue(planOut({ status: "not_approved", body: PLAN_BODY }));
    vi.spyOn(api, "approvePlan").mockRejectedValue(new ApiError(409, "changed"));
    const { getByRole, findByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "not_approved" },
        })}
      />,
    );
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1));
    fireEvent.click(getByRole("button", { name: "Approve" }));
    expect(await findByText(/changed this plan after you opened it/)).toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(2);
    expect(getByRole("button", { name: "Approve" })).toBeInTheDocument();
  });

  it("says why a plan stopped when it used its budget", async () => {
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "in_work", body: PLAN_BODY, budget_spent: true }),
    );
    const { findByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "not_approved" },
        })}
      />,
    );
    expect(await findByText(/used its budget of steps/)).toBeInTheDocument();
  });

  it("renders a structured plan_card's tasks, sub-tasks, results and per-task notes", async () => {
    const tasks = [
      {
        id: "t1",
        title: "Find carry-ons",
        status: "done" as const,
        result: "5 found",
        started_at: "2026-12-13T10:00:00Z",
        finished_at: "2026-12-13T10:02:14Z",
      },
      {
        id: "t2",
        title: "Compare them",
        status: "active" as const,
        subtasks: [{ id: "t2.1", title: "Weight", status: "todo" as const }],
      },
    ];
    const results = [
      { task_id: "t1", note: "Cotopaxi, Peak Design" },
      { note: "plan-wide caveat" },
    ];
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "not_approved", title: "Carry-ons", tasks, results }),
    );
    const { getByText, getByRole, queryByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: {
            plan_id: "p1",
            session_id: "s1",
            body: "",
            title: "Carry-ons",
            tasks,
            results,
            status: "not_approved",
          },
        })}
      />,
    );
    expect(getByText("Carry-ons")).toBeInTheDocument();
    expect(getByText("5 found")).toBeInTheDocument();
    expect(getByText("2m 14s")).toBeInTheDocument();
    expect(getByText("Weight")).toBeInTheDocument();
    expect(getByText("1 of 2 tasks")).toBeInTheDocument();
    // The plan-wide note stays in the results list; the task's note folds under its task.
    expect(getByText("Step 1")).toBeInTheDocument();
    expect(queryByText("Cotopaxi, Peak Design")).not.toBeInTheDocument();
    fireEvent.click(getByRole("button", { name: /Find carry-ons/ }));
    expect(getByText("Cotopaxi, Peak Design")).toBeInTheDocument();
  });

  it("shows a running task's latest progress lines and folds the rest behind its tap", async () => {
    const progress = ["staged frames", "laid out clips", "checked corners", "muxed audio"].map(
      (text) => ({ text, at: "2026-12-15T20:00:00Z" }),
    );
    const tasks = [
      { id: "t1", title: "Paint", status: "done" as const, progress: progress.slice(0, 1) },
      { id: "t2", title: "Build the page", status: "active" as const, progress },
    ];
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "not_approved", title: "Video", tasks, results: [] }),
    );
    const { getByText, getByRole, queryByText, getAllByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: "", title: "Video", tasks, results: [] },
        })}
      />,
    );
    // The running task shows its latest three; the oldest folds away, as does a done task's.
    expect(getByText("muxed audio")).toBeInTheDocument();
    expect(getByText("laid out clips")).toBeInTheDocument();
    expect(queryByText("staged frames")).not.toBeInTheDocument();
    fireEvent.click(getByRole("button", { name: /Build the page/ }));
    expect(getByText("staged frames")).toBeInTheDocument();
    fireEvent.click(getByRole("button", { name: /Paint/ }));
    expect(getAllByText("staged frames")).toHaveLength(2);
  });

  it("edits then approves a plan_card draft in place", async () => {
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "not_approved", body: PLAN_BODY }),
    );
    const edit = vi.spyOn(api, "editPlan").mockResolvedValue(planOut());
    const approve = vi.spyOn(api, "approvePlan").mockResolvedValue(planOut({ status: "in_work" }));
    const { getByRole, getByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "not_approved" },
        })}
      />,
    );
    fireEvent.click(getByRole("button", { name: "Edit" }));
    const box = getByRole("textbox", { name: "Correct the plan" }) as HTMLTextAreaElement;
    expect(box.value).toContain("Search for current budget keyboards");
    fireEvent.change(box, { target: { value: "# New\n- [ ] one" } });
    fireEvent.click(getByText("Save & approve"));
    await waitFor(() => expect(edit).toHaveBeenCalledWith("p1", "# New\n- [ ] one"));
    // The approve names the write the edit just made, so a rewrite in between is refused.
    expect(approve).toHaveBeenCalledWith("p1", { seenUpdatedAt: "2026-08-06T00:00:00Z" });
  });

  it("shows the auto-resume countdown + controls while in_work", async () => {
    const due = new Date(Date.now() + 45_000).toISOString();
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "in_work", body: PLAN_BODY, continuation_due_at: due }),
    );
    const cont = vi.spyOn(api, "continuePlan").mockResolvedValue(planOut());
    const { getByText, getByRole } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "in_work" },
        })}
      />,
    );
    // The card polls GET /plans and, once continuation_due_at lands, shows the countdown.
    await waitFor(() => expect(getByText(/continuing in/)).toBeInTheDocument());
    expect(getByText("Working to plan")).toHaveClass("flag-in_work");
    fireEvent.click(getByRole("button", { name: "Continue now" }));
    await waitFor(() => expect(cont).toHaveBeenCalledWith("p1"));
  });

  it("renders the distinct await_owner state with no countdown", async () => {
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "in_work", body: PLAN_BODY, awaiting_owner: true }),
    );
    const { getByText, queryByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "in_work" },
        })}
      />,
    );
    await waitFor(() => expect(getByText("Waiting for you")).toHaveClass("flag-await_owner"));
    expect(queryByText(/continuing in/)).not.toBeInTheDocument();
  });

  it("keeps a not_approved draft approvable even when awaiting_owner is stale", async () => {
    // Regression: jerv can flag a not_approved DRAFT as awaiting_owner (a natural read of
    // "don't start until I approve"). The card must stay a draft — Approve/Edit, never the
    // "Waiting for you" state, which would strand the owner with no way to approve.
    const reconciled = `${PLAN_BODY}\n- [ ] Reconciled extra step`;
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "not_approved", body: reconciled, awaiting_owner: true }),
    );
    const approve = vi.spyOn(api, "approvePlan").mockResolvedValue(planOut({ status: "in_work" }));
    const { getByText, getByRole, queryByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "not_approved" },
        })}
      />,
    );
    // Wait until the mount reconcile has folded server truth (awaiting_owner=true + the new
    // step) — proven by the extra step appearing.
    await waitFor(() => expect(getByText("Reconciled extra step")).toBeInTheDocument());
    // Even with awaiting_owner set, the draft stays approvable: the not_approved chip + Approve,
    // never the await-owner state.
    expect(getByText("Awaiting approval")).toHaveClass("flag-not_approved");
    expect(queryByText("Waiting for you")).not.toBeInTheDocument();
    fireEvent.click(getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(approve).toHaveBeenCalledWith("p1", expect.anything()));
  });

  it("suppresses the countdown when the next step starts immediately (due-now)", async () => {
    // Approve / Continue now / a busy-retry arm the continuation due-NOW; the "continuing in
    // 0:00" controls must never flash — the step is starting, not waiting a window.
    const getPlan = vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({
        status: "in_work",
        body: PLAN_BODY,
        continuation_due_at: new Date().toISOString(),
      }),
    );
    const { queryByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "in_work" },
        })}
      />,
    );
    await waitFor(() => expect(getPlan).toHaveBeenCalled());
    // A due-now window never renders the countdown (a real 45s window still does — covered above).
    expect(queryByText(/continuing in/)).not.toBeInTheDocument();
    expect(queryByText("Continue now")).not.toBeInTheDocument();
  });

  it("renders each step-result as its own collapsible in the plan card", async () => {
    const results = [
      {
        heading: "Step 1 — Top-rated carry-ons",
        note: "Found **Cotopaxi Allpa** and Peak Design 45L.",
      },
      { note: "A second entry with no heading." },
    ];
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "in_work", body: PLAN_BODY, results }),
    );
    const { getByText, getByRole, queryByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "in_work", results },
        })}
      />,
    );
    // Each finished step folds on its OWN — two separate toggles, both default CLOSED (the
    // headings/notes are hidden until each is opened), a headless entry labeled "Step N".
    const t1 = getByRole("button", { name: "Step 1 — Top-rated carry-ons" });
    getByRole("button", { name: "Step 2" }); // the no-heading entry falls back to its index
    expect(queryByText(/Cotopaxi Allpa/)).not.toBeInTheDocument();
    expect(queryByText(/second entry with no heading/)).not.toBeInTheDocument();
    // Opening ONLY the first reveals just its note — the second stays folded (independent).
    fireEvent.click(t1);
    expect(getByText(/Cotopaxi Allpa/)).toBeInTheDocument();
    expect(queryByText(/second entry with no heading/)).not.toBeInTheDocument();
    // Opening the second reveals its note too.
    fireEvent.click(getByRole("button", { name: "Step 2" }));
    expect(getByText(/second entry with no heading/)).toBeInTheDocument();
  });

  it("shows the time spent on each step when the result carries it", async () => {
    const results = [
      { heading: "Chris Gleason", note: "profile", secs: 134 }, // 2m 14s
      { note: "quick one", secs: 45 }, // 45s
      { heading: "Compare", note: "done", secs: 3780 }, // 1h 3m
    ];
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "in_work", body: PLAN_BODY, results }),
    );
    const { getByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "in_work", results },
        })}
      />,
    );
    await waitFor(() => expect(api.getPlan).toHaveBeenCalled());
    // The duration shows on each step's (collapsed) header, formatted compactly.
    getByText("2m 14s");
    getByText("45s");
    getByText("1h 3m");
  });

  it("omnibox RESOLVE mode follows the active plan and mutates by its resolved id", async () => {
    // The omnibox seeds usePlanState with a bare status and NO planId → RESOLVE mode: it must
    // poll getActivePlan (not getPlan) and mutate whatever plan that resolves to, so it follows
    // a newly-created plan instead of locking onto a stale id.
    const due = new Date(Date.now() + 45000).toISOString();
    const getActive = vi
      .spyOn(api, "getActivePlan")
      .mockResolvedValue(
        planOut({ plan_id: "p2", status: "in_work", body: PLAN_BODY, continuation_due_at: due }),
      );
    const getPlan = vi.spyOn(api, "getPlan");
    const cont = vi.spyOn(api, "continuePlan").mockResolvedValue(planOut({ plan_id: "p2" }));
    const { result } = renderHook(() => usePlanState("s1", { status: "in_work" }));

    await waitFor(() => expect(getActive).toHaveBeenCalledWith("s1"));
    expect(getPlan).not.toHaveBeenCalled(); // RESOLVE mode never calls the by-id read
    await waitFor(() => expect(result.current.state).toBe("in_work"));
    // A control POSTs to the RESOLVED plan's id (p2), tracked from getActivePlan — not the seed.
    act(() => result.current.continueNow());
    await waitFor(() => expect(cont).toHaveBeenCalledWith("p2"));
  });

  it("omnibox RESOLVE mode keeps the seed when the conversation has no active plan", async () => {
    // getActivePlan → null (404) must leave the hook on its seed, not crash or blank the pill.
    vi.spyOn(api, "getActivePlan").mockResolvedValue(null);
    const { result } = renderHook(() =>
      usePlanState("s1", { status: "in_work", body: "# Seed\n- [ ] a" }),
    );
    await waitFor(() => expect(api.getActivePlan).toHaveBeenCalledWith("s1"));
    // The seed body is retained (no active plan folded over it).
    expect(result.current.plan.body).toBe("# Seed\n- [ ] a");
  });

  it("reads Plan complete when every step is checked", async () => {
    const done = "# Guide\n- [x] one\n- [x] two";
    vi.spyOn(api, "getPlan").mockResolvedValue(planOut({ status: "in_work", body: done }));
    const { getByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: done, status: "in_work" },
        })}
      />,
    );
    await waitFor(() =>
      expect(getByText("Plan complete", { selector: ".plan-chip" })).toHaveClass("flag-complete"),
    );
  });

  it("reconciles a stale historical draft card against server truth on mount", async () => {
    // The frozen tool-view payload says not_approved, but the plan has since gone in_work
    // and is working — the mount reconcile must supersede the stale seed (no live Approve).
    vi.spyOn(api, "getPlan").mockResolvedValue(planOut({ status: "in_work", body: PLAN_BODY }));
    const { getByText, queryByRole } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "not_approved" },
        })}
      />,
    );
    await waitFor(() => expect(getByText("Working to plan")).toHaveClass("flag-in_work"));
    // The owner-only Approve is gone — the card no longer shows a stale draft affordance.
    expect(queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("re-reconciles when the seed status changes for the same session", async () => {
    // The composer pill / popover is seeded from the session-list status. Approving in the
    // INLINE card refreshes that list, flipping this hook's seed not_approved→approved — the
    // hook must pull server truth on that change so the pill reflects the approval without a
    // conversation switch (the reported bug).
    const getPlan = vi
      .spyOn(api, "getPlan")
      .mockResolvedValue(planOut({ status: "not_approved", body: PLAN_BODY }));
    const view = (status: string) => (
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status },
        })}
      />
    );
    const { rerender } = render(view("not_approved"));
    await waitFor(() => expect(getPlan).toHaveBeenCalledTimes(1)); // mount reconcile
    getPlan.mockResolvedValue(planOut({ status: "in_work", body: PLAN_BODY }));
    rerender(view("approved")); // the session list flipped the seed
    await waitFor(() => expect(getPlan).toHaveBeenCalledTimes(2)); // pulled fresh truth
  });

  it("Stop cancels the window and parks the countdown", async () => {
    const due = new Date(Date.now() + 45_000).toISOString();
    vi.spyOn(api, "getPlan").mockResolvedValue(
      planOut({ status: "in_work", body: PLAN_BODY, continuation_due_at: due }),
    );
    // Stop returns the plan still in_work but with no pending continuation.
    const stop = vi
      .spyOn(api, "stopPlan")
      .mockResolvedValue(
        planOut({ status: "in_work", body: PLAN_BODY, continuation_due_at: null }),
      );
    const { getByText, getByRole, queryByText } = render(
      <ToolView
        payload={payload({
          view: "plan_card",
          data: { plan_id: "p1", session_id: "s1", body: PLAN_BODY, status: "in_work" },
        })}
      />,
    );
    await waitFor(() => expect(getByText(/continuing in/)).toBeInTheDocument());
    fireEvent.click(getByRole("button", { name: "Stop" }));
    await waitFor(() => expect(stop).toHaveBeenCalledWith("p1"));
    // The countdown is gone and stays gone (the poll is parked, not re-showing next tick).
    await waitFor(() => expect(queryByText(/continuing in/)).not.toBeInTheDocument());
  });

  it("tolerates missing/extra slots without crashing", () => {
    const { container } = render(<ToolView payload={payload({ view: "data_table" })} />);
    expect(container.querySelector("table")).toBeInTheDocument();
    // A list_card with no items renders the empty row, not a crash.
    const empty = render(<ToolView payload={payload({ view: "list_card" })} />);
    expect(empty.getByText("empty")).toBeInTheDocument();
    // An appointment_card with only a view name falls back to a default title and
    // a confirmed status, no crash.
    const bare = render(<ToolView payload={payload({ view: "appointment_card" })} />);
    expect(bare.getByText("Appointment")).toBeInTheDocument();
    expect(bare.getByText("confirmed")).toHaveClass("flag-confirmed");
    // A generated_image with no slots still renders an image (a square frame, a
    // default alt) and defaults to the generate layout, no crash.
    const img = render(<ToolView payload={payload({ view: "generated_image" })} />);
    const el = img.container.querySelector("img") as HTMLImageElement;
    expect(el).toHaveAttribute("alt", "Generated image");
    expect((img.container.querySelector(".tv-genimg-frame") as HTMLElement).style.aspectRatio).toBe(
      "512 / 512",
    );
  });

  it("renders a subagent_synthesis roster with a ran/failed roll-up", () => {
    expect(isKnownView("subagent_synthesis")).toBe(true);
    const { getByText, queryByText } = render(
      <ToolView
        payload={payload({
          view: "subagent_synthesis",
          data: {
            ran: 2,
            failed: 1,
            children: [
              { label: "Pricing", persona: "research", ok: true, summary: "3 tiers" },
              { label: "Security", persona: "research", ok: false, summary: "ERROR: timed out" },
            ],
          },
        })}
      />,
    );
    expect(getByText(/Synthesized from 1 of 2 · 1 failed/)).toBeInTheDocument();
    expect(getByText("Pricing")).toBeInTheDocument();
    // A successful child's summary is collapsed behind its row (no full-comment dump).
    expect(queryByText("3 tiers")).not.toBeInTheDocument();
    fireEvent.click(getByText("Pricing"));
    expect(getByText("3 tiers")).toBeInTheDocument();
    // A failed child auto-expands its error without a tap.
    expect(getByText("ERROR: timed out")).toBeInTheDocument();
  });

  it("lists a builder's desk files on the settled roster, its tag in amber", () => {
    const { getByRole, getByText } = render(
      <ToolView
        payload={payload({
          view: "subagent_synthesis",
          data: {
            ran: 2,
            failed: 0,
            children: [
              {
                label: "Page",
                persona: "builder",
                ok: true,
                summary: "made it",
                desk: ["desk/ebikes.html (version 6, 34 KB)"],
              },
              { label: "Specs", persona: "research", ok: true, summary: "9 bikes", desk: [] },
            ],
          },
        })}
      />,
    );
    const files = getByRole("list", { name: "Page's desk files" });
    expect(files.textContent).toBe("desk/ebikes.html (version 6, 34 KB)");
    expect(getByText("builder").className).toContain("bld");
    expect(getByText("research").className).not.toContain("bld");
  });

  it("renders the partial-synthesis variant when the fan was truncated", () => {
    const { getByText, container } = render(
      <ToolView
        payload={payload({
          view: "subagent_synthesis",
          data: {
            ran: 2,
            failed: 0,
            truncated: true,
            children: [{ label: "Pricing", persona: "research", ok: true, summary: "partial" }],
          },
        })}
      />,
    );
    expect(getByText(/Partial synthesis — research truncated/)).toBeInTheDocument();
    // The fail/truncated frame is signaled by the has-fail class (rose frame via CSS).
    expect(container.querySelector(".tv-syn.has-fail")).not.toBeNull();
  });

  it("deep-links each synthesis row to its sub-agent session when a handler is given", () => {
    const onOpenSession = vi.fn();
    const { getByLabelText, queryByLabelText } = render(
      <ToolView
        onOpenSession={onOpenSession}
        payload={payload({
          view: "subagent_synthesis",
          data: {
            ran: 2,
            failed: 0,
            children: [
              {
                label: "Pricing",
                persona: "research",
                ok: true,
                summary: "x",
                session_id: "sess-k1",
              },
              // No session_id → no link for this row (nothing to open).
              { label: "Security", persona: "research", ok: true, summary: "y" },
            ],
          },
        })}
      />,
    );
    fireEvent.click(getByLabelText("Open Pricing session"));
    expect(onOpenSession).toHaveBeenCalledWith("sess-k1");
    expect(queryByLabelText("Open Security session")).toBeNull();
  });

  it("renders no session links when no onOpenSession handler is provided", () => {
    const { queryByLabelText } = render(
      <ToolView
        payload={payload({
          view: "subagent_synthesis",
          data: {
            ran: 1,
            failed: 0,
            children: [
              {
                label: "Pricing",
                persona: "research",
                ok: true,
                summary: "x",
                session_id: "sess-k1",
              },
            ],
          },
        })}
      />,
    );
    expect(queryByLabelText("Open Pricing session")).toBeNull();
  });

  it("labels a report jerv filed from a research plan, without rounds or a grade", () => {
    const { getByText, queryByText } = render(
      <ToolView
        payload={payload({
          view: "deep_research_report",
          data: {
            question: "Which carry-ons are worth it?",
            complexity: "plan",
            report_md: "The Allpa leads.[^1]",
            web_sources: [{ url: "https://example.com/a", title: "A" }],
            sub_agents: 1,
            rounds: 0,
            children: [],
          },
        })}
      />,
    );
    expect(getByText("research plan")).toBeInTheDocument();
    expect(getByText("1 source")).toBeInTheDocument();
    expect(queryByText("plan")).toBeNull();
    expect(queryByText(/round/)).toBeNull();
  });

  it("renders a deep_research_report with provenance chips, the report body, and a roster", () => {
    expect(isKnownView("deep_research_report")).toBe(true);
    const { getByText, getByLabelText, queryByText, container } = render(
      <ToolView
        payload={payload({
          view: "deep_research_report",
          data: {
            question: "How does HNSW indexing work?",
            complexity: "deep",
            report_md:
              "## Overview\n\nHNSW builds a layered graph [^1].\n\n## Sources\n[^1] HNSW paper",
            web_sources: [{ url: "https://example.com/hnsw", title: "HNSW paper" }],
            sub_agents: 3,
            rounds: 2,
            analyzed: true,
            revised: true,
            coverage_limited: false,
            truncated: false,
            children: [
              { label: "graph structure", persona: "research", ok: true, session_id: "s1" },
            ],
          },
        })}
      />,
    );
    expect(getByText("How does HNSW indexing work?")).toBeInTheDocument();
    expect(getByText("deep")).toBeInTheDocument();
    expect(getByText("2 rounds")).toBeInTheDocument();
    expect(getByText("cross-checked")).toBeInTheDocument();
    expect(getByText("revised")).toBeInTheDocument();
    // Copy + download act on the raw report Markdown.
    expect(getByLabelText("Copy report Markdown")).toBeInTheDocument();
    expect(getByLabelText("Download report as Markdown")).toBeInTheDocument();
    // The report body is collapsed by default — it opens on tap.
    expect(queryByText("Overview")).toBeNull();
    fireEvent.click(getByText("Show report"));
    expect(getByText("Overview")).toBeInTheDocument();
    // The report's [^1] renders as a favicon pill whose box opens the real URL
    // (web_sources[0]) — citations tracked end-to-end, the favicon standard.
    fireEvent.click(container.querySelector(".md-webcite-btn") as HTMLElement);
    const cite = document.querySelector('.md-linkpop a[href="https://example.com/hnsw"]');
    expect(cite).not.toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    // The roster is collapsed until toggled.
    expect(queryByText("graph structure")).toBeNull();
    fireEvent.click(getByText(/1 sub-agent/));
    expect(getByText("graph structure")).toBeInTheDocument();
  });

  it("shows coverage-limited and truncated flags, and deep-links a report roster row", () => {
    const onOpenSession = vi.fn();
    const { getByText, getByLabelText } = render(
      <ToolView
        onOpenSession={onOpenSession}
        payload={payload({
          view: "deep_research_report",
          data: {
            question: "Q",
            complexity: "comparative",
            report_md: "A report.",
            sub_agents: 1,
            rounds: 1,
            revised: false,
            coverage_limited: true,
            truncated: true,
            children: [{ label: "angle one", persona: "research", ok: true, session_id: "s9" }],
          },
        })}
      />,
    );
    expect(getByText("coverage limited")).toBeInTheDocument();
    expect(getByText("truncated")).toBeInTheDocument();
    fireEvent.click(getByText(/1 sub-agent/));
    fireEvent.click(getByLabelText("Open angle one session"));
    expect(onOpenSession).toHaveBeenCalledWith("s9");
  });

  it("puts the drive-mode player on the report, keyed apart from the turn", () => {
    const playSections = vi.fn();
    const data = {
      question: "Q",
      complexity: "deep",
      report_md: "## One\nFirst.\n## Two\nSecond.",
      rounds: 1,
    };
    const { getByRole, queryByRole, rerender } = render(
      <ToolView
        readAloud={{ playing: null, onToggle: vi.fn(), playSections, progress: null }}
        payload={payload({ view: "deep_research_report", data })}
      />,
    );
    fireEvent.click(getByRole("button", { name: /Play brief/ }));
    expect(playSections).toHaveBeenCalledWith("dr-report:Q", ["First.", "Second."], 0);

    // No read-aloud capability → no player at all.
    rerender(<ToolView payload={payload({ view: "deep_research_report", data })} />);
    expect(queryByRole("button", { name: /Play brief/ })).toBeNull();
  });

  it("badges a library-scoped run and reads its corpus children as their base role", () => {
    const { getByText } = render(
      <ToolView
        payload={payload({
          view: "deep_research_report",
          data: {
            question: "What do my videos say about eurorack?",
            complexity: "deep",
            report_md: "A report.",
            sub_agents: 2,
            rounds: 1,
            source_mode: "library",
            children: [
              { label: "oscillators", persona: "research_library", ok: true, session_id: "s1" },
            ],
          },
        })}
      />,
    );
    // The provenance strip badges the library source (the default web run shows none).
    expect(getByText("video library")).toBeInTheDocument();
    // The corpus child reads as its base role in the roster, not "research_library".
    fireEvent.click(getByText(/1 sub-agent/));
    expect(getByText("research")).toBeInTheDocument();
  });

  it("badges a library_first run as mixed sources", () => {
    const { getByText } = render(
      <ToolView
        payload={payload({
          view: "deep_research_report",
          data: {
            question: "Q",
            complexity: "deep",
            report_md: "A report.",
            sub_agents: 2,
            rounds: 2,
            source_mode: "library_first",
            children: [],
          },
        })}
      />,
    );
    expect(getByText("library + web")).toBeInTheDocument();
  });

  it("shows no source badge for a default web run", () => {
    const { queryByText } = render(
      <ToolView
        payload={payload({
          view: "deep_research_report",
          data: {
            question: "Q",
            complexity: "deep",
            report_md: "A report.",
            sub_agents: 1,
            rounds: 1,
            source_mode: "web",
            children: [],
          },
        })}
      />,
    );
    expect(queryByText("video library")).toBeNull();
    expect(queryByText("library + web")).toBeNull();
  });

  it("groups a staged feeding-waves roster by wave, with feed edges and a distinct skip", () => {
    const { getByText, getAllByText } = render(
      <ToolView
        payload={payload({
          view: "subagent_synthesis",
          data: {
            ran: 2,
            failed: 0,
            skipped: 1,
            children: [
              {
                label: "fetch-history",
                persona: "research",
                ok: true,
                summary: "commits",
                wave: 0,
                fed_from: [],
              },
              {
                label: "feature-timeline",
                persona: "review",
                ok: true,
                summary: "table",
                wave: 1,
                fed_from: ["fetch-history"],
              },
              {
                label: "process-audit",
                persona: "review",
                ok: false,
                summary: "(skipped — sub-agent budget spent by earlier waves)",
                skipped: true,
                skip_reason: "sub-agent budget spent by earlier waves",
                wave: 1,
                fed_from: ["fetch-history"],
              },
            ],
          },
        })}
      />,
    );
    // Wave dividers, the second naming its feed source (Direction 1).
    expect(getByText(/Wave 1 · research/)).toBeInTheDocument();
    expect(getByText(/Wave 2 · review — fed by wave 1/)).toBeInTheDocument();
    // The feed edge renders as text on each fed consumer (both wave-2 children).
    expect(getAllByText(/← fed by fetch-history/)).toHaveLength(2);
    // A budget-skip is surfaced distinctly (reason inline) and counted in the roll-up.
    expect(getByText(/skipped — sub-agent budget spent by earlier waves/)).toBeInTheDocument();
    expect(getByText(/1 skipped/)).toBeInTheDocument();
  });

  it("renders a deepest_run view as the backgrounded deep_research timeline card", () => {
    expect(isKnownView("deepest_run")).toBe(true);
    const { getByText, container } = render(
      <ToolView
        payload={payload({
          view: "deepest_run",
          data: {
            round: 3,
            sources: 62,
            coverage: "~70% covered",
            elapsed: "24 min",
            status: "running",
            step: 4,
            label: "Filling 2 gaps",
          },
        })}
      />,
    );
    // The amber deepest identity + the coarse per-round meta line.
    expect(getByText("Deepest research")).toBeInTheDocument();
    expect(getByText(/round 3 · 62 sources · ~70% covered · 24 min/)).toBeInTheDocument();
    // It reuses the deep_research timeline — all eight stages, step 4 active (3 done).
    expect(getByText("Cross-check")).toBeInTheDocument();
    expect(container.querySelectorAll(".fb-drp-step.done")).toHaveLength(3);
    expect(container.querySelectorAll(".fb-drp-step.active")).toHaveLength(1);
    expect(getByText("Filling 2 gaps")).toBeInTheDocument();
  });
});

describe("chart & lab_chart views", () => {
  const chartPayload = payload({
    view: "chart",
    data: {
      domain: "general",
      unit: "lb",
      title: "Body weight",
      y: { min: 170, max: 200, ticks: [175, 185, 195] },
      series: [
        {
          label: "weight",
          points: [
            { x: Date.UTC(2025, 0, 1), y: 190, note: "note:1" },
            { x: Date.UTC(2025, 5, 1), y: 185, note: "note:2" },
            { x: Date.UTC(2026, 0, 1), y: 182, note: "note:3" },
          ],
        },
      ],
    },
  });
  const labPayload = payload({
    view: "lab_chart",
    data: {
      domain: "health",
      unit: "x10^9/L",
      title: "Platelet count",
      y: { min: 80, max: 300, ticks: [100, 200, 300] },
      ref: { lo: 150, hi: 400, label: "reference 150-400" },
      series: [
        {
          label: "platelets",
          points: [
            { x: Date.UTC(2025, 0, 1), y: 210, flag: "normal", note: "note:a" },
            { x: Date.UTC(2025, 3, 1), y: 96, flag: "critical", note: "note:b" },
            { x: Date.UTC(2025, 6, 1), y: 180, flag: "normal", note: "note:c" },
          ],
        },
      ],
    },
  });

  it("registers both chart view names", () => {
    expect(isKnownView("chart")).toBe(true);
    expect(isKnownView("lab_chart")).toBe(true);
  });

  it("renders a generic chart headline + a Stats tab, no reference band", () => {
    const { container } = render(<ToolView payload={chartPayload} />);
    expect(container.querySelector(".tv-cc-now")?.textContent).toBe("182");
    // generic charts have no reference band and no Range tab
    expect(container.querySelector(".tv-plot-band")).toBeNull();
    expect(screen.queryByRole("tab", { name: "Range" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Stats" }));
    expect(screen.getByText("average")).toBeInTheDocument();
  });

  it("renders a lab_chart with a reference band, a toned critical point, and a Range tab", () => {
    const { container } = render(<ToolView payload={labPayload} />);
    expect(container.querySelector(".tv-plot-band")).toBeInTheDocument();
    expect(container.querySelector(".tv-plot-pt.critical")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Range" }));
    expect(container.querySelector(".tv-cc-gauge-track")).toBeInTheDocument();
    expect(container.querySelector(".tv-cc-gauge-mark.critical")).toBeInTheDocument();
  });

  it("scrubs with the keyboard, updating the pinned readout", () => {
    const { container } = render(<ToolView payload={labPayload} />);
    const plot = container.querySelector(".tv-plot-wrap");
    expect(plot).not.toBeNull();
    // readout starts on the last draw (180); ArrowLeft steps back to the critical low (96)
    if (plot) fireEvent.keyDown(plot, { key: "ArrowLeft" });
    expect(container.querySelector(".tv-cc-rv")?.textContent).toContain("96");
  });

  it("keeps the marked point and the readout on the same draw across a tab switch", () => {
    const { container } = render(<ToolView payload={labPayload} />);
    const plot = container.querySelector(".tv-plot-wrap");
    if (plot) fireEvent.keyDown(plot, { key: "ArrowLeft" });
    expect(container.querySelector(".tv-cc-rv")?.textContent).toContain("96");
    // Away to Table and back: the chart mounts again, and must mark the 96 the readout names.
    fireEvent.click(screen.getByRole("tab", { name: "Table" }));
    fireEvent.click(screen.getByRole("tab", { name: "Trend" }));
    expect(container.querySelector(".tv-cc-rv")?.textContent).toContain("96");
    const marked = [...container.querySelectorAll(".tv-plot-pt")].findIndex((c) =>
      c.classList.contains("sel"),
    );
    expect(marked).toBe(1);
  });

  it("starts the readout and the marker on the newest point together when the points change", () => {
    const { container, rerender } = render(<ToolView payload={labPayload} />);
    const plot = container.querySelector(".tv-plot-wrap");
    if (plot) fireEvent.keyDown(plot, { key: "ArrowLeft" });
    expect(container.querySelector(".tv-cc-rv")?.textContent).toContain("96");
    const marked = () =>
      [...container.querySelectorAll(".tv-plot-pt")].findIndex((c) => c.classList.contains("sel"));
    // The same points read again (a transcript refresh) leave the held draw alone.
    rerender(<ToolView payload={{ ...labPayload, data: structuredClone(labPayload.data) }} />);
    expect(container.querySelector(".tv-cc-rv")?.textContent).toContain("96");
    expect(marked()).toBe(1);
    // A new draw: both move to it.
    const data = structuredClone(labPayload.data) as { series: { points: object[] }[] };
    data.series[0]?.points.push({ x: Date.UTC(2025, 9, 1), y: 205, flag: "normal" });
    rerender(<ToolView payload={{ ...labPayload, data }} />);
    expect(container.querySelector(".tv-cc-rv")?.textContent).toContain("205");
    expect(marked()).toBe(3);
  });

  it("zooms on wheel and reveals the reset control", () => {
    const { container } = render(<ToolView payload={chartPayload} />);
    expect(container.querySelector(".tv-plot-reset")).toBeNull();
    const plot = container.querySelector(".tv-plot-wrap");
    if (plot) fireEvent.wheel(plot, { deltaY: -300 });
    expect(container.querySelector(".tv-plot-reset")).toBeInTheDocument();
  });

  it("shows the Table tab rows with per-draw citations", () => {
    render(<ToolView payload={labPayload} />);
    fireEvent.click(screen.getByRole("tab", { name: "Table" }));
    expect(screen.getByText("note:b")).toBeInTheDocument();
  });

  it("renders a calm empty state when the series has no points", () => {
    render(<ToolView payload={payload({ view: "chart", data: { series: [{ points: [] }] } })} />);
    expect(screen.getByText(/No data to plot/)).toBeInTheDocument();
  });

  it("keeps a positive y-scale for a flat all-equal integer series (no NaN)", () => {
    // Regression: readYScale used to yield min===max -> divide-by-zero -> NaN coords.
    const { container } = render(
      <ToolView
        payload={payload({
          view: "chart",
          data: {
            domain: "general",
            unit: "kg",
            series: [
              {
                points: [
                  { x: Date.UTC(2025, 0, 1), y: 5 },
                  { x: Date.UTC(2025, 1, 1), y: 5 },
                ],
              },
            ],
          },
        })}
      />,
    );
    const line = container.querySelector(".tv-plot-line");
    expect(line).toBeInTheDocument();
    expect(line?.getAttribute("d") ?? "").not.toContain("NaN");
  });

  it("draws an area fill when the chart kind is area", () => {
    const { container } = render(
      <ToolView
        payload={payload({
          view: "chart",
          data: {
            domain: "general",
            unit: "mi",
            kind: "area",
            series: [
              {
                points: [
                  { x: Date.UTC(2025, 0, 1), y: 3 },
                  { x: Date.UTC(2025, 1, 1), y: 8 },
                ],
              },
            ],
          },
        })}
      />,
    );
    const area = container.querySelector(".tv-plot-area");
    expect(area).toBeInTheDocument();
    expect(area?.getAttribute("d") ?? "").toMatch(/Z$/);
  });

  const multiChart = payload({
    view: "chart",
    data: {
      domain: "general",
      unit: "launches",
      title: "SpaceX launches",
      kind: "line",
      y: { min: 0, max: 15, ticks: [0, 5, 10, 15] },
      series: [
        {
          label: "Falcon 9",
          key: 0,
          points: [
            { x: Date.UTC(2025, 7, 1), y: 12 },
            { x: Date.UTC(2025, 8, 1), y: 10 },
          ],
        },
        {
          label: "Starship",
          key: 1,
          points: [
            { x: Date.UTC(2025, 7, 1), y: 1 },
            { x: Date.UTC(2025, 8, 1), y: 0 },
          ],
        },
      ],
    },
  });

  it("renders a multi-series chart: a legend + one line per series", () => {
    const { container } = render(<ToolView payload={multiChart} />);
    const legend = container.querySelector(".tv-bar-legend");
    expect(legend).toBeInTheDocument();
    expect(legend?.textContent).toContain("Falcon 9");
    expect(legend?.textContent).toContain("Starship");
    // primary line (s0) + one extra line (s1)
    expect(container.querySelectorAll(".tv-plot-line").length).toBe(2);
    expect(container.querySelector(".tv-plot-line.s1")).toBeInTheDocument();
  });

  it("multi-series scrub reads every line at the selected date", () => {
    const { container } = render(<ToolView payload={multiChart} />);
    const plot = container.querySelector(".tv-plot-wrap");
    // starts on the last date (Sep): Falcon 9 = 10, Starship = 0
    const rv = container.querySelector(".tv-bar-readout .tv-cc-rv")?.textContent ?? "";
    expect(rv).toContain("10");
    expect(rv).toContain("Falcon 9");
    if (plot) fireEvent.keyDown(plot, { key: "ArrowLeft" }); // step to Aug: Falcon 9 = 12
    expect(container.querySelector(".tv-bar-readout .tv-cc-rv")?.textContent ?? "").toContain("12");
  });

  it("multi-series Table has a column per line and Stats a tile per line", () => {
    render(<ToolView payload={multiChart} />);
    fireEvent.click(screen.getByRole("tab", { name: "Table" }));
    // two dates × two series columns; the Aug Falcon 9 value shows
    expect(screen.getAllByText("Falcon 9").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("tab", { name: "Stats" }));
    expect(screen.queryByRole("tab", { name: "Range" })).toBeNull(); // multi has no ref band
  });
});

describe("bar_chart view", () => {
  const singlePayload = payload({
    view: "bar_chart",
    data: {
      title: "Notes captured",
      unit: "notes",
      domain: "general",
      categories: [{ label: "Jan" }, { label: "Feb" }, { label: "Mar" }],
      series: [{ name: "Notes", key: 0, values: [18, 24, 31] }],
    },
  });
  const multiPayload = payload({
    view: "bar_chart",
    data: {
      title: "Notes by domain",
      unit: "notes",
      domain: "general",
      stacked: true,
      categories: [{ label: "Mar", note: "q:dm0" }, { label: "Apr" }],
      series: [
        { name: "General", key: 0, values: [19, 12] },
        { name: "Health", key: 1, values: [6, 14] },
      ],
    },
  });

  it("registers the bar_chart view name", () => {
    expect(isKnownView("bar_chart")).toBe(true);
  });

  it("renders the total headline and one bar per category, no legend for one series", () => {
    const { container } = render(<ToolView payload={singlePayload} />);
    expect(container.querySelector(".tv-cc-now")?.textContent).toBe("73"); // 18+24+31
    expect(container.querySelectorAll("rect.tv-bar").length).toBe(3);
    expect(container.querySelector(".tv-bar-legend")).toBeNull();
  });

  it("selects a category on tap and reads its value + share", () => {
    const { container } = render(<ToolView payload={singlePayload} />);
    const bands = container.querySelectorAll(".tv-bar-cat");
    fireEvent.pointerDown(bands[2] as Element); // Mar = 31
    const rv = container.querySelector(".tv-bar-readout .tv-cc-rv")?.textContent ?? "";
    expect(rv).toContain("31");
    expect(rv).toContain("42%"); // 31 / 73
  });

  it("shows a legend and the grouped/stacked toggle for a multi-series chart", () => {
    render(<ToolView payload={multiPayload} />);
    expect(screen.getByText("General")).toBeInTheDocument();
    const grouped = screen.getByRole("button", { name: "Grouped" });
    expect(grouped.getAttribute("aria-pressed")).toBe("false"); // defaults to stacked
    fireEvent.click(grouped);
    expect(grouped.getAttribute("aria-pressed")).toBe("true");
  });

  it("shows the Table tab with per-series columns, a total, and the category citation", () => {
    render(<ToolView payload={multiPayload} />);
    fireEvent.click(screen.getByRole("tab", { name: "Table" }));
    expect(screen.getByText("q:dm0")).toBeInTheDocument(); // note pointer, not copied data
    expect(screen.getByText("25")).toBeInTheDocument(); // Mar total 19+6
  });

  it("summarizes biggest/smallest/top-series in the Stats tab", () => {
    render(<ToolView payload={multiPayload} />);
    fireEvent.click(screen.getByRole("tab", { name: "Stats" }));
    expect(screen.getByText("Top series")).toBeInTheDocument();
    expect(screen.getByText("Peak share")).toBeInTheDocument();
  });

  it("renders a calm empty state when there are no categories", () => {
    render(<ToolView payload={payload({ view: "bar_chart", data: { series: [] } })} />);
    expect(screen.getByText(/No data to plot/)).toBeInTheDocument();
  });
});

describe("step_images", () => {
  it("is a step view, so the pictures an agent fetched for itself never reach the bubble", () => {
    expect(STEP_VIEWS.has("step_images")).toBe(true);
    expect(isKnownView("step_images")).toBe(true);
  });

  it("renders each picture from its id, with the caption", () => {
    const view = render(
      <ToolView
        payload={{
          view: "step_images",
          surface: "inline",
          refs: [],
          data: {
            caption: "JStream video on Studio PC",
            images: [{ image_id: "j1", width: 1280, height: 720 }, { nope: 1 }],
          },
        }}
      />,
    );
    const imgs = view.getAllByRole("img");
    expect(imgs).toHaveLength(1);
    expect(imgs[0]?.getAttribute("src")).toContain("j1");
    expect(view.getByText("JStream video on Studio PC")).toBeInTheDocument();
  });

  it("opens a picture in the app's lightbox, never a new tab the api would refuse", () => {
    const view = render(
      <ToolView
        payload={{
          view: "step_images",
          surface: "inline",
          refs: [],
          data: { caption: "Desk PC · screenshot", images: [{ image_id: "j1" }] },
        }}
      />,
    );
    expect(view.container.querySelector("a[target=_blank]")).toBeNull();
    fireEvent.click(view.getByRole("button", { name: "Open Desk PC · screenshot" }));
    expect(screen.getByRole("button", { name: "Close image" })).toBeInTheDocument();
  });

  it("renders nothing without a picture", () => {
    const view = render(
      <ToolView payload={{ view: "step_images", surface: "inline", refs: [], data: {} }} />,
    );
    expect(view.queryByRole("img")).toBeNull();
  });
});
