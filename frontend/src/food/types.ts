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
  /** The food table the estimate based this line on (F8b), and that row's name. */
  ref_source?: "usda" | "off" | null;
  ref_name?: string | null;
  /** The line as plated and the part of it left, once the meal's after photo scaled it down
   *  (F9): `grams` and `kcal` are then what was eaten. Null for a line eaten whole. */
  served_grams?: number | null;
  served_kcal?: number | null;
  left_share?: number | null;
}

export interface Meal {
  id: string;
  note_id: string;
  eaten_at: string;
  meal_label: MealLabel;
  note_text: string | null;
  status: MealStatus;
  photo_attachment_id: string | null;
  /** Every picture of the meal, the first (`photo_attachment_id`) first. Absent from a box
   *  before the composer took several. */
  photo_attachment_ids?: string[];
  kcal: number | null;
  protein_g: number | null;
  carbs_g: number | null;
  fat_g: number | null;
  items: FoodItem[];
  /** Null while the meal waits for Approve and log (F4): it counts in no total until then. */
  approved_at: string | null;
  /** How the estimate was worked out (F8b): the model's reasoning and its lookups, live while
   *  estimating and kept afterwards. Null in a list of meals, which leaves it out; empty for
   *  a meal counted before it existed. */
  analysis?: string | null;
  /** False once its note carries clarification answers, or a waiting meal moved out of the
   *  food log: the box refuses a retext (409), so the sheet offers none. */
  note_editable?: boolean;
  /** Logged from a favorite, or the meal a favorite was made from: Today marks it with a star. */
  favourite?: boolean;
  /** That favorite, while it exists (the box clears it when the favorite is deleted). */
  favourite_id?: string | null;
  /** Which estimate `analysis` belongs to; a retext or Try again starts another. Absent from an
   *  older box. */
  estimate_run?: number;
  /** The picture of what was left (F9), never one of `photo_attachment_ids`, and the box's
   *  pass over it. Absent from an older box; null with no after photo. */
  after_photo_attachment_id?: string | null;
  leftovers_status?: MealStatus | null;
  /** The model's sentence on what it saw left. */
  leftovers_note?: string | null;
  /** What the owner said they ate or left, sent with the after photo. */
  after_note?: string | null;
  /** The owner's correction of the counted meal in words ("I used turkey, not beef"), the
   *  box's recount from it, and its sentence on what changed (F9b). The meal keeps its count
   *  until the new lines land. Absent from an older box; null when never adjusted. */
  adjust_status?: AdjustStatus | null;
  adjust_text?: string | null;
  adjust_note?: string | null;
  /** While `proposed`: what approving the correction would do (F9c). Nothing on the meal
   *  changes until the owner approves it. */
  adjust_proposal?: AdjustProposal | null;
  /** How much the owner scaled every line by together (F9d): 1 as counted. Absent from an
   *  older box. */
  portion?: number;
}

/** A correction's pass also waits, `proposed`, for the owner's approval. */
export type AdjustStatus = MealStatus | "proposed";

export interface AdjustProposal {
  items: {
    name: string;
    grams: number;
    kcal: number;
    protein_g: number;
    carbs_g: number;
    fat_g: number;
    change: "same" | "changed" | "new";
  }[];
  /** The lines approving it would drop, by name. */
  removed: string[];
  kcal: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
}

/** The owner's own last 7 complete days at this hour (box `food/typical.py`): never a goal. */
export interface Typical {
  avg: number;
  lo: number;
  hi: number;
  /** How many of those days had any; a day with nothing logged is unknown, so left out. */
  days: number;
  /** Burned only: whole-day totals scaled to the hour, since Health Connect sends one a day. */
  scaled: boolean;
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
  /** The newest weigh-in on or before this day (`last_weight` is the newest of all); absent from a
   *  box older than it. */
  weight_latest?: WeightEntry | null;
  /** Total calories burned that day (resting included), from Health Connect; null when the
   *  phone has sent none. */
  burned_kcal: number | null;
  /** That day's meals still waiting for approval: shown as Needs review, in no total. */
  needs_review: Meal[];
  /** Last night, the night that ended this day (F5); absent or null when the phone sent none. */
  sleep?: Night | null;
  /** The day's resting heart rate, from the watch; absent or null when none was sent. */
  resting_bpm?: number | null;
  /** Heart rate from bed to wake of `sleep`, a slice at a time, for the night sheet's line. */
  heart_samples?: HeartSample[];
  /** The last 7 complete days by `typical_at` (local "HH:MM") on the owner's today, else
   *  those days whole; absent or null with no such days. */
  typical_eaten?: Typical | null;
  typical_burned?: Typical | null;
  typical_at?: string | null;
  /** The 7 nights and resting rates before this day, beside the sleep card's figures. */
  asleep_avg7?: number | null;
  resting_avg7?: number | null;
}

