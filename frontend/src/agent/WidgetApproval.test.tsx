import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type WidgetState, api } from "../api/client";
import { CoderAskContext } from "./CoderAskCard";

import type { ViewPayload } from "./types";
import { ToolView } from "./views/registry";

const FEED = "https://api.adsb.lol/v2/point/34.6/-120.6/30";
const LAUNCH = "https://spaceflightnow.com/launch-schedule/";
const DIGEST = "a".repeat(64);

const view = (data: Record<string, unknown>): ViewPayload =>
  ({ view: "widget_approval", surface: "inline", refs: [], data }) as unknown as ViewPayload;

const base = {
  session_id: "s1",
  widget_id: "w1",
  name: "airspace-sweep",
  change: "sources",
  sources: [
    { name: "near.json", url: FEED, added: false },
    { name: "launch.html", url: LAUNCH, added: true },
  ],
  digest: DIGEST,
  reason: "not_owner",
};

function state(over: Partial<WidgetState> = {}): WidgetState {
  return {
    id: "w1",
    name: "airspace-sweep",
    approved: true,
    waiting: true,
    sources: [
      { name: "near.json", url: FEED },
      { name: "launch.html", url: LAUNCH },
    ],
    digest: DIGEST,
    ...over,
  };
}

afterEach(() => vi.restoreAllMocks());

describe("widget_approval card", () => {
  it("lists every address, marks the new one, and Allow sends the card's digest", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    const allow = vi
      .spyOn(api, "approveWidget")
      .mockResolvedValue(state({ waiting: false, approved: true }));
    render(<ToolView payload={view(base)} />);
    expect(screen.getByText("Let this widget fetch?")).toBeTruthy();
    expect(screen.getByText("Needs you")).toBeTruthy();
    expect(screen.getByText(/Dave wants to add a source to/)).toBeTruthy();
    expect(screen.getByText("api.adsb.lol/v2/point/34.6/-120.6/30")).toBeTruthy();
    const added = screen.getByText(/spaceflightnow\.com\/launch-schedule\//);
    expect(added.closest("li")?.className).toBe("added");
    expect(screen.getByText(/Asked from a run you didn’t start/)).toBeTruthy();
    expect(screen.getByText("adds the new address")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Allow/ }));
    await waitFor(() => expect(screen.getByText("Allowed")).toBeTruthy());
    expect(allow).toHaveBeenCalledWith("s1", "w1", DIGEST);
  });

  it("says a {now} in an address is the run's time", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    const cam = "https://preview.resortcams.com/thumbnail?streamname=beechbase.stream&_={now}";
    const sources = [{ name: "cam.jpg", url: cam, added: true }];
    render(<ToolView payload={view({ ...base, sources })} />);
    expect(screen.getByText(/is the time of each run/)).toBeTruthy();
  });

  it("shows what each address answered on the save's try", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    const tried = {
      ...base,
      sources: [
        {
          name: "near.json",
          url: FEED,
          added: false,
          tried: { status: 200, content_type: "JSON", bytes: 3400 },
        },
        {
          name: "launch.html",
          url: LAUNCH,
          added: true,
          tried: { status: null, content_type: "other", bytes: 0 },
        },
      ],
    };
    render(<ToolView payload={view(tried)} />);
    expect(screen.getByText("Tried: answered 200, JSON, 3 kB")).toBeTruthy();
    // An empty body reads as empty, not rounded up to a kilobyte.
    expect(screen.getByText("Tried: answered ?, other, 0 B")).toBeTruthy();
  });

  it("Don't on a new widget folds to Not allowed", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state({ approved: false }));
    const decline = vi.spyOn(api, "declineWidget").mockResolvedValue({ state: "declined" });
    render(
      <ToolView
        payload={view({
          ...base,
          change: "new",
          reason: "outside",
          sources: [{ name: "near.json", url: FEED, added: false }],
        })}
      />,
    );
    expect(screen.getByText(/Dave wants a widget named/)).toBeTruthy();
    // Named as the owner reads it: its slug prettified when it has no title.
    expect(screen.getByText("Airspace sweep")).toBeTruthy();
    expect(screen.getByText(/read outside text/)).toBeTruthy();
    expect(screen.queryByText("adds the new address")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Don’t" }));
    await waitFor(() => expect(screen.getByText("Not allowed")).toBeTruthy());
    expect(decline).toHaveBeenCalledWith("s1", "w1", DIGEST);
  });

  it("Don't on an approved widget keeps it as it was", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    vi.spyOn(api, "declineWidget").mockResolvedValue({ state: "kept" });
    render(<ToolView payload={view(base)} />);
    fireEvent.click(screen.getByRole("button", { name: "Don’t" }));
    await waitFor(() => expect(screen.getByText("Kept as it was")).toBeTruthy());
  });

  it("reads where the ask stands on a reload", async () => {
    vi.spyOn(api, "widget").mockResolvedValueOnce(state({ digest: "b".repeat(64) }));
    const { unmount } = render(<ToolView payload={view(base)} />);
    await waitFor(() => expect(screen.getByText("Replaced")).toBeTruthy());
    unmount();
    vi.spyOn(api, "widget").mockRejectedValueOnce(new ApiError(404, "no such widget"));
    render(<ToolView payload={view(base)} />);
    await waitFor(() => expect(screen.getByText("Not allowed")).toBeTruthy());
  });

  it("says why an answer failed and shows the box's state", async () => {
    vi.spyOn(api, "widget")
      .mockResolvedValueOnce(state())
      .mockResolvedValueOnce(state({ digest: "c".repeat(64) }));
    vi.spyOn(api, "approveWidget").mockRejectedValue(
      new ApiError(409, "These addresses changed since this card. Answer the newer one."),
    );
    render(<ToolView payload={view(base)} />);
    fireEvent.click(screen.getByRole("button", { name: /Allow/ }));
    await waitFor(() => expect(screen.getByText("Replaced")).toBeTruthy());
  });

  it("renders nothing for a payload without its ids", () => {
    const { container } = render(<ToolView payload={view({ name: "x" })} />);
    expect(container.querySelector(".wg-ask")).toBeNull();
  });
});

