import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MealSheet } from "./MealSheet";
import { TypeSheet } from "./TypeSheet";
import { type DraftPhoto, MAX_MEAL_PHOTOS, draftTime, useDraft } from "./draftPhotos";
import { LOG_NOW_AFTER_MS } from "./photoTime";
import { lunch } from "./testMeals";

afterEach(() => vi.restoreAllMocks());

const NOW = new Date(2026, 11, 27, 12, 30);

function shot(over: Partial<DraftPhoto> = {}): DraftPhoto {
  return {
    id: crypto.randomUUID(),
    blob: new Blob(["x"], { type: "image/jpeg" }),
    url: `blob:${Math.random()}`,
    chosen: false,
    taken: null,
    ...over,
  };
}

describe("draftTime", () => {
  it("is nothing with no pictures and now for a shot", () => {
    expect(draftTime([], NOW)).toEqual({ at: null, taken: undefined });
    expect(draftTime([shot()], NOW)).toEqual({ at: NOW, taken: undefined });
  });

  it("takes the first picture's time, as one photo always did", () => {
    const at = new Date(2026, 11, 27, 8, 10);
    const first = shot({ chosen: true, taken: { at, from: "photo" } });
    const later = shot({ chosen: true, taken: { at: new Date(2026, 11, 27, 9), from: "photo" } });
    expect(draftTime([first, later], NOW)).toEqual({ at, taken: { from: "photo" } });
  });

  it("logs a days-old first picture now, its own time kept for the review", () => {
    const at = new Date(NOW.getTime() - LOG_NOW_AFTER_MS - 60_000);
    const old = shot({ chosen: true, taken: { at, from: "photo" } });
    expect(draftTime([old], NOW)).toEqual({
      at: NOW,
      taken: { from: "old", at: at.toISOString() },
    });
    expect(draftTime([shot({ chosen: true })], NOW)).toEqual({ at: NOW, taken: { from: "now" } });
  });
});

function composer(photos: DraftPhoto[], text = "", slot: "dinner" | null = null) {
  const props = {
    onSlot: vi.fn(),
    onCount: vi.fn(async () => {}),
    onRemovePhoto: vi.fn(),
    onCamera: vi.fn(),
    onLibrary: vi.fn(),
  };
  render(
    <TypeSheet
      guessed="lunch"
      favourites={[{ id: "f", name: "Morning coffee", kcal: 120 } as never]}
      text={text}
      onText={() => {}}
      slot={slot}
      photos={photos}
      onClose={() => {}}
      onFavourite={async () => {}}
      {...props}
    />,
  );
  return props;
}

