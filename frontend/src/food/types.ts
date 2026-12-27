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
  /** Null while the meal waits for Approve and log (F4): it counts in no total until then. */
  approved_at: string | null;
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
  /** That day's meals still waiting for approval: shown as Needs review, in no total. */
  needs_review: Meal[];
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
  /** Added as typed, never matched to a usual: the review sheet's own placeholder lines. */
  plain?: boolean;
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

export interface FavouriteItem {
  position: number;
  name: string;
  grams: number;
  kcal: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
}

/** A whole named meal, logged again in one tap (F4). */
export interface Favourite {
  id: string;
  name: string;
  kcal: number;
  times_used: number;
  last_used_at: string | null;
  items: FavouriteItem[];
}

export interface LogDay {
  date: string;
  meals: Meal[];
  weights: WeightEntry[];
  burned_kcal: number | null;
}

/** The Log tab's page: whole days, newest first; `next_before` reads further back. */
export interface FoodLog {
  days: LogDay[];
  next_before: string | null;
}

export type LogKind = "meal" | "weight" | "review";

export interface WeightPatch {
  value?: number;
  unit?: WeightUnit;
  measured_at?: string;
}
