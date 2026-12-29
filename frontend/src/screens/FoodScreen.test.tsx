import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { ApiError, api } from "../api/client";
import { queueCancel, queuedCancels } from "../food/cancelQueue";
import { localDate } from "../food/format";
import { foodDay, item, lunch } from "../food/testMeals";
import type { Meal } from "../food/types";
import { encodeJpeg } from "../photoEncode";
import { FoodScreen, POLL_GIVE_UP_MS, POLL_MS, guessLabel } from "./FoodScreen";

// Only the cameras that snap their frame encode through it; each such test holds it open.
vi.mock("../photoEncode", () => ({ encodeJpeg: vi.fn(), thumbnail: vi.fn(() => "data:thumb") }));

const at = (h: number, m: number) => new Date(new Date().setHours(h, m, 0, 0)).toISOString();

function breakfast(): Meal {
  return lunch({
    id: "m-breakfast",
    eaten_at: at(7, 40),
    meal_label: "breakfast",
    kcal: 610,
    protein_g: 42,
    items: [
      item({ id: "b1", name: "Steak", position: 0, kcal: 330 }),
      item({ id: "b2", name: "Eggs", position: 1, kcal: 200 }),
      item({ id: "b3", name: "Greens", position: 2, kcal: 80 }),
    ],
  });
}

function today() {
  return foodDay({
    date: localDate(),
    meals: [
      breakfast(),
      lunch({ id: "m-est", status: "estimating", items: [], kcal: null, protein_g: null }),
    ],
    weight: {
      id: "w1",
      note_id: "nw",
      measured_at: at(6, 55),
      value: 183.4,
      unit: "lb",
    },
    weight_avg7: 183.6,
    kcal_avg28: 2230,
    last_weight: { id: "w1", note_id: "nw", measured_at: at(6, 55), value: 183.4, unit: "lb" },
  });
}

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => "blob:meal");
  URL.revokeObjectURL = vi.fn();
  localStorage.clear();
  // The tab lives in the address, which one test would otherwise hand the next.
  window.history.replaceState(null, "", "/");
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

/** A shot or a picked picture waits in the composer; this sends it as it stands. */
async function send() {
  const composer = await screen.findByRole("dialog", { name: "Log a meal" });
  await waitFor(() =>
    expect(within(composer).getByRole("button", { name: "Count calories" })).toBeEnabled(),
  );
  fireEvent.click(within(composer).getByRole("button", { name: "Count calories" }));
}

/** The way to the page's own camera now: Add, then the composer's Camera. */
async function composerCamera() {
  fireEvent.click(screen.getByRole("button", { name: "Add a meal" }));
  const composer = await screen.findByRole("dialog", { name: "Log a meal" });
  fireEvent.click(within(composer).getByRole("button", { name: "Camera" }));
}

