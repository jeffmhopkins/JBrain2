import { describe, expect, it } from "vitest";
import { localDate, tzOffsetMinutes } from "../food/format";
import type { Favourite, FoodDay, FoodLog, FoodTrends, Meal } from "../food/types";
import { MAX_FAVOURITES, mockFood } from "./mockFood";

// The F4 routes `npm run dev:mock` serves: the review flow, favourites and the Log read back
// what the screen sends, so the mock build walks the whole owner flow without a box.
async function call<T>(path: string, method = "GET", body?: unknown): Promise<[number, T]> {
  const init = body === undefined ? undefined : { body: JSON.stringify(body) };
  const res = mockFood(new URL(path, "http://mock"), method, init);
  if (!res) throw new Error(`not a food route: ${path}`);
  return [res.status, res.status === 204 ? (null as T) : ((await res.json()) as T)];
}

describe("mock food (F4)", () => {
  it("keeps a waiting meal out of the day until approved", async () => {
    const [, day] = await call<FoodDay>(
      `/api/food/day?date=${localDate()}&tz_offset_minutes=${tzOffsetMinutes()}`,
    );
    const waiting = day.needs_review.find((m) => m.status === "ready");
    if (!waiting) throw new Error("the mock seeds a meal to review");
    expect(day.meals.some((m) => m.id === waiting.id)).toBe(false);

    const [, made] = await call<Meal>(`/api/food/meals/${waiting.id}/approve`, "POST");
    expect(made.approved_at).not.toBeNull();
    const [, after] = await call<FoodDay>(
      `/api/food/day?date=${localDate()}&tz_offset_minutes=${tzOffsetMinutes()}`,
    );
    expect(after.meals.some((m) => m.id === waiting.id)).toBe(true);
  });

  it("makes, logs, renames and deletes a favourite", async () => {
    const [, day] = await call<FoodDay>(
      `/api/food/day?date=${localDate()}&tz_offset_minutes=${tzOffsetMinutes()}`,
    );
    const from = day.meals.find((m) => m.status === "ready" && m.items.length > 0);
    if (!from) throw new Error("no logged meal");
    const [status, fav] = await call<Favourite>("/api/food/favourites", "POST", {
      meal_id: from.id,
      name: "Mock lunch",
    });
    expect(status).toBe(200);
    const [dup] = await call("/api/food/favourites", "POST", {
      meal_id: from.id,
      name: "mock LUNCH",
    });
    expect(dup).toBe(409);

    const entry = { client_id: "c-1", tz_offset_minutes: 0 };
    const [, logged] = await call<Meal>(`/api/food/favourites/${fav.id}/log`, "POST", entry);
    const [, again] = await call<Meal>(`/api/food/favourites/${fav.id}/log`, "POST", entry);
    expect(again.id).toBe(logged.id);
    expect(logged.approved_at).not.toBeNull();

    const [, renamed] = await call<Favourite>(`/api/food/favourites/${fav.id}`, "PATCH", {
      name: "Picnic",
    });
    expect(renamed.name).toBe("Picnic");
    expect((await call(`/api/food/favourites/${fav.id}`, "DELETE"))[0]).toBe(204);
    expect((await call(`/api/food/favourites/${fav.id}`, "DELETE"))[0]).toBe(404);
  });

  it("reads the Log newest first under its filters", async () => {
    const [, all] = await call<FoodLog>(`/api/food/log?tz_offset_minutes=${tzOffsetMinutes()}`);
    const dates = all.days.map((d) => d.date);
    expect(dates).toEqual([...dates].sort().reverse());
    const [, weights] = await call<FoodLog>(
      `/api/food/log?tz_offset_minutes=${tzOffsetMinutes()}&kinds=weight`,
    );
    expect(weights.days.every((d) => d.meals.length === 0)).toBe(true);
  });
});

