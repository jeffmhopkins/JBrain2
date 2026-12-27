import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MealSheet } from "./MealSheet";
import { TypeSheet } from "./TypeSheet";
import { type DraftPhoto, MAX_MEAL_PHOTOS, draftTime } from "./draftPhotos";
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

function composer(photos: DraftPhoto[], text = "") {
  const props = {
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

  it("sends a picture with no words, each removable, favourites set aside", () => {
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

  it("is not sent empty", () => {
    composer([]);
    expect(screen.getByRole("button", { name: "Count calories" })).toBeDisabled();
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
