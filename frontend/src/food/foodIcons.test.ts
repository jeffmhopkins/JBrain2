import { describe, expect, it } from "vitest";
import { FOOD_GLYPHS } from "./foodIconArt";
import { FOOD_ICON_IDS, iconForMeal, iconForName } from "./foodIcons";
import { item } from "./testMeals";

describe("iconForName", () => {
  it.each([
    ["black coffee", "coffee"],
    ["Nestlé hazelnut coffee creamer", "milk"],
    ["shrimp enchiladas with cheese sauce", "wrap"],
    ["spiced shortbread cookie", "cookie"],
    ["chicken sandwich", "sandwich"],
    ["apple juice", "soda"],
    ["apple pie", "cake"],
    ["vanilla ice cream", "icecream"],
    ["frozen yogurt", "icecream"],
    ["greek yogurt", "yogurt"],
    ["mac and cheese", "pasta"],
    ["grilled cheese", "sandwich"],
    ["two eggs with toast", "egg"],
    ["salt and vinegar chips", "chips"],
    ["sweet and sour chicken", "chicken"],
    ["Ben & Jerry's ice cream", "icecream"],
    ["peanut butter & jelly sandwich", "sandwich"],
    ["ice cream sandwich", "icecream"],
    ["crab cakes", "shrimp"],
    ["chicken pot pie", "meal"],
    ["root beer", "soda"],
    ["hot chocolate", "milk"],
    ["Corn Flakes", "cereal"],
    ["fish and chips", "fish"],
    ["whiskey and coke", "cocktail"],
    ["red pepper flakes", null],
    ["a cup of (green) tea", "tea"],
    ["strawberries", "berries"],
    ["blueberry", "berries"],
    ["French fries", "fries"],
    ["hot dogs", "hotdog"],
    ["almond milk latte", "coffee"],
    ["chicken noodle soup", "soup"],
    ["Caesar salad, grilled chicken", "salad"],
    ["peanut butter", "nuts"],
  ])("%s is %s", (name, id) => {
    expect(iconForName(name)).toBe(id);
  });

  it("knows only whole words", () => {
    // "tea" inside "steak", "pie" inside "piece", "ham" inside "shampoo".
    expect(iconForName("steak")).toBe("steak");
    expect(iconForName("a piece")).toBeNull();
    expect(iconForName("shampoo")).toBeNull();
    expect(iconForName("Mystery item")).toBeNull();
  });
});

describe("iconForMeal", () => {
  it("leads with the first item that names a known food, in title order", () => {
    const items = [
      item({ id: "b", name: "Cheese sauce", position: 1 }),
      item({ id: "x", name: "Mystery", position: 0 }),
      item({ id: "a", name: "Shrimp enchiladas", position: 2 }),
    ];
    expect(iconForMeal({ items, note_text: null })).toBe("cheese");
  });

  it("falls back to what was typed, then to the plate", () => {
    expect(iconForMeal({ items: [], note_text: "a banana on the go" })).toBe("banana");
    expect(
      iconForMeal({ items: [item({ id: "x", name: "Mystery" })], note_text: "lunch out" }),
    ).toBe("meal");
    expect(iconForMeal({ items: [], note_text: null })).toBe("meal");
  });
});

describe("the set", () => {
  it("is 25 to 50 drawings, none of them empty", () => {
    expect(FOOD_ICON_IDS.length).toBeGreaterThanOrEqual(25);
    expect(FOOD_ICON_IDS.length).toBeLessThanOrEqual(50);
    for (const id of FOOD_ICON_IDS) {
      expect(FOOD_GLYPHS[id].nodes.length).toBeGreaterThan(0);
    }
  });
});