describe("widget_approval card, controls (W2)", () => {
  it("shows each slot with what may fill it and every control word for word", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    render(
      <ToolView
        payload={view({
          ...base,
          change: "controls",
          sources: [
            {
              name: "near.json",
              url: "https://api.adsb.lol/v2/point/1/2/{radius}?show={show}",
              added: false,
              slots: [
                { name: "radius", kind: "number", min: 10, max: 60, step: 5, unit: "nm" },
                { name: "show", kind: "choice", options: ["all", "low"] },
              ],
            },
          ],
          controls: [
            {
              type: "number",
              name: "radius",
              label: "Radius",
              min: 10,
              max: 60,
              step: 5,
              unit: "nm",
              default: 30,
            },
            {
              type: "choice",
              name: "show",
              label: "Show",
              options: ["all", "low"],
              default: "all",
            },
            { type: "toggle", name: "labels", label: "Labels", default: true },
            { type: "text", name: "note", label: "Note", default: "low only" },
            { type: "button", label: "Zoom in", action: "zoom-in" },
            { type: "ask", label: "Ask Dave", message: "What is inside {radius} nm?" },
          ],
        })}
      />,
    );
    expect(screen.getByText(/Dave wants to change the controls of/)).toBeTruthy();
    expect(screen.getByText("{radius} is your pick: 10 to 60 nm, steps of 5")).toBeTruthy();
    expect(screen.getByText("{show} is your pick: all, low")).toBeTruthy();
    const list = screen.getByRole("list", { name: "Controls on its card" });
    expect(list.textContent).toContain("Radius · a number 10 to 60 nm, starts at 30");
    expect(list.textContent).toContain("Show · one of all, low, starts at all");
    expect(list.textContent).toContain("Labels · on or off, starts on");
    expect(list.textContent).toContain(
      "Note · short text for the code and the Ask Dave message, starts as low only",
    );
    expect(list.textContent).toContain("Zoom in · a button that reruns it");
    expect(screen.getByText("What is inside {radius} nm?")).toBeTruthy();
  });
});