/** Health Connect's sleep stages, by the box's names. */
export type SleepStage =
  | "awake"
  | "sleeping"
  | "out_of_bed"
  | "light"
  | "deep"
  | "rem"
  | "awake_in_bed"
  | "unknown";

export interface StageSpan {
  start: string;
  end: string;
  stage: SleepStage;
}

/** One local night, the date the owner woke: every session that ended that day summed, a nap as
 *  one more session, the same sleep from two apps once. Bed, wake and `stages` are the longest
 *  session's. */
export interface Night {
  night: string;
  start_at: string;
  end_at: string;
  asleep_min: number;
  awake_min: number;
  light_min: number;
  deep_min: number;
  rem_min: number;
  sessions: number;
  stages: StageSpan[];
  source: string | null;
}

/** A Health Connect sleep session as the bridge reads it and PUT /api/food/sleep takes it. */
export interface SleepSession {
  id: string;
  night: string;
  start: string;
  end: string;
  stages: StageSpan[];
  source?: string;
}

/** One local day's heart rate, as the bridge reads it and PUT /api/food/heart takes it. */
export interface HeartDay {
  date: string;
  resting?: number;
  min?: number;
  avg?: number;
  max?: number;
  /** `[epoch second, bpm]` one-minute averages; absent when the phone read none, which leaves
   *  the box's as they were. */
  samples?: [number, number][];
}

/** One slice of heart rate, at the slice's start. */
export interface HeartSample {
  at: string;
  bpm: number;
}

/** A day's heart rate for the heart sheet: its figures and every slice, midnight to midnight. */
export interface HeartLine {
  date: string;
  resting_bpm: number | null;
  min_bpm: number | null;
  avg_bpm: number | null;
  max_bpm: number | null;
  samples: HeartSample[];
}

export interface NewMeal {
  clientId: string;
  /** Up to MAX_MEAL_PHOTOS pictures, the first the meal's own (its time and thumbnail). */
  photos?: Blob[];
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
  /** Minutes asleep on the night that ended this day; absent or null with none on record. */
  asleep_min?: number | null;
  /** That night's minutes in each stage, for the night sheet's comparison. */
  deep_min?: number | null;
  light_min?: number | null;
  rem_min?: number | null;
  awake_min?: number | null;
  resting_bpm?: number | null;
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
  sleep?: Night | null;
  resting_bpm?: number | null;
}

/** The Log tab's page: whole days, newest first; `next_before` reads further back. */
export interface FoodLog {
  days: LogDay[];
  next_before: string | null;
}

export type LogKind = "meal" | "weight" | "review" | "sleep";

export interface WeightPatch {
  value?: number;
  unit?: WeightUnit;
  measured_at?: string;
}

/** One of the box's public food tables (F8a) and where its download stands. */
export interface FoodRefSource {
  id: "usda" | "off";
  title: string;
  licence: string;
  size_bytes: number;
  state: "idle" | "downloading" | "importing" | "ready" | "failed";
  bytes_done: number;
  bytes_total: number;
  rows: number;
  release: string;
  error: string;
  finished_at: string | null;
}

/** One frame of a meal estimate's live reasoning (GET /api/food/meals/{id}/live). A delta's
 *  `offset` is where its text starts in the whole account, so a repeat or a gap shows. */
export type MealLiveEvent =
  | { type: "snapshot"; run: number; text: string }
  | { type: "delta"; run: number | null; offset: number; text: string }
  | { type: "end" }
  | { type: "unavailable" };
