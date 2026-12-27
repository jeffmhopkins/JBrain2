// Fixtures the Food & weight tests share.

import type { FoodDay, FoodItem, Meal } from "./types";

export function item(over: Partial<FoodItem> & Pick<FoodItem, "id" | "name">): FoodItem {
  return {
    position: 0,
    grams: 100,
    kcal: 100,
    protein_g: 1,
    carbs_g: 1,
    fat_g: 1,
    source: "model",
    ...over,
  };
}

export function lunch(over: Partial<Meal> = {}): Meal {
  const items = [
    item({ id: "i-sausage", name: "Sausage, sliced", position: 0, grams: 130, kcal: 430 }),
    item({ id: "i-almonds", name: "Almonds", position: 1, grams: 35, kcal: 205 }),
    item({ id: "i-grapes", name: "Grapes", position: 2, grams: 100, kcal: 70 }),
    item({ id: "i-melon", name: "Cantaloupe", position: 3, grams: 100, kcal: 35 }),
  ];
  return {
    id: "m-lunch",
    note_id: "n-lunch",
    eaten_at: new Date(new Date().setHours(12, 29, 0, 0)).toISOString(),
    meal_label: "lunch",
    note_text: null,
    status: "ready",
    photo_attachment_id: "att-lunch",
    kcal: 740,
    protein_g: 28,
    carbs_g: 38,
    fat_g: 54,
    items,
    approved_at: new Date(new Date().setHours(12, 30, 0, 0)).toISOString(),
    ...over,
  };
}

export function foodDay(over: Partial<FoodDay> = {}): FoodDay {
  return {
    date: "",
    meals: [],
    totals: { kcal: 0, protein_g: 0, carbs_g: 0, fat_g: 0 },
    weight: null,
    weight_avg7: null,
    kcal_avg28: null,
    last_weight: null,
    burned_kcal: null,
    needs_review: [],
    ...over,
  };
}
