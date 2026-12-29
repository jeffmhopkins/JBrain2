// The docked bar (FOOD_TRACKER_PLAN.md F4; binding mock docs/mocks/food-tracker/health-tabs/
// logging-flow.html frame 3, the owner's pick): three labeled columns across a full-width glass
// bar. It replaces F1's floating camera tile and Weight pill, which were two shapes at two heights
// with meals sliding under them. Add, filled, is the one way into a meal: photos start from the
// composer's own Camera, beside the words (owner, 2026-12-29: "get rid of the camera button ...
// that way I can actually type what I want easier").

import { PlusIcon, ScaleIcon, StarIcon } from "../components/icons";

export function DockedBar({
  onWeight,
  onFavourites,
  onAdd,
  cue = false,
}: {
  onWeight: () => void;
  onFavourites: () => void;
  onAdd: () => void;
  /** Opened from the Food shortcut where the camera needs the owner's own tap: Add is it. */
  cue?: boolean;
}) {
  return (
    <nav className="food-dock" aria-label="Log">
      <button type="button" className="food-dock-btn" onClick={onWeight}>
        <span className="food-dock-ico">
          <ScaleIcon />
        </span>
        Weight
      </button>
      <button type="button" className="food-dock-btn" onClick={onFavourites}>
        <span className="food-dock-ico">
          <StarIcon />
        </span>
        Favorites
      </button>
      <button
        type="button"
        className={`food-dock-btn food-dock-pri${cue ? " food-fab-cue" : ""}`}
        aria-label="Add a meal"
        onClick={onAdd}
      >
        <span className="food-dock-ico">
          <PlusIcon />
        </span>
        Add
      </button>
    </nav>
  );
}
