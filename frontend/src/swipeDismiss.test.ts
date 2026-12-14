import { describe, expect, it } from "vitest";
import { swipeDismisses } from "./swipeDismiss";

describe("swipe-down dismiss", () => {
  it("never closes the RPG, whose story scrolls inside its own stream", () => {
    expect(swipeDismisses("rpg")).toBe(false);
  });

  it("never closes Music, whose player scrubs by drag", () => {
    expect(swipeDismisses("music")).toBe(false);
  });

  it("leaves the maps to their own drags", () => {
    expect(swipeDismisses("graph")).toBe(false);
    expect(swipeDismisses("location")).toBe(false);
  });

  it("still closes an ordinary card", () => {
    expect(swipeDismisses("ops")).toBe(true);
  });
});
