// The stand-in for a meal photo: an outline glyph on a tile tinted by what kind of food it is,
// the way entity-type discs are tinted by type (DESIGN.md "Food icons"). Decorative: the
// meal's name sits beside it, so it says nothing to a screen reader.

import { createElement } from "react";
import { FOOD_GLYPHS, type FoodIconCategory, type FoodIconId } from "./foodIconArt";

const CLASS: Record<FoodIconCategory, string> = {
  drink: "food-ico-drink",
  breakfast: "food-ico-breakfast",
  meal: "food-ico-meal",
  sweet: "food-ico-sweet",
  produce: "food-ico-produce",
};

export function FoodIcon({
  id,
  className,
  size = 24,
}: {
  id: FoodIconId;
  /** The tile's box (size, radius), shared with the photo it stands in for. */
  className: string;
  size?: number;
}) {
  const glyph = FOOD_GLYPHS[id];
  return (
    <span
      className={`${className} food-ico ${CLASS[glyph.cat]}`}
      data-food-icon={id}
      aria-hidden="true"
    >
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        {glyph.nodes.map((n, i) => createElement(n.t, { key: i, ...n.a }))}
      </svg>
    </span>
  );
}
