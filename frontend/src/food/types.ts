// The /api/food wire shapes (docs/plans/FOOD_TRACKER_PLAN.md §5), in one place: the client,
// the mock and the screens all read these, so a contract change is one edit.

export type MealLabel = "breakfast" | "lunch" | "dinner" | "snack";
export type MealStatus = "estimating" | "ready" | "failed";
export type ItemSource = "model" | "usual" | "owner";
export type WeightUnit = "lb" | "kg";

export interface FoodItem {
  id: string;
  position: number;
  name: string;
  grams: number | null;
  kcal: number | null;
  protein_g: number | null;
  carbs_g: number | null;
  fat_g: number | null;
  source: ItemSource;
}

export interface Meal {
  id: string;
  note_id: string;
  eaten_at: string;
  meal_label: MealLabel;
  note_text: string | null;
  status: MealStatus;
  photo_attachment_id: string | null;
  kcal: number | null;
  protein_g: number | null;
  carbs_g: number | null;
  fat_g: number | null;
  items: FoodItem[];
}

export interface WeightEntry {
  id: string;
  note_id: string;
  measured_at: string;
  value: number;
  unit: WeightUnit;
}

export interface FoodTotals {
  kcal: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
}

export interface FoodDay {
  date: string;
  meals: Meal[];
  totals: FoodTotals;
  weight: WeightEntry | null;
  weight_avg7: number | null;
  kcal_avg28: number | null;
  last_weight: WeightEntry | null;
  /** Total calories burned that day (resting included), from Health Connect; null when the
   *  phone has sent none. */
  burned_kcal: number | null;
}

export interface NewMeal {
  clientId: string;
  photo?: Blob;
  note?: string;
  eatenAt?: string;
  tzOffsetMinutes: number;
}

export interface ItemPatch {
  grams?: number;
  name?: string;
  kcal?: number;
  remember?: boolean;
}

export interface NewItem {
  name: string;
  grams?: number;
  kcal?: number;
}

export interface NewWeight {
  client_id: string;
  value: number;
  unit: WeightUnit;
  measured_at?: string;
}

export interface TrendDay {
  date: string;
  /** Null on a day with no finished estimate: unknown, not "ate nothing". */
  kcal: number | null;
  meals: number;
  protein_g: number | null;
  carbs_g: number | null;
  fat_g: number | null;
  burned_kcal: number | null;
}

export interface AveragePoint {
  date: string;
  value: number;
}

export interface FoodTrends {
  days: TrendDay[];
  weights: WeightEntry[];
  weight_avg7: AveragePoint[];
  unit: WeightUnit;
}

/** One local day's total calories burned, as Health Connect and PUT /api/food/burned carry it. */
export interface BurnedDay {
  date: string;
  kcal: number;
}
