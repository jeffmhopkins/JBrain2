// Favorites (FOOD_TRACKER_PLAN.md F4; logging-flow.html "Make a favorite" and "Favourites").
// A favorite is a whole named meal: made from a logged meal by its star or a long press, and
// logged again in one tap with no review, because its count was approved once already. Undo
// on its row's Logged chip covers a mis-tap.

import { useState } from "react";
import { Sheet } from "../components/Sheet";
import { MoreIcon, SearchIcon, StarIcon } from "../components/icons";
import { kcalText, mealTitle } from "./format";
import type { Favourite, Meal } from "./types";

export function MakeFavouriteSheet({
  meal,
  onClose,
  onSave,
}: {
  meal: Meal;
  onClose: () => void;
  onSave: (name: string) => Promise<void>;
}) {
  const [name, setName] = useState(mealTitle(meal).slice(0, 80));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const items = [...meal.items].sort((a, b) => a.position - b.position);
  return (
    <Sheet title="Make a favorite" onClose={onClose}>
      <div className="food-fav">
        <div className="food-items">
          {items.map((i) => (
            <div key={i.id} className="food-item food-item-static">
              <span className="food-item-nm">
                {i.name}
                <span className="food-item-g">
                  {i.grams === null ? "" : `${Math.round(i.grams)} g`}
                </span>
              </span>
              <span className="food-item-k">{kcalText(i.kcal)}</span>
            </div>
          ))}
        </div>
        <label className="food-lab" htmlFor="food-fav-name">
          Name
        </label>
        <input
          id="food-fav-name"
          className="food-input"
          maxLength={80}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <p className="food-hint">
          {kcalText(meal.kcal)} kcal · one tap logs it again, and typing its name offers it
        </p>
        {error && (
          <p className="food-error-line" role="alert">
            {error}
          </p>
        )}
        <button
          type="button"
          className="food-btn food-btn-primary food-btn-block"
          disabled={busy || name.trim() === ""}
          onClick={() => {
            setBusy(true);
            setError(null);
            onSave(name.trim()).catch((e: unknown) => {
              setError(e instanceof Error ? e.message : String(e));
              setBusy(false);
            });
          }}
        >
          <StarIcon size={16} filled /> Save favorite
        </button>
      </div>
    </Sheet>
  );
}

export function FavouritesSheet({
  favourites,
  onClose,
  onLog,
  onRename,
  onDelete,
}: {
  favourites: Favourite[];
  onClose: () => void;
  onLog: (favourite: Favourite) => Promise<void>;
  onRename: (favourite: Favourite, name: string) => Promise<void>;
  onDelete: (favourite: Favourite) => Promise<void>;
}) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<{ id: string; name: string } | null>(null);
  const [armed, setArmed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const q = query.trim().toLowerCase();
  const shown = favourites.filter((f) => !q || f.name.toLowerCase().includes(q));

  async function run(act: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await act();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Sheet title="Favorites" onClose={onClose}>
      <div className="food-fav">
        {favourites.length === 0 ? (
          <p className="food-hint">
            No favorites yet. Hold a logged meal, or tap its star, to save it under a name.
          </p>
        ) : (
          <>
            <div className="food-search">
              <SearchIcon size={16} />
              <input
                className="food-input"
                aria-label="Search favorites"
                placeholder="Search by name"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>
            <div className="food-items">
              {shown.map((f) =>
                renaming?.id === f.id ? (
                  <div key={f.id} className="food-fav-rename">
                    <input
                      className="food-input"
                      aria-label="New name"
                      maxLength={80}
                      // biome-ignore lint/a11y/noAutofocus: the owner asked to rename it.
                      autoFocus
                      value={renaming.name}
                      onChange={(e) => setRenaming({ id: f.id, name: e.target.value })}
                    />
                    <button
                      type="button"
                      className="food-btn food-btn-primary"
                      disabled={busy || renaming.name.trim() === ""}
                      onClick={() =>
                        void run(async () => {
                          await onRename(f, renaming.name.trim());
                          setRenaming(null);
                          setOpen(null);
                        })
                      }
                    >
                      Save
                    </button>
                  </div>
                ) : (
                  <div key={f.id} className="food-fav-row">
                    <button
                      type="button"
                      className="food-item"
                      disabled={busy}
                      onClick={() => void run(() => onLog(f))}
                    >
                      <span className="food-item-nm">
                        {f.name}
                        <span className="food-item-g">
                          {f.items.length} {f.items.length === 1 ? "item" : "items"} · logged{" "}
                          {f.times_used} {f.times_used === 1 ? "time" : "times"}
                        </span>
                      </span>
                      <span className="food-item-k">{kcalText(f.kcal)}</span>
                    </button>
                    <button
                      type="button"
                      className="food-day-btn"
                      aria-label={`More for ${f.name}`}
                      aria-expanded={open === f.id}
                      onClick={() => setOpen((o) => (o === f.id ? null : f.id))}
                    >
                      <MoreIcon />
                    </button>
                    {open === f.id && (
                      <div className="food-fav-acts">
                        <button
                          type="button"
                          className="food-btn"
                          onClick={() => setRenaming({ id: f.id, name: f.name })}
                        >
                          Rename
                        </button>
                        <button
                          type="button"
                          className={`food-btn food-btn-danger${armed === f.id ? " armed" : ""}`}
                          disabled={busy}
                          onBlur={() => setArmed(null)}
                          onClick={() => {
                            if (armed !== f.id) {
                              setArmed(f.id);
                              return;
                            }
                            void run(() => onDelete(f));
                          }}
                        >
                          {armed === f.id ? "Tap again to delete" : "Delete"}
                        </button>
                      </div>
                    )}
                  </div>
                ),
              )}
            </div>
            <p className="food-hint">Most used first · one tap logs it now, with Undo</p>
          </>
        )}
        {error && (
          <p className="food-error-line" role="alert">
            {error}
          </p>
        )}
      </div>
    </Sheet>
  );
}