describe("widget_approval card, the pad", () => {
  it("names turning the pad on as its own change", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    render(<ToolView payload={view({ ...base, change: "pad", pad: true })} />);
    expect(screen.getByText(/Dave wants to let this chat’s pad files into/)).toBeTruthy();
    expect(screen.getByText("Each run also reads and saves this chat’s pad.")).toBeTruthy();
  });
});

describe("widget_approval card, the chat's files", () => {
  it("lists each file a run would read and names a change to them", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    render(
      <ToolView
        payload={view({
          ...base,
          change: "files",
          files: [
            {
              name: "att-aaaaaaaa-iss-tle.txt",
              filename: "iss tle.txt",
              attachment_id: "aaaaaaaa-1111-4000-8000-000000000001",
              size: 1200,
            },
            {
              name: "coast.json",
              filename: "coast.json",
              attachment_id: "bbbbbbbb-1111-4000-8000-000000000002",
              size: 1_500_000,
            },
          ],
        })}
      />,
    );
    expect(
      screen.getByText(/Dave wants to change which of this chat’s files go into/),
    ).toBeTruthy();
    const list = screen.getByRole("list", { name: "Files it will read" });
    expect(list.textContent).toContain(
      "iss tle.txtatt:aaaaaaaa · 1 KB · as att-aaaaaaaa-iss-tle.txt",
    );
    // Two lookalike names still differ by id and size; one opened by its own name says no "as".
    expect(list.textContent).toContain("coast.jsonatt:bbbbbbbb · 1.5 MB");
    expect(list.textContent).not.toContain("as coast.json");
  });
});

describe("widget_approval card, the alert words (W3)", () => {
  it("shows a watch's push line word for word and names a change to it", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    render(
      <ToolView
        payload={view({ ...base, change: "alert", alert_template: "{tail} {dist_nm} nm out" })}
      />,
    );
    expect(screen.getByText(/Dave wants to change what a watch’s push says for/)).toBeTruthy();
    expect(screen.getByText("{tail} {dist_nm} nm out")).toBeTruthy();
  });
});

describe("widget_approval card, a watched widget's code and hold (W3)", () => {
  it("names a code change as deciding its pushes and wakes", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    render(<ToolView payload={view({ ...base, change: "code" })} />);
    expect(screen.getByText(/change the code of a watched widget/)).toBeTruthy();
  });

  it("names a hold change with its runs", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    render(<ToolView payload={view({ ...base, change: "hold", alert_hold: 3 })} />);
    expect(screen.getByText(/alert to last 3 runs in a/)).toBeTruthy();
  });

  it("sends the owner's reply on the chat's last turn so Dave carries on", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    vi.spyOn(api, "approveWidget").mockResolvedValue(state({ waiting: false, approved: true }));
    const send = vi.fn();
    render(
      <CoderAskContext.Provider value={{ live: true, answer: undefined, send }}>
        <ToolView payload={view(base)} />
      </CoderAskContext.Provider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Allow/ }));
    await waitFor(() =>
      expect(send).toHaveBeenCalledWith(expect.stringMatching(/^I allowed .+\. Run it\.$/)),
    );
  });

  it("says Don't in the owner's words, by what it did", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    vi.spyOn(api, "declineWidget").mockResolvedValue({ state: "kept" });
    const send = vi.fn();
    render(
      <CoderAskContext.Provider value={{ live: true, answer: undefined, send }}>
        <ToolView payload={view(base)} />
      </CoderAskContext.Provider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Don’t/ }));
    await waitFor(() =>
      expect(send).toHaveBeenCalledWith(
        expect.stringMatching(/^Don’t change .+\. Keep what it fetched before\.$/),
      ),
    );
  });

  it("sends nothing from an older turn, or where nothing can send", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    const allow = vi
      .spyOn(api, "approveWidget")
      .mockResolvedValue(state({ waiting: false, approved: true }));
    const send = vi.fn();
    render(
      <CoderAskContext.Provider value={{ live: false, answer: undefined, send }}>
        <ToolView payload={view(base)} />
      </CoderAskContext.Provider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Allow/ }));
    await waitFor(() => expect(screen.getByText("Allowed")).toBeTruthy());
    expect(allow).toHaveBeenCalled();
    expect(send).not.toHaveBeenCalled();
  });

  it("starts the turn as the card's answer, naming the widget by its slug", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    vi.spyOn(api, "approveWidget").mockResolvedValue(state({ waiting: false, approved: true }));
    const send = vi.fn();
    const sendCard = vi.fn();
    render(
      <CoderAskContext.Provider value={{ live: true, answer: undefined, send, sendCard }}>
        <ToolView payload={view(base)} />
      </CoderAskContext.Provider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Allow/ }));
    await waitFor(() =>
      expect(sendCard).toHaveBeenCalledWith("I allowed the widget airspace-sweep. Run it.", {
        kind: "widget_allow",
        name: "airspace-sweep",
      }),
    );
    expect(send).not.toHaveBeenCalled();
  });
});

