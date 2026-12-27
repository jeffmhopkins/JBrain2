import { describe, expect, it } from "vitest";
import { localDate, tzOffsetMinutes } from "../food/format";
import type { Favourite, FoodDay, FoodLog, Meal } from "../food/types";
import { mockFood } from "./mockFood";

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