describe("FoodScreen", () => {
  it("renders Today from the day's read", async () => {
    const day = vi.spyOn(api, "foodDay").mockResolvedValue(today());
    vi.spyOn(api, "foodMeal").mockResolvedValue(lunch({ id: "m-est", status: "estimating" }));
    render(<FoodScreen onClose={() => {}} />);

    const energy = await screen.findByRole("region", { name: "Energy today" });
    // The middle and the Eaten figure: with no burn there is no difference to show.
    await waitFor(() => expect(within(energy).getAllByText("610")).toHaveLength(2));
    expect(day).toHaveBeenCalledWith(localDate(), expect.any(Number));
    expect(screen.getByText("Today", { selector: ".screen-title" })).toBeInTheDocument();
    // With no burn sent, the middle is what was eaten, and burned says it isn't in.
    expect(within(energy).getByText("not sent from Health Connect")).toBeInTheDocument();
    expect(within(energy).queryByText("42 g protein")).toBeNull();
    const meals = screen.getByRole("region", { name: "Meals" });
    expect(within(meals).getByText("1 entry · 1 estimating · 610 kcal")).toBeInTheDocument();
    expect(screen.getByText("183.4")).toBeInTheDocument();
    expect(screen.getByText("7-day avg 183.6 · −0.2")).toBeInTheDocument();
    expect(within(meals).getByText("Steak, eggs, greens")).toBeInTheDocument();
    expect(within(meals).getByText("42 g protein")).toBeInTheDocument();
    expect(within(meals).getByText("Breakfast")).toBeInTheDocument();
    // The slot heading's range (one meal) and the entry's own time.
    expect(within(meals).getAllByText("7:40 AM")).toHaveLength(2);
    expect(screen.getByText("Estimating…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next day" })).toBeDisabled();
  });

  it("shows calories burned under Eaten, and nothing of Health Connect in a plain browser", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue({ ...today(), burned_kcal: 1430 });
    vi.spyOn(api, "foodMeal").mockResolvedValue(lunch({ id: "m-est", status: "estimating" }));
    const put = vi.spyOn(api, "foodPutBurned");
    render(<FoodScreen onClose={() => {}} />);
    const energy = await screen.findByRole("region", { name: "Energy today" });
    expect(await within(energy).findByText("1,430")).toBeInTheDocument();
    expect(within(energy).getByText("Health Connect · live")).toBeInTheDocument();
    // 1,430 burned against 610 eaten.
    expect(within(energy).getByText("820")).toBeInTheDocument();
    expect(within(energy).getByText("more burned than eaten so far")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Health Connect" })).toBeNull();
    expect(put).not.toHaveBeenCalled();
  });

  it("opens the day since midnight from the energy card", async () => {
    // Late afternoon on the local clock: the sheet only draws what has been eaten by now, so a
    // run just after midnight saw none of the day's meals.
    const now = new Date();
    now.setHours(17, 0, 0, 0);
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ["Date"] });
    vi.setSystemTime(now);
    onTestFinished(() => {
      vi.useRealTimers();
    });
    vi.spyOn(api, "foodDay").mockResolvedValue({ ...today(), burned_kcal: 1430 });
    vi.spyOn(api, "foodMeal").mockResolvedValue(lunch({ id: "m-est", status: "estimating" }));
    render(<FoodScreen onClose={() => {}} />);
    const energy = await screen.findByRole("region", { name: "Energy today" });
    fireEvent.click(within(energy).getByRole("button", { name: "See the day" }));
    const sheet = await screen.findByRole("dialog");
    expect(
      within(sheet).getByRole("img", {
        name: /^Since midnight: eaten 610 kcal, burned 1,430 kcal$/,
      }),
    ).toBeInTheDocument();
    expect(within(sheet).getByText(/not when you burned it/)).toBeInTheDocument();
  });

  it("offers Health Connect once on a phone that hasn't granted it, and syncs after", async () => {
    const days = [{ date: localDate(), kcal: 1200 }];
    const call = vi.fn(async (name: string) => {
      if (name === "health.status") return { ok: true, available: "ready", granted: false };
      if (name === "health.request") return { ok: true, granted: true };
      return { ok: true, days };
    });
    window.__jbrainNative = { version: 1, capabilities: () => ["health.v1"], call };
    try {
      const read = vi
        .spyOn(api, "foodDay")
        .mockResolvedValueOnce(foodDay({ date: localDate() }))
        .mockResolvedValue(foodDay({ date: localDate(), burned_kcal: 1200 }));
      const put = vi.spyOn(api, "foodPutBurned").mockResolvedValue(1);
      render(<FoodScreen onClose={() => {}} />);
      const prompt = await screen.findByRole("region", { name: "Health Connect" });
      fireEvent.click(within(prompt).getByRole("button", { name: "Connect Health Connect" }));
      await waitFor(() =>
        expect(put).toHaveBeenCalledWith(days, expect.objectContaining({ to: localDate() })),
      );
      expect(await screen.findByText("burned, nothing eaten yet")).toBeInTheDocument();
      expect(read).toHaveBeenCalledTimes(2);
      expect(screen.queryByRole("region", { name: "Health Connect" })).toBeNull();
    } finally {
      window.__jbrainNative = undefined;
    }
  });

  it("offers more health data once on Today when only calories is allowed", async () => {
    const call = vi.fn(async (name: string) => {
      if (name === "health.status")
        return { ok: true, available: "ready", granted: true, scope: "partial" };
      if (name === "health.request") return { ok: true, granted: true, scope: "all" };
      return { ok: true, days: [] };
    });
    window.__jbrainNative = { version: 1, capabilities: () => ["health.v1"], call };
    try {
      vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
      vi.spyOn(api, "foodPutBurned").mockResolvedValue(0);
      render(<FoodScreen onClose={() => {}} />);
      const card = await screen.findByRole("region", { name: "More health data" });
      expect(screen.queryByRole("region", { name: "Health Connect" })).toBeNull();
      fireEvent.click(within(card).getByRole("button", { name: "Allow more health data" }));
      await waitFor(() =>
        expect(screen.queryByRole("region", { name: "More health data" })).toBeNull(),
      );
      expect(call).toHaveBeenCalledWith("health.request");
    } finally {
      window.__jbrainNative = undefined;
    }
  });

  it("shows the last weigh-in with its age when today has none", async () => {
    const before = new Date();
    before.setDate(before.getDate() - 1);
    before.setHours(7, 5, 0, 0);
    const last = {
      id: "w0",
      note_id: "n",
      measured_at: before.toISOString(),
      value: 184.2,
      unit: "lb" as const,
    };
    vi.spyOn(api, "foodDay").mockResolvedValue(
      foodDay({ date: localDate(), weight_latest: last, last_weight: last }),
    );
    render(<FoodScreen onClose={() => {}} />);
    expect(await screen.findByText("Weight · yesterday")).toBeInTheDocument();
    expect(screen.queryByText("not weighed yet")).toBeNull();
  });

  it("says when there is no weigh-in and walks back a day", async () => {
    const day = vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    render(<FoodScreen onClose={() => {}} />);
    expect(await screen.findByText("not weighed yet")).toBeInTheDocument();
    expect(screen.getByText(/Nothing logged yet/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Previous day" }));
    await waitFor(() => expect(screen.getByText("Yesterday")).toBeInTheDocument());
    const yesterday = new Date();
    yesterday.setDate(yesterday.getDate() - 1);
    expect(day).toHaveBeenLastCalledWith(localDate(yesterday), expect.any(Number));
  });

  it("opens the estimate sheet and a line's fix sheet", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), meals: [lunch()] }));
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("Sausage, sliced, almonds, grapes"));
    const sheet = screen.getByRole("dialog", { name: "Lunch · 12:29 PM" });
    expect(within(sheet).getByText("740")).toBeInTheDocument();
    expect(within(sheet).getByText("28 g")).toBeInTheDocument();
    expect(within(sheet).getByText(/Tap a line to fix it/)).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole("button", { name: /Almonds/ }));
    expect(screen.getByRole("dialog", { name: "Fix a line" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Lunch · 12:29 PM" })).toBeNull();
  });

  it("deletes a meal only on the second tap", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), meals: [lunch()] }));
    const del = vi.spyOn(api, "foodDeleteMeal").mockResolvedValue();
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("Sausage, sliced, almonds, grapes"));
    fireEvent.click(screen.getByRole("button", { name: "Delete meal" }));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Tap again/ }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("m-lunch"));
    await waitFor(() => expect(screen.queryByText("Sausage, sliced, almonds, grapes")).toBeNull());
  });

  it("shows a photo as Estimating at once, then fills it in from the poll", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    let answer: (m: Meal) => void = () => {};
    const create = vi.spyOn(api, "foodCreateMeal").mockReturnValue(
      new Promise<Meal>((r) => {
        answer = r;
      }),
    );
    const estimating = lunch({
      approved_at: null,
      id: "m-new",
      status: "estimating",
      items: [],
      kcal: null,
    });
    const poll = vi
      .spyOn(api, "foodMeal")
      .mockResolvedValue(lunch({ approved_at: null, id: "m-new" }));
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);

    const photo = new File(["jpeg"], "plate.jpg", { type: "image/jpeg" });
    fireEvent.change(screen.getByTestId("food-camera"), { target: { files: [photo] } });
    await send();

    // The row and the sheet are there before the box has answered.
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText("Saving…")).toBeInTheDocument();
    expect(screen.getByText("Estimating…")).toBeInTheDocument();
    expect(screen.getByText("0 entries · 1 to review")).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith(
      expect.objectContaining({ photos: [photo], tzOffsetMinutes: expect.any(Number) }),
    );

    await act(async () => answer(estimating));
    expect(within(screen.getByRole("dialog")).getByText("Needs review")).toBeInTheDocument();

    await waitFor(() => expect(poll).toHaveBeenCalledWith("m-new"), { timeout: POLL_MS + 1500 });
    await waitFor(() =>
      expect(within(screen.getByRole("dialog")).getByText("740")).toBeInTheDocument(),
    );
    expect(screen.getByText("0 entries · 1 to review")).toBeInTheDocument();
  });

  it("logs a picture chosen from the phone at its own time, and the review can change it", async () => {
    vi.spyOn(api, "foodDay").mockImplementation(async (date) => foodDay({ date }));
    const taken = new Date(new Date().setHours(8, 10, 0, 0) - 86_400_000);
    const saved = lunch({
      approved_at: null,
      id: "m-picked",
      eaten_at: taken.toISOString(),
      meal_label: "breakfast",
    });
    const create = vi.spyOn(api, "foodCreateMeal").mockResolvedValue(saved);
    vi.spyOn(api, "foodMeal").mockResolvedValue(saved);
    const moved = { ...saved, eaten_at: at(19, 30), meal_label: "dinner" as const };
    const retime = vi.spyOn(api, "foodRetimeMeal").mockResolvedValue(moved);
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);

    // A PNG carries no EXIF, so its file date is its time.
    const photo = new File(["png"], "plate.png", {
      type: "image/png",
      lastModified: taken.getTime(),
    });
    fireEvent.change(screen.getByTestId("food-library"), { target: { files: [photo] } });
    await send();
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith(
        expect.objectContaining({ photos: [photo], eatenAt: taken.toISOString() }),
      ),
    );
    const sheet = await screen.findByRole("dialog");
    // Today follows the meal back to the day it was eaten.
    expect(screen.getByText("Yesterday")).toBeInTheDocument();
    expect(within(sheet).getByText(/From the picture's file date/)).toBeInTheDocument();
    fireEvent.click(
      within(sheet).getByRole("button", { name: /Change when you ate it: Yesterday/ }),
    );
    const input = within(sheet).getByLabelText("When you ate it");
    const evening = new Date(new Date().setHours(19, 30, 0, 0));
    const pad = (n: number) => String(n).padStart(2, "0");
    fireEvent.change(input, {
      target: {
        value: `${evening.getFullYear()}-${pad(evening.getMonth() + 1)}-${pad(evening.getDate())}T19:30`,
      },
    });
    fireEvent.click(within(sheet).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(retime).toHaveBeenCalledWith("m-picked", evening.toISOString(), expect.any(Number)),
    );
    await waitFor(() =>
      expect(within(screen.getByRole("dialog")).getByText(/Eaten Today 7:30/)).toBeInTheDocument(),
    );
    expect(within(screen.getByRole("dialog")).queryByText(/file date/)).toBeNull();
  });

  it("logs a picture taken days ago now, with its own time one tap away", async () => {
    vi.spyOn(api, "foodDay").mockImplementation(async (date) => foodDay({ date }));
    const taken = new Date(Date.now() - 5 * 86_400_000);
    const saved = lunch({ approved_at: null, id: "m-old" });
    const create = vi.spyOn(api, "foodCreateMeal").mockResolvedValue(saved);
    vi.spyOn(api, "foodMeal").mockResolvedValue(saved);
    const retime = vi
      .spyOn(api, "foodRetimeMeal")
      .mockResolvedValue({ ...saved, eaten_at: taken.toISOString() });
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    const before = Date.now();
    const photo = new File(["png"], "old.png", {
      type: "image/png",
      lastModified: taken.getTime(),
    });
    fireEvent.change(screen.getByTestId("food-library"), { target: { files: [photo] } });
    await send();
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(Date.parse(create.mock.calls[0]?.[0].eatenAt ?? "")).toBeGreaterThanOrEqual(
      before - 1000,
    );
    const sheet = await screen.findByRole("dialog");
    const day = taken.toLocaleDateString("en-US", { month: "short", day: "numeric" });
    expect(within(sheet).getByText(new RegExp(`Photo taken ${day}`))).toHaveTextContent(
      "logged now",
    );
    fireEvent.click(within(sheet).getByRole("button", { name: "Use that time" }));
    await waitFor(() =>
      expect(retime).toHaveBeenCalledWith("m-old", taken.toISOString(), expect.any(Number)),
    );
  });

  it("gathers several pictures and words in the composer, and sends them as one meal", async () => {
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: vi.fn() },
      configurable: true,
    });
    try {
      vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
      const create = vi
        .spyOn(api, "foodCreateMeal")
        .mockResolvedValue(lunch({ approved_at: null, id: "m-new" }));
      const jpeg = new Blob(["x"], { type: "image/jpeg" });
      const camera = vi.fn(async () => ({
        stream: null,
        stop: vi.fn(),
        grab: vi.fn(async () => ({ jpeg, width: 4, height: 3 })),
      }));
      render(<FoodScreen onClose={() => {}} shrink={async (f) => f} camera={camera} />);
      await screen.findByText(/Nothing logged yet/);
      const pic = (n: string) => new File([n], `${n}.png`, { type: "image/png" });
      fireEvent.change(screen.getByTestId("food-library"), {
        target: { files: [pic("a"), pic("b")] },
      });
      let composer = await screen.findByRole("dialog", { name: "Log a meal" });
      await waitFor(() => expect(within(composer).getAllByRole("img")).toHaveLength(2));
      fireEvent.change(within(composer).getByLabelText("What you ate"), {
        target: { value: "the left one is oat milk" },
      });

      // The composer's camera comes back to it with the shot, the words kept.
      fireEvent.click(within(composer).getByRole("button", { name: "Camera" }));
      await act(async () => undefined);
      const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
      vi.spyOn(video, "pause").mockImplementation(() => undefined);
      fireEvent.playing(video);
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      // The shot is held as a still until he takes it with the check.
      fireEvent.click(screen.getByRole("button", { name: "Use photo" }));
      composer = await screen.findByRole("dialog", { name: "Log a meal" });
      await waitFor(() => expect(within(composer).getAllByRole("img")).toHaveLength(3));
      expect(within(composer).getByLabelText("What you ate")).toHaveValue(
        "the left one is oat milk",
      );
      expect(create).not.toHaveBeenCalled();

      fireEvent.click(within(composer).getByRole("button", { name: "Count calories" }));
      await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
      const sent = create.mock.calls[0]?.[0];
      expect(sent?.photos).toHaveLength(3);
      expect(sent?.note).toBe("the left one is oat milk");
    } finally {
      Reflect.deleteProperty(navigator, "mediaDevices");
    }
  });

  it("opens the composer with a shot at once, and counts it once its JPEG is made", async () => {
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: vi.fn() },
      configurable: true,
    });
    try {
      vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
      const create = vi
        .spyOn(api, "foodCreateMeal")
        .mockResolvedValue(lunch({ approved_at: null, id: "m-new" }));
      let encoded: (b: Blob) => void = () => undefined;
      vi.mocked(encodeJpeg).mockImplementation(
        () =>
          new Promise<Blob>((r) => {
            encoded = r;
          }),
      );
      const shrink = vi.fn(async (f: Blob) => f);
      const camera = vi.fn(async () => ({
        stream: null,
        stop: vi.fn(),
        grab: vi.fn(),
        snap: () => document.createElement("canvas"),
      }));
      render(<FoodScreen onClose={() => {}} shrink={shrink} camera={camera} />);
      await screen.findByText(/Nothing logged yet/);
      await composerCamera();
      await act(async () => undefined);
      const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
      vi.spyOn(video, "pause").mockImplementation(() => undefined);
      fireEvent.playing(video);
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      // The encode is still out, and neither the check nor the composer waits for it.
      expect(encodeJpeg).toHaveBeenCalledWith(expect.any(HTMLCanvasElement), 1280);
      fireEvent.click(screen.getByRole("button", { name: "Use photo" }));
      const composer = screen.getByRole("dialog", { name: "Log a meal" });
      expect(within(composer).getByRole("img", { name: "Shot 1" })).toHaveAttribute(
        "src",
        "data:thumb",
      );

      fireEvent.click(within(composer).getByRole("button", { name: "Count calories" }));
      await act(async () => undefined);
      expect(create).not.toHaveBeenCalled();
      const jpeg = new Blob(["x"], { type: "image/jpeg" });
      await act(async () => encoded(jpeg));
      await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
      const sent = create.mock.calls[0]?.[0]?.photos?.[0];
      expect(sent).toBeInstanceOf(File);
      expect(sent?.size).toBe(1);
      // Encoded at the size the box keeps, so not shrunk a second time.
      expect(shrink).not.toHaveBeenCalled();
    } finally {
      Reflect.deleteProperty(navigator, "mediaDevices");
    }
  });

  /** Add, the composer's Camera, a shot and its check, with the encode held open; the composer
   *  the shot lands in. */
  async function shotInComposer() {
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: vi.fn() },
      configurable: true,
    });
    onTestFinished(() => {
      Reflect.deleteProperty(navigator, "mediaDevices");
    });
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const create = vi
      .spyOn(api, "foodCreateMeal")
      .mockResolvedValue(lunch({ approved_at: null, id: "m-new" }));
    let encoded: (b: Blob) => void = () => undefined;
    let failed: () => void = () => undefined;
    vi.mocked(encodeJpeg).mockImplementation(
      () =>
        new Promise<Blob>((resolve, reject) => {
          encoded = resolve;
          failed = () => reject(new Error("no"));
        }),
    );
    const camera = vi.fn(async () => ({
      stream: null,
      stop: vi.fn(),
      grab: vi.fn(),
      snap: () => document.createElement("canvas"),
    }));
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} camera={camera} />);
    await screen.findByText(/Nothing logged yet/);
    await composerCamera();
    await act(async () => undefined);
    const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
    vi.spyOn(video, "pause").mockImplementation(() => undefined);
    fireEvent.playing(video);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
    fireEvent.click(screen.getByRole("button", { name: "Use photo" }));
    const composer = screen.getByRole("dialog", { name: "Log a meal" });
    return {
      create,
      composer,
      encode: () => act(async () => encoded(new Blob(["x"], { type: "image/jpeg" }))),
      fail: () => act(async () => failed()),
    };
  }

  it("says a shot that couldn't be saved, and logs nothing without it", async () => {
    const { create, composer, fail } = await shotInComposer();
    fireEvent.click(within(composer).getByRole("button", { name: "Count calories" }));
    await fail();
    expect(await within(composer).findByRole("alert")).toHaveTextContent(
      "That photo couldn’t be saved; take it again.",
    );
    expect(create).not.toHaveBeenCalled();
    expect(within(composer).queryByRole("img", { name: "Shot 1" })).toBeNull();
  });

  it("sends nothing when the composer is closed while its shot is still being made", async () => {
    const { create, composer, encode } = await shotInComposer();
    fireEvent.click(within(composer).getByRole("button", { name: "Count calories" }));
    await act(async () => undefined);
    fireEvent.click(within(composer).getByRole("button", { name: "Close" }));
    await encode();
    await act(async () => undefined);
    expect(create).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog", { name: "Log a meal" })).toBeNull();
  });

  it("keeps the picked slot through the composer's camera, backed out of or shot", async () => {
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: vi.fn() },
      configurable: true,
    });
    try {
      vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
      const create = vi
        .spyOn(api, "foodCreateMeal")
        .mockResolvedValue(lunch({ approved_at: null, id: "m-new" }));
      const jpeg = new Blob(["x"], { type: "image/jpeg" });
      const camera = vi.fn(async () => ({
        stream: null,
        stop: vi.fn(),
        grab: vi.fn(async () => ({ jpeg, width: 4, height: 3 })),
      }));
      render(<FoodScreen onClose={() => {}} shrink={async (f) => f} camera={camera} />);
      await screen.findByText(/Nothing logged yet/);
      fireEvent.click(screen.getByRole("button", { name: "Add a meal" }));
      let composer = await screen.findByRole("dialog", { name: "Log a meal" });
      const slotButton = () => within(composer).getByRole("button", { name: /^Meal: / });
      const first = slotButton().textContent;
      fireEvent.click(slotButton());
      const picked = slotButton().getAttribute("aria-label");
      expect(slotButton().textContent).not.toBe(first);

      // Backed out of with nothing in the draft, it still returns to the composer.
      fireEvent.click(within(composer).getByRole("button", { name: "Camera" }));
      await act(async () => undefined);
      fireEvent.click(screen.getByRole("button", { name: "Close camera" }));
      composer = await screen.findByRole("dialog", { name: "Log a meal" });
      expect(slotButton()).toHaveAttribute("aria-label", picked);

      fireEvent.click(within(composer).getByRole("button", { name: "Camera" }));
      await act(async () => undefined);
      const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
      vi.spyOn(video, "pause").mockImplementation(() => undefined);
      fireEvent.playing(video);
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      // The shot is held as a still until he takes it with the check.
      fireEvent.click(screen.getByRole("button", { name: "Use photo" }));
      composer = await screen.findByRole("dialog", { name: "Log a meal" });
      await waitFor(() => expect(within(composer).getAllByRole("img")).toHaveLength(1));
      expect(slotButton()).toHaveAttribute("aria-label", picked);
      expect(create).not.toHaveBeenCalled();
    } finally {
      Reflect.deleteProperty(navigator, "mediaDevices");
    }
  });

  it("doesn't open the composer when the shortcut's camera is backed out of", async () => {
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: vi.fn() },
      configurable: true,
    });
    try {
      vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
      const camera = vi.fn(async () => ({ stream: null, stop: vi.fn(), grab: vi.fn() }));
      // Only the Food shortcut opens the screen's own camera, with no composer behind it.
      render(<FoodScreen onClose={() => {}} camera={camera} cameraCue />);
      await screen.findByText(/Nothing logged yet/);
      await act(async () => undefined);
      fireEvent.click(screen.getByRole("button", { name: "Close camera" }));
      await act(async () => undefined);
      expect(screen.queryByRole("region", { name: "Camera" })).toBeNull();
      expect(screen.queryByRole("dialog", { name: "Log a meal" })).toBeNull();
    } finally {
      Reflect.deleteProperty(navigator, "mediaDevices");
    }
  });

  it("drops the composer's pictures when it is closed unsent", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const create = vi.spyOn(api, "foodCreateMeal");
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    const composer = await screen.findByRole("dialog", { name: "Log a meal" });
    fireEvent.click(within(composer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "Add a meal" }));
    const again = await screen.findByRole("dialog", { name: "Log a meal" });
    expect(within(again).queryAllByRole("img")).toHaveLength(0);
    expect(create).not.toHaveBeenCalled();
  });

  it("logs a photo taken here at the moment it was taken", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const create = vi
      .spyOn(api, "foodCreateMeal")
      .mockResolvedValue(lunch({ approved_at: null, id: "m-new" }));
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    const old = new File(["x"], "p.jpg", { type: "image/jpeg", lastModified: 1_000_000 });
    const before = Date.now();
    fireEvent.change(screen.getByTestId("food-camera"), { target: { files: [old] } });
    await send();
    await waitFor(() => expect(create).toHaveBeenCalled());
    const sent = Date.parse(create.mock.calls[0]?.[0].eatenAt ?? "");
    expect(sent).toBeGreaterThanOrEqual(before - 1000);
    expect(within(await screen.findByRole("dialog")).queryByText(/From /)).toBeNull();
  });

  it("keeps an unsaved photo and sends it again on Try again", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const create = vi
      .spyOn(api, "foodCreateMeal")
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(lunch({ approved_at: null, id: "m-new" }));
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    await send();
    expect(await screen.findByText("Not saved")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.getByText("Needs review")).toBeInTheDocument());
    const [first, second] = create.mock.calls.map((c) => c[0].clientId);
    expect(second).toBe(first);
  });

  it("logs a weigh-in and reads the day again", async () => {
    const day = vi.spyOn(api, "foodDay").mockResolvedValue(today());
    vi.spyOn(api, "foodMeal").mockResolvedValue(lunch({ id: "m-est", status: "estimating" }));
    const log = vi.spyOn(api, "foodLogWeight").mockResolvedValue({
      id: "w2",
      note_id: "n2",
      measured_at: new Date().toISOString(),
      value: 183.6,
      unit: "lb",
    });
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Weight$/ }));
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("button", { name: "Save weight" }));
    await waitFor(() =>
      expect(log).toHaveBeenCalledWith(expect.objectContaining({ value: 183.6, unit: "lb" })),
    );
    await waitFor(() => expect(day).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("keeps a saved meal that a day read started before the save doesn't carry", async () => {
    let answerDay: (d: ReturnType<typeof foodDay>) => void = () => {};
    vi.spyOn(api, "foodDay").mockReturnValue(
      new Promise((r) => {
        answerDay = r;
      }),
    );
    vi.spyOn(api, "foodCreateMeal").mockResolvedValue(
      lunch({ approved_at: null, id: "m-new", status: "estimating", items: [], kcal: null }),
    );
    vi.spyOn(api, "foodMeal").mockResolvedValue(
      lunch({ approved_at: null, id: "m-new", status: "estimating", items: [], kcal: null }),
    );
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    await send();
    expect(await screen.findByText("Needs review")).toBeInTheDocument();
    await act(async () => answerDay(foodDay({ date: localDate() })));
    expect(screen.getByText("Estimating…")).toBeInTheDocument();
    expect(screen.getByText("0 entries · 1 to review")).toBeInTheDocument();
  });

  it("drops the earlier day when a photo jumps back to Today", async () => {
    const yesterday = new Date();
    yesterday.setDate(yesterday.getDate() - 1);
    const soup = lunch({
      id: "m-soup",
      eaten_at: yesterday.toISOString(),
      items: [item({ id: "s1", name: "Lentil soup" })],
    });
    vi.spyOn(api, "foodDay").mockImplementation(async (date) =>
      foodDay({ date, meals: date === localDate() ? [] : [soup] }),
    );
    let answer: (m: Meal) => void = () => {};
    vi.spyOn(api, "foodCreateMeal").mockReturnValue(
      new Promise<Meal>((r) => {
        answer = r;
      }),
    );
    vi.spyOn(api, "foodMeal").mockResolvedValue(lunch({ approved_at: null, id: "m-new" }));
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.click(screen.getByRole("button", { name: "Previous day" }));
    expect(await screen.findByText("Lentil soup")).toBeInTheDocument();

    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    await send();
    await screen.findByText("Saving…");
    expect(screen.getByText("Today", { selector: ".screen-title" })).toBeInTheDocument();
    expect(screen.queryByText("Lentil soup")).toBeNull();
    await act(async () =>
      answer(lunch({ approved_at: null, id: "m-new", status: "estimating", items: [] })),
    );
    expect(screen.getByText("Estimating…")).toBeInTheDocument();
    expect(screen.queryByText("Lentil soup")).toBeNull();
  });

  it("deletes a photo still saving by its client_id and never shows the upload's answer", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    let answer: (m: Meal) => void = () => {};
    const create = vi.spyOn(api, "foodCreateMeal").mockReturnValue(
      new Promise<Meal>((r) => {
        answer = r;
      }),
    );
    const byClient = vi.spyOn(api, "foodDeleteMealByClient").mockResolvedValue();
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    await send();
    await screen.findByText("Saving…");
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    fireEvent.click(screen.getByRole("button", { name: /Tap again/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.queryByText("Estimating…")).toBeNull();
    const clientId = create.mock.calls[0]?.[0].clientId;
    await waitFor(() => expect(byClient).toHaveBeenCalledWith(clientId));
    await waitFor(() => expect(queuedCancels()).toEqual([]));

    await act(async () =>
      answer(lunch({ approved_at: null, id: "m-new", status: "estimating", items: [] })),
    );
    expect(screen.queryByText("Estimating…")).toBeNull();
    expect(screen.getByText(/Nothing logged yet/)).toBeInTheDocument();
  });

  it("keeps an offline by-client delete queued and sends it on the next visit", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    vi.spyOn(api, "foodCreateMeal").mockReturnValue(new Promise<Meal>(() => {}));
    const byClient = vi
      .spyOn(api, "foodDeleteMealByClient")
      .mockRejectedValue(new Error("offline"));
    const first = render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    await send();
    await screen.findByText("Saving…");
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    fireEvent.click(screen.getByRole("button", { name: /Tap again/ }));
    await waitFor(() => expect(byClient).toHaveBeenCalled());
    const queued = queuedCancels();
    expect(queued).toHaveLength(1);
    expect(screen.queryByText("Saving…")).toBeNull();
    first.unmount();

    byClient.mockReset().mockResolvedValue();
    render(<FoodScreen onClose={() => {}} />);
    await waitFor(() => expect(byClient).toHaveBeenCalledWith(queued[0]));
    await waitFor(() => expect(queuedCancels()).toEqual([]));
  });

  it("takes a 409 on a by-client delete as done", async () => {
    queueCancel("c-other-note");
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    vi.spyOn(api, "foodDeleteMealByClient").mockRejectedValue(new ApiError(409, "not a meal"));
    render(<FoodScreen onClose={() => {}} />);
    await waitFor(() => expect(queuedCancels()).toEqual([]));
  });

  it("queues a delete for a Not saved row", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const create = vi.spyOn(api, "foodCreateMeal").mockRejectedValue(new Error("offline"));
    const byClient = vi
      .spyOn(api, "foodDeleteMealByClient")
      .mockRejectedValue(new Error("offline"));
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    await send();
    expect(await screen.findByText("Not saved")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    fireEvent.click(screen.getByRole("button", { name: /Tap again/ }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    const clientId = create.mock.calls[0]?.[0].clientId;
    expect(queuedCancels()).toEqual([clientId]);
    expect(byClient).toHaveBeenCalledWith(clientId);
    expect(screen.getByText(/Nothing logged yet/)).toBeInTheDocument();
  });

  it("drops a photo the box refuses as already deleted (409)", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    vi.spyOn(api, "foodCreateMeal").mockRejectedValue(new ApiError(409, "meal was deleted"));
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    await send();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByText(/Nothing logged yet/)).toBeInTheDocument();
    expect(screen.queryByText("Not saved")).toBeNull();
  });

  it("sends a meal again shortly when the box is still saving an earlier send of it", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const create = vi
      .spyOn(api, "foodCreateMeal")
      .mockRejectedValueOnce(new ApiError(409, "this meal is still being saved", 5))
      .mockResolvedValueOnce(lunch({ approved_at: null, id: "m-new" }));
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    await send();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(2));
    const [a, b] = create.mock.calls.map((c) => c[0].clientId);
    expect(b).toBe(a);
    expect(screen.queryByText("Not saved")).toBeNull();
  });

  it("says why the box refused a meal's photo, and keeps it, with no retry", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const said = "That photo's format can't be read: send it as a JPEG, PNG or WebP";
    const create = vi.spyOn(api, "foodCreateMeal").mockRejectedValue(new ApiError(415, said));
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.heic", { type: "image/heic" })] },
    });
    await send();
    const sheet = await screen.findByRole("dialog");
    expect(await within(sheet).findByText(said)).toBeInTheDocument();
    expect(within(sheet).getByText("Not saved")).toBeInTheDocument();
    expect(within(sheet).queryByRole("button", { name: /Try again/ })).toBeNull();
    expect(create).toHaveBeenCalledTimes(1);
  });

  it("sends one client_id for a weigh-in retried after a failure", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const log = vi
      .spyOn(api, "foodLogWeight")
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce({
        id: "w2",
        note_id: "n2",
        measured_at: new Date().toISOString(),
        value: 180,
        unit: "lb",
      });
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Weight$/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save weight" }));
    expect(await screen.findByText("offline")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save weight" }));
    await waitFor(() => expect(log).toHaveBeenCalledTimes(2));
    const [a, b] = log.mock.calls.map((c) => c[0].client_id);
    expect(b).toBe(a);
  });

  it("labels a meal by the box's clock rule", () => {
    const at = (h: number, m: number) => new Date(2026, 11, 26, h, m);
    expect(guessLabel(at(2, 0))).toBe("breakfast");
    expect(guessLabel(at(10, 29))).toBe("breakfast");
    expect(guessLabel(at(10, 30))).toBe("lunch");
    expect(guessLabel(at(15, 0))).toBe("snack");
    expect(guessLabel(at(17, 0))).toBe("dinner");
    expect(guessLabel(at(21, 29))).toBe("dinner");
    expect(guessLabel(at(21, 30))).toBe("snack");
  });

  it("revokes the photo's object URL when its meal is deleted, or refused with a 409", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const create = vi
      .spyOn(api, "foodCreateMeal")
      .mockResolvedValueOnce(
        lunch({ approved_at: null, id: "m-new", status: "estimating", items: [] }),
      )
      .mockRejectedValueOnce(new ApiError(409, "meal was deleted"));
    vi.spyOn(api, "foodMeal").mockResolvedValue(
      lunch({ approved_at: null, id: "m-new", status: "estimating", items: [] }),
    );
    vi.spyOn(api, "foodDeleteMeal").mockResolvedValue();
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    const snap = async () => {
      fireEvent.change(screen.getByTestId("food-camera"), {
        target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
      });
      await send();
    };
    await snap();
    await screen.findByText("Needs review");
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    fireEvent.click(screen.getByRole("button", { name: /Tap again/ }));
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledTimes(1));

    await snap();
    await waitFor(() => expect(create).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2));
  });

  it("drops a deleted photo whose upload answer was lost, leaving the delete to the queue", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    let fail: (e: Error) => void = () => {};
    const create = vi.spyOn(api, "foodCreateMeal").mockReturnValueOnce(
      new Promise<Meal>((_, reject) => {
        fail = reject;
      }),
    );
    const byClient = vi.spyOn(api, "foodDeleteMealByClient").mockResolvedValue();
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    await send();
    await screen.findByText("Saving…");
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    fireEvent.click(screen.getByRole("button", { name: /Tap again/ }));
    await act(async () => fail(new Error("network")));
    expect(create).toHaveBeenCalledTimes(1);
    expect(byClient).toHaveBeenCalledWith(create.mock.calls[0]?.[0].clientId);
    expect(screen.queryByText("Not saved")).toBeNull();
    expect(screen.getByText(/Nothing logged yet/)).toBeInTheDocument();
  });

  it("clears a 409 refusal when the day is read again", async () => {
    const failed = lunch({ id: "m-f", status: "failed", items: [], kcal: null });
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), meals: [failed] }));
    vi.spyOn(api, "foodEstimate").mockRejectedValue(new ApiError(409, "not in health"));
    vi.spyOn(api, "foodMeal").mockResolvedValue(failed);
    vi.spyOn(api, "foodLogWeight").mockResolvedValue({
      id: "w",
      note_id: "n",
      measured_at: new Date().toISOString(),
      value: 180,
      unit: "lb",
    });
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("Tap to try again"));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("not in health")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: /Weight$/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save weight" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(screen.getByText("Tap to try again"));
    expect(await screen.findByRole("button", { name: "Try again" })).toBeInTheDocument();
    expect(screen.queryByText("not in health")).toBeNull();
  });

  it("polls a meal retyped after its count gave up, so Approve comes back without Try again", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const slow = lunch({
      id: "m-slow",
      status: "estimating",
      approved_at: null,
      items: [],
      kcal: null,
      note_text: "a plate",
    });
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), meals: [slow] }));
    const read = vi.spyOn(api, "foodMeal").mockResolvedValue(slow);
    vi.spyOn(api, "foodRetextMeal").mockResolvedValue({ ...slow, note_text: "two tacos" });
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText(/Estimating/));
    // The count runs past the give-up: the sheet stops asking and offers Try again.
    // A round at a time, each re-armed by the one before.
    for (let t = 0; t <= POLL_GIVE_UP_MS + POLL_MS * 3; t += POLL_MS) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(POLL_MS);
      });
    }
    expect(await screen.findByRole("button", { name: "Try again" })).toBeInTheDocument();
    const before = read.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: /Edit what you had/ }));
    fireEvent.change(screen.getByLabelText("What you had"), { target: { value: "two tacos" } });
    read.mockResolvedValue(lunch({ id: "m-slow", approved_at: null, note_text: "two tacos" }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Save" })));
    for (let t = 0; t < 3; t++) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(POLL_MS);
      });
    }
    expect(read.mock.calls.length).toBeGreaterThan(before);
    expect(await screen.findByRole("button", { name: "Approve and log" })).toBeEnabled();
  });

  it("takes a 409 on Try again as final and shows the box's word", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const failed = lunch({ id: "m-f", status: "failed", items: [], kcal: null });
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), meals: [failed] }));
    vi.spyOn(api, "foodEstimate").mockRejectedValue(
      new ApiError(409, "this meal is no longer in health"),
    );
    const read = vi
      .spyOn(api, "foodMeal")
      .mockResolvedValue({ ...failed, status: "estimating" as const });
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByText("Tap to try again"));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("this meal is no longer in health")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    // One read for the opened meal's account, one for the 409's word; then no polling.
    expect(read).toHaveBeenCalledTimes(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    });
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("opens the Trends tab, writes it to the address, and comes back to Today", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    vi.spyOn(api, "foodTrends").mockResolvedValue({
      days: [],
      weights: [],
      weight_avg7: [],
      unit: "lb",
    });
    render(<FoodScreen onClose={() => {}} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.click(screen.getByRole("button", { name: "Trends" }));
    expect(window.location.search).toBe("?tab=trends");
    expect(await screen.findByText("No weigh-ins in view")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add a meal" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Today" }));
    expect(window.location.search).toBe("");
    expect(await screen.findByText(/Nothing logged yet/)).toBeInTheDocument();
  });

  it("opens last night's stage lanes from the card and closes them", async () => {
    const t = (h: number) => new Date(2026, 11, h < 12 ? 27 : 26, h).toISOString();
    const sleep = {
      night: localDate(),
      start_at: t(23),
      end_at: t(6),
      asleep_min: 420,
      awake_min: 0,
      light_min: 300,
      deep_min: 120,
      rem_min: 0,
      sessions: 1,
      stages: [
        { start: t(23), end: t(2), stage: "light" as const },
        { start: t(2), end: t(4), stage: "deep" as const },
        { start: t(4), end: t(6), stage: "light" as const },
      ],
      source: null,
    };
    const day = vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate(), sleep }));
    render(<FoodScreen onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "See the night" }));
    const lanes = await screen.findByRole("img", { name: "Sleep stages through the night" });
    expect(within(lanes).getAllByTestId("sn-block")).toHaveLength(3);
    expect(day).toHaveBeenLastCalledWith(localDate(), expect.any(Number));
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() =>
      expect(screen.queryByRole("img", { name: "Sleep stages through the night" })).toBeNull(),
    );
  });

  it("lands from the Food shortcut with Add pulsing until tapped", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    render(<FoodScreen onClose={() => {}} cameraCue />);
    await screen.findByText(/Nothing logged yet/);
    const add = screen.getByRole("button", { name: "Add a meal" });
    expect(add).toHaveClass("food-dock-pri", "food-fab-cue");
    fireEvent.click(add);
    expect(add).not.toHaveClass("food-fab-cue");
    expect(screen.getByRole("dialog", { name: "Log a meal" })).toBeInTheDocument();
  });

  it("keeps the keyboard off Camera when Add answers the shortcut's cue", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    // React's autoFocus is a focus() on the words as the sheet mounts.
    const focused = vi.spyOn(HTMLTextAreaElement.prototype, "focus");
    render(<FoodScreen onClose={() => {}} cameraCue />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.click(screen.getByRole("button", { name: "Add a meal" }));
    const composer = screen.getByRole("dialog", { name: "Log a meal" });
    expect(focused).not.toHaveBeenCalled();
    fireEvent.click(within(composer).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Log a meal" })).toBeNull());
    // Any other Add is for typing, and puts the keyboard up on the words.
    fireEvent.click(screen.getByRole("button", { name: "Add a meal" }));
    expect(focused).toHaveBeenCalled();
  });

  it("has no camera in the dock: photos start from the composer, the words kept", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    const clicked: string[] = [];
    vi.spyOn(HTMLInputElement.prototype, "click").mockImplementation(function (
      this: HTMLInputElement,
    ) {
      clicked.push(this.dataset.testid ?? "");
    });
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    const dock = screen.getByRole("navigation", { name: "Log" });
    expect(within(dock).queryByRole("button", { name: /photo|camera/i })).toBeNull();
    fireEvent.click(within(dock).getByRole("button", { name: "Add a meal" }));
    const composer = screen.getByRole("dialog", { name: "Log a meal" });
    fireEvent.change(within(composer).getByLabelText("What you ate"), {
      target: { value: "oat latte, the big one" },
    });
    // No viewfinder of the page's own here: Camera hands off to the phone's.
    fireEvent.click(within(composer).getByRole("button", { name: "Camera" }));
    expect(clicked).toEqual(["food-camera"]);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    const back = await screen.findByRole("dialog", { name: "Log a meal" });
    await waitFor(() => expect(within(back).getAllByRole("img")).toHaveLength(1));
    expect(within(back).getByLabelText("What you ate")).toHaveValue("oat latte, the big one");
    fireEvent.click(within(back).getByRole("button", { name: /Choose from phone/ }));
    expect(clicked).toEqual(["food-camera", "food-library"]);
  });

  it("opens the phone's photos from its own camera's gallery slot", async () => {
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: vi.fn() },
      configurable: true,
    });
    try {
      vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
      const camera = vi.fn(async () => ({ stream: null, stop: vi.fn(), grab: vi.fn() }));
      const clicked: string[] = [];
      vi.spyOn(HTMLInputElement.prototype, "click").mockImplementation(function (
        this: HTMLInputElement,
      ) {
        clicked.push(this.dataset.testid ?? "");
      });
      render(<FoodScreen onClose={() => {}} camera={camera} cameraCue />);
      await act(async () => undefined);
      fireEvent.click(screen.getByRole("button", { name: "Choose from phone" }));
      expect(clicked).toEqual(["food-library"]);
    } finally {
      Reflect.deleteProperty(navigator, "mediaDevices");
    }
  });

  it("opens its own full-screen camera where the page can, and logs the still it takes", async () => {
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: vi.fn() },
      configurable: true,
    });
    try {
      vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
      const create = vi
        .spyOn(api, "foodCreateMeal")
        .mockResolvedValue(
          lunch({ approved_at: null, id: "m-new", status: "estimating", items: [] }),
        );
      const jpeg = new Blob(["x"], { type: "image/jpeg" });
      const camera = vi.fn(async () => ({
        stream: null,
        stop: vi.fn(),
        grab: vi.fn(async () => ({ jpeg, width: 4, height: 3 })),
      }));
      const click = vi.spyOn(HTMLInputElement.prototype, "click");
      render(<FoodScreen onClose={() => {}} shrink={async (f) => f} camera={camera} />);
      await screen.findByText(/Nothing logged yet/);
      await composerCamera();
      expect(click).not.toHaveBeenCalled();
      await act(async () => undefined);
      const video = screen.getByLabelText("Viewfinder") as HTMLVideoElement;
      vi.spyOn(video, "pause").mockImplementation(() => undefined);
      vi.spyOn(video, "play").mockResolvedValue(undefined);
      fireEvent.playing(video);
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      // Held as a still: nothing reaches the composer until the check, and Retake is live.
      expect(screen.queryByRole("dialog", { name: "Log a meal" })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: /Retake/ }));
      fireEvent.playing(video);
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "Take photo" })));
      fireEvent.click(screen.getByRole("button", { name: "Use photo" }));
      // The still lands in the composer, not at the box: nothing is counted until it's sent.
      const composer = await screen.findByRole("dialog", { name: "Log a meal" });
      expect(screen.queryByLabelText("Viewfinder")).toBeNull();
      expect(within(composer).getByRole("img", { name: "Shot 1" })).toBeInTheDocument();
      expect(create).not.toHaveBeenCalled();
      await send();
      await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
      expect(create.mock.calls[0]?.[0].photos).toHaveLength(1);
    } finally {
      Reflect.deleteProperty(navigator, "mediaDevices");
    }
  });

  it("hands off to the phone's camera from its own", async () => {
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: vi.fn() },
      configurable: true,
    });
    try {
      vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
      const camera = vi.fn(async () => ({ stream: null, stop: vi.fn(), grab: vi.fn() }));
      const click = vi.spyOn(HTMLInputElement.prototype, "click").mockImplementation(() => {});
      render(<FoodScreen onClose={() => {}} camera={camera} cameraCue />);
      await screen.findByText(/Nothing logged yet/);
      await act(async () => undefined);
      fireEvent.click(screen.getByRole("button", { name: "Phone camera" }));
      expect(click).toHaveBeenCalledTimes(1);
      expect(screen.queryByLabelText("Viewfinder")).toBeNull();
      // Held, dark, until the page is back, so its history entry isn't popped mid hand-off.
      expect(screen.getByRole("region", { name: "Camera" })).toBeInTheDocument();
      act(() => {
        window.dispatchEvent(new Event("focus"));
      });
      expect(screen.queryByRole("region", { name: "Camera" })).toBeNull();
    } finally {
      Reflect.deleteProperty(navigator, "mediaDevices");
    }
  });

  it("flushes the queue when a deleted photo's upload lands after all", async () => {
    vi.spyOn(api, "foodDay").mockResolvedValue(foodDay({ date: localDate() }));
    let answer: (m: Meal) => void = () => {};
    vi.spyOn(api, "foodCreateMeal").mockReturnValue(
      new Promise<Meal>((r) => {
        answer = r;
      }),
    );
    const byClient = vi
      .spyOn(api, "foodDeleteMealByClient")
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue();
    render(<FoodScreen onClose={() => {}} shrink={async (f) => f} />);
    await screen.findByText(/Nothing logged yet/);
    fireEvent.change(screen.getByTestId("food-camera"), {
      target: { files: [new File(["x"], "p.jpg", { type: "image/jpeg" })] },
    });
    await send();
    await screen.findByText("Saving…");
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    fireEvent.click(screen.getByRole("button", { name: /Tap again/ }));
    await waitFor(() => expect(byClient).toHaveBeenCalledTimes(1));
    expect(queuedCancels()).toHaveLength(1);

    await act(async () =>
      answer(lunch({ approved_at: null, id: "m-new", status: "estimating", items: [] })),
    );
    await waitFor(() => expect(byClient).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(queuedCancels()).toEqual([]));
    expect(screen.queryByText("Estimating…")).toBeNull();
  });

  it("reads the day again when a queued delete removed a meal it was showing", async () => {
    queueCancel("c-ghost");
    let release: () => void = () => {};
    vi.spyOn(api, "foodDeleteMealByClient").mockReturnValue(
      new Promise<void>((r) => {
        release = r;
      }),
    );
    const day = vi
      .spyOn(api, "foodDay")
      .mockResolvedValueOnce(foodDay({ date: localDate(), meals: [lunch()] }))
      .mockResolvedValue(foodDay({ date: localDate() }));
    render(<FoodScreen onClose={() => {}} />);
    expect(await screen.findByText("Sausage, sliced, almonds, grapes")).toBeInTheDocument();
    await act(async () => release());
    await waitFor(() => expect(day).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText("Sausage, sliced, almonds, grapes")).toBeNull());
  });
});