describe("the composer", () => {
  it("sends words alone as before, and offers the camera and the phone's pictures", () => {
    const p = composer([], "2 eggs");
    fireEvent.click(screen.getByRole("button", { name: "Camera" }));
    fireEvent.click(screen.getByRole("button", { name: "Choose from phone" }));
    expect(p.onCamera).toHaveBeenCalledOnce();
    expect(p.onLibrary).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "Morning coffee" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Count calories" }));
    expect(p.onCount).toHaveBeenCalledWith("2 eggs", "lunch");
  });

  it("sends a picture with no words, each removable, favorites set aside", () => {
    const pics = [shot(), shot()];
    const p = composer(pics);
    expect(screen.getAllByRole("img")).toHaveLength(2);
    expect(screen.getByText(`2 of ${MAX_MEAL_PHOTOS}`)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Morning coffee" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Remove photo 2" }));
    expect(p.onRemovePhoto).toHaveBeenCalledWith(pics[1]?.id);
    fireEvent.click(screen.getByRole("button", { name: "Count calories" }));
    expect(p.onCount).toHaveBeenCalledWith("", "lunch");
  });

  it("takes no more pictures once full, and says why", () => {
    composer(Array.from({ length: MAX_MEAL_PHOTOS }, () => shot()));
    expect(screen.getByRole("button", { name: "Camera" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Choose from phone" })).toBeDisabled();
    expect(screen.getByText(`${MAX_MEAL_PHOTOS} photos is the most`)).toBeInTheDocument();
  });

  it("shows and sends the screen's slot, and hands a new pick back to it", () => {
    const p = composer([], "soup", "dinner");
    const pick = screen.getByRole("button", { name: /^Meal: Dinner/ });
    fireEvent.click(pick);
    expect(p.onSlot).toHaveBeenCalledWith("snack");
    fireEvent.click(screen.getByRole("button", { name: "Count calories" }));
    expect(p.onCount).toHaveBeenCalledWith("soup", "dinner");
  });

  it("holds a shot's place while its picture is made", () => {
    composer([shot({ url: "", blob: null })]);
    expect(screen.getByRole("img", { name: "Shot 1" }).tagName).toBe("SPAN");
    expect(screen.getByRole("button", { name: "Count calories" })).toBeEnabled();
  });

  it("is not sent empty", () => {
    composer([]);
    expect(screen.getByRole("button", { name: "Count calories" })).toBeDisabled();
  });
});

describe("the draft", () => {
  it("lets go of pictures still shrinking when the screen goes, rather than keep them", async () => {
    let done: (b: Blob) => void = () => {};
    const shrink = vi.fn(
      () =>
        new Promise<Blob>((r) => {
          done = r;
        }),
    );
    // jsdom has no object URLs of its own.
    const made = vi.fn(() => "blob:late");
    const revoked = vi.fn();
    URL.createObjectURL = made;
    URL.revokeObjectURL = revoked;
    const errors = vi.spyOn(console, "error");
    const { result, unmount } = renderHook(() => useDraft(shrink));
    const adding = result.current.add([new File(["x"], "a.jpg", { type: "image/jpeg" })], false);
    await act(async () => undefined);
    unmount();
    done(new Blob(["y"]));
    await adding;
    expect(made).toHaveBeenCalledOnce();
    expect(revoked).toHaveBeenCalledWith("blob:late");
    expect(errors).not.toHaveBeenCalled();
  });

  function pending() {
    let done: (f: File) => void = () => undefined;
    let fail: () => void = () => undefined;
    const file = new Promise<File>((resolve, reject) => {
      done = resolve;
      fail = () => reject(new Error("no"));
    });
    return { shot: { file, preview: "data:thumb" }, done, fail };
  }

  it("holds a shot at once by its preview, and its upload once encoded", async () => {
    URL.createObjectURL = vi.fn(() => "blob:shot");
    URL.revokeObjectURL = vi.fn();
    const shrink = vi.fn(async (f: Blob) => f);
    const { result } = renderHook(() => useDraft(shrink));
    const p = pending();
    act(() => result.current.add([p.shot], false));
    expect(result.current.photos).toMatchObject([{ url: "data:thumb", blob: null }]);
    let sent: DraftPhoto[] | null = null;
    const ready = result.current.ready().then((r) => {
      sent = r;
    });
    await act(async () => undefined);
    expect(sent).toBeNull();
    const jpeg = new File(["x"], "photo.jpg", { type: "image/jpeg" });
    await act(async () => p.done(jpeg));
    await ready;
    expect(sent).toMatchObject([{ url: "blob:shot", blob: jpeg }]);
    expect(result.current.photos).toMatchObject([{ url: "blob:shot", blob: jpeg }]);
    // Encoded at the size kept: never shrunk again, and a data URL is nothing to let go.
    expect(shrink).not.toHaveBeenCalled();
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
  });

  it("drops a shot that couldn't be encoded", async () => {
    const { result } = renderHook(() => useDraft(async (f) => f));
    const p = pending();
    act(() => result.current.add([p.shot], false));
    await act(async () => p.fail());
    expect(result.current.photos).toEqual([]);
    expect(await result.current.ready()).toEqual([]);
  });

  it("shows a picked picture as itself at once, and lets go of a shrink it was removed during", async () => {
    let n = 0;
    URL.createObjectURL = vi.fn(() => `blob:${++n}`);
    URL.revokeObjectURL = vi.fn();
    let shrunk: (b: Blob) => void = () => undefined;
    const shrink = vi.fn(
      () =>
        new Promise<Blob>((r) => {
          shrunk = r;
        }),
    );
    const { result } = renderHook(() => useDraft(shrink));
    act(() => result.current.add([new File(["x"], "a.jpg", { type: "image/jpeg" })], false));
    expect(result.current.photos).toMatchObject([{ url: "blob:1", blob: null }]);
    const id = result.current.photos[0]?.id ?? "";
    act(() => result.current.remove(id));
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:1");
    await act(async () => shrunk(new Blob(["y"])));
    expect(result.current.photos).toEqual([]);
    expect(URL.createObjectURL).toHaveBeenCalledOnce();
  });

  it("holds a picked picture's time as soon as it's read, before its shrink", async () => {
    URL.createObjectURL = vi.fn(() => "blob:p");
    URL.revokeObjectURL = vi.fn();
    const shrink = vi.fn(() => new Promise<Blob>(() => undefined));
    const { result } = renderHook(() => useDraft(shrink));
    const at = new Date(2026, 11, 28, 8, 10).getTime();
    const file = new File(["x"], "a.jpg", { type: "image/jpeg", lastModified: at });
    act(() => result.current.add([file], true));
    await vi.waitFor(() => expect(result.current.photos[0]?.taken).not.toBeNull());
    expect(result.current.photos[0]).toMatchObject({ blob: null, taken: { from: "file" } });
    expect(result.current.photos[0]?.taken?.at.getTime()).toBe(at);
  });

  it("moves to a new draft on each clear", () => {
    const { result } = renderHook(() => useDraft(async (f) => f));
    const first = result.current.generation();
    act(() => result.current.clear());
    expect(result.current.generation()).toBe(first + 1);
  });

  it("forgets the picked slot with the rest when cleared", () => {
    const { result } = renderHook(() => useDraft(async (f) => f));
    act(() => result.current.setSlot("dinner"));
    expect(result.current.slot).toBe("dinner");
    act(() => result.current.clear());
    expect(result.current.slot).toBeNull();
  });
});

describe("the meal sheet's pictures", () => {
  it("shows every picture, the tapped one large", () => {
    render(
      <MealSheet
        meal={lunch({ approved_at: null })}
        photo="blob:one"
        more={["blob:two", "blob:three"]}
        saving={false}
        unsaved={false}
        stale={false}
        refusal={null}
        onClose={() => {}}
        onFix={() => {}}
        onRetry={async () => {}}
        onDelete={async () => {}}
      />,
    );
    const big = () => screen.getByRole("img", { name: /The meal, photo/ });
    expect(big()).toHaveAttribute("src", "blob:one");
    fireEvent.click(screen.getByRole("button", { name: "Show photo 3" }));
    expect(big()).toHaveAttribute("src", "blob:three");
    expect(screen.getByRole("button", { name: "Show photo 3" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });
});
