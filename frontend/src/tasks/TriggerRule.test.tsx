import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { RuleGroup } from "../api/client";
import { RuleBlocks, readBack, tidyRule } from "./TriggerRule";

const name = (id: string) => (id === "keys" ? "Keys" : "the Tile");
const MORNINGS: RuleGroup = {
  all: [
    { kind: "days", days: [3, 4, 5] },
    { kind: "between", from: "05:00", until: "12:00" },
    { kind: "tile", tile: "keys", is: "behind" },
  ],
};

describe("readBack", () => {
  it("reads the owner's example as one sentence", () => {
    expect(readBack("exit", "Home", null, MORNINGS, name)).toBe(
      "Runs when I leave Home, only if it's Wednesday to Friday and it's between 5 AM and 12 PM and Keys stays behind.",
    );
  });

  it("reads a Tile as who moves, an any group, and no rule", () => {
    const rule: RuleGroup = {
      all: [
        {
          any: [
            { kind: "days", days: [0, 6] },
            { kind: "tile", tile: "keys", is: "with_me" },
          ],
        },
      ],
    };
    expect(readBack("enter", "Work", "Wallet", rule, name)).toBe(
      "Runs when Wallet arrives at Work, only if (it's the weekend or Keys comes with me).",
    );
    expect(readBack("enter", null, null, null, name)).toBe("Runs when I arrive at a place.");
  });
});

describe("tidyRule", () => {
  it("drops empty groups and an empty rule", () => {
    expect(tidyRule({ all: [{ any: [] }] })).toBeNull();
    expect(tidyRule({ any: [{ kind: "days", days: [1] }, { all: [] }] })).toEqual({
      any: [{ kind: "days", days: [1] }],
    });
  });
});

describe("RuleBlocks", () => {
  function mount(rule: RuleGroup | null) {
    const onChange = vi.fn();
    render(
      <RuleBlocks
        rule={rule}
        onChange={onChange}
        tiles={[{ id: "keys", name: "Keys" } as never]}
        transition="exit"
        place={{ place_entity_id: "home", name: "Home" } as never}
        who={null}
      />,
    );
    return onChange;
  }

  it("adds a days piece from the menu", () => {
    const onChange = mount(null);
    fireEvent.click(screen.getByRole("button", { name: "+ Add a condition" }));
    fireEvent.click(screen.getByRole("button", { name: "Days" }));
    expect(onChange).toHaveBeenCalledWith({ all: [{ kind: "days", days: [1, 2, 3, 4, 5] }] });
  });

  it("toggles a day, switches the group to any, and removes a piece", () => {
    const onChange = mount(MORNINGS);
    fireEvent.click(screen.getByRole("button", { name: "Monday" }));
    expect(onChange.mock.calls[0]?.[0].all[0]).toEqual({ kind: "days", days: [1, 3, 4, 5] });
    fireEvent.click(screen.getByRole("button", { name: "Any of these" }));
    expect(onChange.mock.calls[1]?.[0]).toHaveProperty("any");
    fireEvent.click(screen.getByRole("button", { name: "Remove a tile" }));
    expect(onChange.mock.calls[2]?.[0].all).toHaveLength(2);
    expect(screen.getByText(/Keys stays behind/)).toBeInTheDocument();
  });
});
