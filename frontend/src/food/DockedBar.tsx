// The docked bar (FOOD_TRACKER_PLAN.md F4; binding mock docs/mocks/food-tracker/health-tabs/
// logging-flow.html frame 3, the owner's pick): four labelled columns across a full-width glass
// bar, Photo filled as the action used most. It replaces F1's floating camera tile and Weight
// pill, which were two shapes at two heights with meals sliding under them.

import { CameraIcon, PencilIcon, ScaleIcon, StarIcon } from "../components/icons";

export function DockedBar({
  onWeight,
  onFavourites,
  onType,
  onPhoto,
  cue = false,
}: {
  onWeight: () => void;
  onFavourites: () => void;
  onType: () => void;
  onPhoto: () => void;
  /** Opened from the Food shortcut where the camera needs the owner's own tap. */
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
        Favourites
      </button>
      <button type="button" className="food-dock-btn" aria-label="Type a meal" onClick={onType}>
        <span className="food-dock-ico">
          <PencilIcon />
        </span>
        Type
      </button>
      <button
        type="button"
        className={`food-dock-btn food-dock-pri${cue ? " food-fab-cue" : ""}`}
        aria-label="Photograph a meal"
        onClick={onPhoto}
      >
        <span className="food-dock-ico">
          <CameraIcon />
        </span>
        Photo
      </button>
    </nav>
  );
}