describe("widget_approval card, the research helper (W2)", () => {
  const research = {
    name: "outlook.json",
    brief: "Today's top stories about NVDA",
    queries: ["NVDA stock news today"],
    fields: [
      { key: "headline", type: "string", max: 100 },
      { key: "stance", type: "enum", values: ["up", "down", "mixed"] },
      { key: "outlook", type: "text", max: 4000 },
    ],
    rows: 5,
    max_age_h: 24,
    mode: "agent",
    steps: 10,
    minutes: 6,
  };

  it("shows the helper's brief, searches, rows and limits word for word", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    render(<ToolView payload={view({ ...base, change: "research", research })} />);
    expect(
      screen.getByText(/Dave wants to change what the research helper looks for/),
    ).toBeTruthy();
    expect(screen.getByText("Today's top stories about NVDA")).toBeTruthy();
    expect(screen.getByText("NVDA stock news today")).toBeTruthy();
    expect(screen.getByText(/10 steps and 6 minutes at most/)).toBeTruthy();
    expect(screen.getByText(/up to 5 rows in outlook\.json/)).toBeTruthy();
    expect(screen.getByText("headline: text, 100 characters at most")).toBeTruthy();
    expect(screen.getByText("stance: one of up, down, mixed")).toBeTruthy();
    expect(screen.getByText("outlook: a write-up, 4,000 characters at most")).toBeTruthy();
  });

  it("names removing the helper as its own change", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    render(<ToolView payload={view({ ...base, change: "research", research: null })} />);
    expect(screen.getByText(/Dave wants to remove the research helper from/)).toBeTruthy();
    expect(screen.queryByLabelText("Its research helper")).toBeNull();
  });

  it("says a helper goes away even when the headline is another change", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    render(<ToolView payload={view({ ...base, research: null, research_change: "removed" })} />);
    expect(screen.getByText(/Dave wants to add a source to/)).toBeTruthy();
    expect(screen.getByText("It also removes the widget’s research helper.")).toBeTruthy();
  });
});

describe("widget_approval card, a fixed helper (W3)", () => {
  it("says no model picks a search and the queries leave the box word for word", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    const research = {
      name: "flu.json",
      brief: "Today's flu news for the county",
      queries: ["flu cases county"],
      fields: [{ key: "headline", type: "string", max: 100 }],
      rows: 3,
      max_age_h: 24,
      mode: "fixed",
      steps: 10,
      minutes: 6,
    };
    render(<ToolView payload={view({ ...base, change: "research", research })} />);
    expect(screen.getByText(/No model picks a search/)).toBeTruthy();
    expect(screen.getByText(/These searches leave the box, word for word/)).toBeTruthy();
    expect(screen.getByText("flu cases county")).toBeTruthy();
    expect(screen.queryByText(/10 steps/)).toBeNull();
  });

  it("says why a firewalled widget's searches wait even on the owner's own turn", async () => {
    vi.spyOn(api, "widget").mockResolvedValue(state());
    render(<ToolView payload={view({ ...base, reason: "firewalled" })} />);
    expect(screen.getByText(/so they always wait for you/)).toBeTruthy();
  });
});