describe("mock food (F5, and F4's as-built rules)", () => {
  it("adds a plain line as typed, never matched to a usual", async () => {
    const [, day] = await call<FoodDay>(
      `/api/food/day?date=${localDate()}&tz_offset_minutes=${tzOffsetMinutes()}`,
    );
    const meal = day.meals[0];
    if (!meal) throw new Error("the mock seeds a meal");
    const usual = meal.items.find((i) => i.source === "usual") ?? meal.items[0];
    if (!usual) throw new Error("no line");
    const [, matched] = await call<Meal>(`/api/food/meals/${meal.id}/items`, "POST", {
      name: usual.name,
    });
    const [, plain] = await call<Meal>(`/api/food/meals/${meal.id}/items`, "POST", {
      name: usual.name,
      kcal: 0,
      plain: true,
    });
    const last = plain.items.at(-1);
    expect(last?.source).toBe("owner");
    expect(last?.kcal).toBe(0);
    expect(matched.items.length + 1).toBe(plain.items.length);
  });

  it("refuses a favourite past the box's cap", async () => {
    const [, day] = await call<FoodDay>(
      `/api/food/day?date=${localDate()}&tz_offset_minutes=${tzOffsetMinutes()}`,
    );
    const from = day.meals.find((m) => m.approved_at !== null);
    if (!from) throw new Error("no logged meal");
    const [, held] = await call<Favourite[]>("/api/food/favourites");
    const made: string[] = [];
    for (let i = held.length; i < MAX_FAVOURITES; i++) {
      const [, f] = await call<Favourite>("/api/food/favourites", "POST", {
        meal_id: from.id,
        name: `Cap ${i}`,
      });
      made.push(f.id);
    }
    const [status, over] = await call<{ detail: string }>("/api/food/favourites", "POST", {
      meal_id: from.id,
      name: "One too many",
    });
    expect(status).toBe(409);
    expect(over.detail).toMatch(/delete one first/);
    for (const id of made) await call(`/api/food/favourites/${id}`, "DELETE");
  });

  it("carries last night and the resting rate on the day, the trends and the Log", async () => {
    const today = localDate();
    const [, day] = await call<FoodDay>(
      `/api/food/day?date=${today}&tz_offset_minutes=${tzOffsetMinutes()}`,
    );
    expect(day.sleep?.asleep_min).toBeGreaterThan(0);
    expect(day.sleep?.stages.length).toBeGreaterThan(0);
    expect(typeof day.resting_bpm).toBe("number");
    const [, trends] = await call<FoodTrends>(
      `/api/food/trends?days=7&tz_offset_minutes=${tzOffsetMinutes()}`,
    );
    expect(trends.days.some((d) => (d.asleep_min ?? 0) > 0)).toBe(true);
    const [, log] = await call<FoodLog>(
      `/api/food/log?days=14&kinds=sleep&tz_offset_minutes=${tzOffsetMinutes()}`,
    );
    expect(log.days.length).toBeGreaterThan(0);
    expect(log.days.every((d) => d.sleep && d.meals.length === 0)).toBe(true);

    const [saved] = await call("/api/food/sleep", "PUT", {
      sessions: [],
      from: today,
      to: today,
    });
    expect(saved).toBe(200);
    const [, after] = await call<FoodDay>(
      `/api/food/day?date=${today}&tz_offset_minutes=${tzOffsetMinutes()}`,
    );
    expect(after.sleep).toBeNull();
  });
  it("keeps the watch's staged night over a longer stage-less guess, as the box does", async () => {
    const night = "2026-12-26";
    const at = (hm: string) => `${night}T${hm}:00Z`;
    const stages = [
      { start: at("04:23"), end: at("04:31"), stage: "awake" },
      { start: at("04:31"), end: at("07:00"), stage: "light" },
      { start: at("07:00"), end: at("07:20"), stage: "out_of_bed" },
      { start: at("07:20"), end: at("10:00"), stage: "deep" },
    ];
    await call("/api/food/sleep", "PUT", {
      sessions: [
        { id: "guess", night, start: at("04:14"), end: at("10:00"), stages: [] },
        { id: "watch", night, start: at("04:23"), end: at("10:00"), stages, source: "watch" },
      ],
      from: night,
      to: night,
    });
    const [, day] = await call<FoodDay>(`/api/food/day?date=${night}&tz_offset_minutes=0`);
    expect(day.sleep).toMatchObject({
      asleep_min: 149 + 160,
      awake_min: 28,
      sessions: 1,
      source: "watch",
    });
  });
  it("keeps a stage-less whole night over a watch that died early, as the box does", async () => {
    const night = "2026-12-20";
    const at = (hm: string) => `${night}T${hm}:00Z`;
    await call("/api/food/sleep", "PUT", {
      sessions: [
        { id: "phone", night, start: at("04:00"), end: at("11:00"), stages: [], source: "phone" },
        {
          id: "dead",
          night,
          start: at("04:30"),
          end: at("06:30"),
          stages: [{ start: at("04:30"), end: at("06:30"), stage: "deep" }],
          source: "watch",
        },
      ],
      from: night,
      to: night,
    });
    const [, day] = await call<FoodDay>(`/api/food/day?date=${night}&tz_offset_minutes=0`);
    expect(day.sleep).toMatchObject({ asleep_min: 420, sessions: 1, source: "phone" });
  });
});
