import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetMockRpg, rpgRoute } from "../api/mockRpg";
import { closeTopModalLayer } from "../backLayers";
import { RpgScreen } from "../screens/RpgScreen";

// Everything around the table, driven through the dev:mock routes: the home lists with their
// swipe rails, a campaign, seat setup, downtime, a character and the intake.
const calls: { path: string; method: string; body: unknown }[] = [];
let refuse: ((path: string) => Response | null) | null = null;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

beforeEach(() => {
  resetMockRpg();
  calls.length = 0;
  refuse = null;
  vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
    const url = new URL(input, "http://box");
    const method = init?.method ?? "GET";
    const sent = init?.body;
    calls.push({
      path: url.pathname,
      method,
      body: typeof sent === "string" ? JSON.parse(sent) : null,
    });
    return refuse?.(url.pathname) ?? rpgRoute(url.pathname, method, url, init, json);
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

/** Swipes a row left so its rail shows. */
function swipe(row: HTMLElement) {
  const slide = row.closest(".swipe-slide") as HTMLElement;
  fireEvent.touchStart(slide, { touches: [{ clientX: 300, clientY: 10 }] });
  fireEvent.touchMove(slide, { touches: [{ clientX: 200, clientY: 10 }] });
  fireEvent.touchMove(slide, { touches: [{ clientX: 60, clientY: 10 }] });
  fireEvent.touchEnd(slide, { touches: [] });
}

async function home() {
  render(<RpgScreen />);
  return {
    games: await screen.findByLabelText("Games"),
    campaigns: await screen.findByLabelText("Campaigns"),
    characters: await screen.findByLabelText("Characters"),
  };
}

describe("RPG home", () => {
  it("puts what waits on the owner first and lists campaigns and characters", async () => {
    const { campaigns, characters } = await home();
    expect(await screen.findByText("Your move")).toBeTruthy();
    expect(await within(campaigns).findByText("The Magpie's debt")).toBeTruthy();
    expect(await within(characters).findByText("Rook · Pilot")).toBeTruthy();
  });

  it("archives a campaign from its rail, and brings it back from the archive", async () => {
    const { campaigns } = await home();
    swipe(await within(campaigns).findByText("The Magpie's debt"));
    await act(async () => {
      fireEvent.click(within(campaigns).getByRole("button", { name: /archive/ }));
    });
    expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ archived: true });
    await waitFor(() => expect(within(campaigns).queryByText("The Magpie's debt")).toBeNull());

    fireEvent.click(screen.getByRole("button", { name: "Archived · 1" }));
    swipe(await within(campaigns).findByText("The Magpie's debt"));
    await act(async () => {
      fireEvent.click(within(campaigns).getByRole("button", { name: /unarchive/ }));
    });
    await waitFor(() => expect(within(campaigns).queryByText("The Magpie's debt")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Active" }));
    expect(await within(campaigns).findByText("The Magpie's debt")).toBeTruthy();
  });

  it("renames a campaign from its rail", async () => {
    const { campaigns } = await home();
    swipe(await within(campaigns).findByText("The Magpie's debt"));
    fireEvent.click(within(campaigns).getByRole("button", { name: /rename/ }));
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "The Magpie's dues" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
    });
    expect(await within(campaigns).findByText("The Magpie's dues")).toBeTruthy();
  });

  it("arms a delete first and does it on the second tap", async () => {
    const { characters } = await home();
    swipe(await within(characters).findByText("Vex · Pilot"));
    fireEvent.click(within(characters).getByRole("button", { name: /delete/ }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await act(async () => {
      fireEvent.click(within(characters).getByRole("button", { name: "sure?" }));
    });
    expect(calls.find((c) => c.method === "DELETE")?.path).toBe("/api/rpg/characters/4");
    await waitFor(() => expect(within(characters).queryByText("Vex · Pilot")).toBeNull());
  });

  it("says why a campaign with a game still running will not delete", async () => {
    const { campaigns } = await home();
    swipe(await within(campaigns).findByText("Dust and debts"));
    fireEvent.click(within(campaigns).getByRole("button", { name: /delete/ }));
    await act(async () => {
      fireEvent.click(within(campaigns).getByRole("button", { name: "sure?" }));
    });
    expect(await screen.findByText("A game in this campaign is still being played.")).toBeTruthy();
  });

  it("pauses a game from its rail", async () => {
    const { games } = await home();
    swipe(await within(games).findByText("Dust and debts"));
    await act(async () => {
      fireEvent.click(within(games).getByRole("button", { name: /pause/ }));
    });
    expect(calls.some((c) => c.path.endsWith("/pause"))).toBe(true);
  });

  it("makes a campaign and opens it", async () => {
    await home();
    fireEvent.click(screen.getByRole("button", { name: "New campaign" }));
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Salt and static" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Create" }));
    });
    expect(await screen.findByText("Salt and static", { selector: ".rpg-head-t" })).toBeTruthy();
  });
});

describe("A campaign", () => {
  async function openMagpie() {
    const { campaigns } = await home();
    fireEvent.click(await within(campaigns).findByText("The Magpie's debt"));
    await screen.findByText("The Magpie's debt", { selector: ".rpg-head-t" });
  }

  it("sets the table and starts the job in the game screen", async () => {
    await openMagpie();
    fireEvent.click(screen.getByRole("button", { name: "Set the table" }));
    await screen.findByText("New game", { selector: ".rpg-head-t" });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Start the job" }));
    });
    const made = calls.find((c) => c.method === "POST" && c.path.endsWith("/games"));
    expect(made?.body).toMatchObject({ gm_persona: "game_master" });
    // The box creates a game in setup; the screen starts it, or nothing would ever play.
    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && /\/games\/\d+\/start$/.test(c.path))).toBe(
        true,
      ),
    );
    await waitFor(() => expect(document.querySelector(".rpg-game")).toBeTruthy());
    expect(await screen.findByText(/field of dead ships/)).toBeTruthy();
  });

  it("offers Start, not Pause, for a game that never started", async () => {
    await openMagpie();
    fireEvent.click(screen.getByRole("button", { name: "Set the table" }));
    await screen.findByText("New game", { selector: ".rpg-head-t" });
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", async (input: string, init?: RequestInit) =>
      String(input).endsWith("/start")
        ? new Response(JSON.stringify({ detail: "busy" }), { status: 503 })
        : real(input, init),
    );
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Start the job" }));
    });
    const start = await screen.findByRole("button", { name: "Start" });
    expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
    expect(await screen.findByText("busy")).toBeTruthy();
    vi.stubGlobal("fetch", real);
    await act(async () => {
      fireEvent.click(start);
    });
    expect(await screen.findByText(/field of dead ships/)).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Pause" })).toBeTruthy();
  });

  it("takes a downtime action for a crew member", async () => {
    await openMagpie();
    fireEvent.click(screen.getByRole("button", { name: "Downtime" }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getAllByRole("button", { name: /left/ })[0] as HTMLElement);
    const dt = await screen.findByRole("dialog");
    await act(async () => {
      fireEvent.click(within(dt).getAllByRole("button", { name: "Pick" })[0] as HTMLElement);
    });
    expect(calls.find((c) => c.path.endsWith("/downtime"))?.body).toMatchObject({
      action: "recover",
    });
  });
});

describe("Managing without a swipe", () => {
  it("opens a row's actions from its visible more button", async () => {
    const { campaigns } = await home();
    await within(campaigns).findByText("The Magpie's debt");
    fireEvent.click(
      within(campaigns).getByRole("button", { name: "Actions for The Magpie's debt" }),
    );
    expect(within(campaigns).getByRole("button", { name: /archive/ })).toBeTruthy();
  });

  it("renames a campaign from inside it, and keeps a refused delete's words", async () => {
    const { campaigns } = await home();
    fireEvent.click(await within(campaigns).findByText("Dust and debts"));
    await screen.findByText("Dust and debts", { selector: ".rpg-head-t" });
    fireEvent.click(screen.getByRole("button", { name: "Campaign actions" }));
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Dust and dues" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    });
    expect(await screen.findByText("Dust and dues", { selector: ".rpg-head-t" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Campaign actions" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Sure? Tap again" }));
    });
    expect(calls.find((c) => c.method === "DELETE")?.path).toBe("/api/rpg/campaigns/2");
    // Its game is still being played, so the box refuses and the words stay in the sheet.
    const sheet = screen.getByRole("dialog");
    expect(
      await within(sheet).findByText("A game in this campaign is still being played."),
    ).toBeTruthy();
  });

  it("deletes a character from its edit sheet and goes back", async () => {
    const { characters } = await home();
    fireEvent.click(await within(characters).findByText("Vex · Pilot"));
    await screen.findByText("Vex · Pilot", { selector: ".rpg-hero-name" });
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete Vex" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Sure? Tap again" }));
    });
    expect(calls.find((c) => c.method === "DELETE")?.path).toBe("/api/rpg/characters/4");
    expect(await screen.findByLabelText("Characters")).toBeTruthy();
  });

  it("exports a character as a backup and as a sheet", async () => {
    const { characters } = await home();
    fireEvent.click(await within(characters).findByText("Vex · Pilot"));
    const box = await screen.findByLabelText("Export Vex");
    fireEvent.click(within(box).getByRole("button", { name: "Backup (JSON)" }));
    expect(await within(box).findByText("Saved vex-fitd.json.")).toBeTruthy();
    fireEvent.click(within(box).getByRole("button", { name: "Sheet (Markdown)" }));
    expect(await within(box).findByText("Saved vex-fitd.md.")).toBeTruthy();
    expect(calls.map((c) => c.path)).toContain("/api/rpg/characters/4/export.md");
  });

  it("imports a backup as a new character and opens it", async () => {
    const backup = await (await fetch("/api/rpg/characters/4/export")).text();
    await home();
    await act(async () => {
      fireEvent.change(screen.getByLabelText("Character backup file"), {
        target: { files: [new File([backup], "vex.json", { type: "application/json" })] },
      });
    });
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/api/rpg/characters/import")?.method).toBe("POST"),
    );
    expect(await screen.findByText("Vex · Pilot", { selector: ".rpg-hero-name" })).toBeTruthy();
  });

  it("says why a file isn't a character it can import", async () => {
    await home();
    await act(async () => {
      fireEvent.change(screen.getByLabelText("Character backup file"), {
        target: { files: [new File(["{}"], "x.json", { type: "application/json" })] },
      });
    });
    expect(await screen.findByText("That isn't a character exported from JBrain.")).toBeTruthy();
  });
});

describe("Picking options", () => {
  async function openMagpie() {
    const { campaigns } = await home();
    fireEvent.click(await within(campaigns).findByText("The Magpie's debt"));
    await screen.findByText("The Magpie's debt", { selector: ".rpg-head-t" });
  }

  it("offers only the table's own game master, and crew seats only the allowed players", async () => {
    await openMagpie();
    fireEvent.click(screen.getByRole("button", { name: "Set the table" }));
    await screen.findByText("New game", { selector: ".rpg-head-t" });
    expect(await screen.findByText("Game master: Vesper")).toBeTruthy();
    // Seat 2 starts on a persona; its picker lists the players and never the GM.
    const played = screen.getByLabelText("Seat 2 persona");
    const offered = within(played)
      .getAllByRole("option")
      .map((o) => o.textContent);
    expect(offered).toEqual([
      "Played by Jerv",
      "Played by Minecraft_Dave",
      "Played by The character itself",
    ]);
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    const sheet = await screen.findByRole("dialog");
    const rows = within(sheet).getAllByRole("button", { pressed: true });
    expect(rows.map((r) => r.textContent)).toEqual(["VVesper"]);
    expect(within(sheet).queryByRole("button", { name: /Jerv|Minecraft_Dave/ })).toBeNull();
  });

  it("only offers how a seat plays once someone sits in it", async () => {
    await openMagpie();
    fireEvent.click(screen.getByRole("button", { name: "Set the table" }));
    await screen.findByText("New game", { selector: ".rpg-head-t" });
    expect(screen.getByRole("radiogroup", { name: "Seat 1 plays as" })).toBeTruthy();
    expect(screen.queryByRole("radiogroup", { name: "Seat 4 plays as" })).toBeNull();
    fireEvent.click(
      within(screen.getByRole("radiogroup", { name: "Seat 2 plays as" })).getByRole("radio", {
        name: "Empty",
      }),
    );
    expect(screen.queryByRole("radiogroup", { name: "Seat 2 plays as" })).toBeNull();
    const seat2 = screen.getByLabelText("Seat 2 character") as HTMLSelectElement;
    expect(seat2.value).toBe("");
    expect(document.activeElement).toBe(seat2);
  });

  it("opens a downtime action's fields in place and closes them again", async () => {
    await openMagpie();
    fireEvent.click(screen.getByRole("button", { name: "Downtime" }));
    const pick = await screen.findByRole("dialog");
    fireEvent.click(within(pick).getAllByRole("button", { name: /left/ })[0] as HTMLElement);
    const dt = await screen.findByRole("dialog");
    const train = within(dt).getByRole("button", { name: "Train options" });
    fireEvent.click(train);
    expect(train.getAttribute("aria-expanded")).toBe("true");
    expect(train.textContent).toBe("Close");
    expect(within(dt).getByLabelText("Track")).toBeTruthy();
    fireEvent.click(train);
    expect(within(dt).queryByLabelText("Track")).toBeNull();
  });

  it("folds the composer to its tabs while the build is typed by hand", async () => {
    await home();
    fireEvent.click(screen.getByRole("button", { name: "New character" }));
    fireEvent.click(await screen.findByRole("tab", { name: "Edit by hand" }));
    const input = screen.getByLabelText("Describe your character");
    expect(input.closest(".omnibox-body")?.hasAttribute("hidden")).toBe(true);
    fireEvent.click(screen.getByRole("tab", { name: "Describe" }));
    expect(input.closest(".omnibox-body")?.hasAttribute("hidden")).toBe(false);
  });

  it("names the playbook and ability selects by their labels, not their ⓘ", async () => {
    await home();
    fireEvent.click(screen.getByRole("button", { name: "New character" }));
    fireEvent.click(await screen.findByRole("tab", { name: "Edit by hand" }));
    expect((await screen.findByLabelText("Playbook")).tagName).toBe("SELECT");
    expect(screen.getByLabelText("Special ability").tagName).toBe("SELECT");
    fireEvent.click(screen.getByRole("button", { name: "About playbook" }));
    expect(screen.getByRole("dialog", { name: "Playbook" })).toBeTruthy();
  });

  it("says when no track is ready to advance", async () => {
    const { characters } = await home();
    fireEvent.click(await within(characters).findByText("Rook · Pilot"));
    await screen.findByText("Rook · Pilot", { selector: ".rpg-hero-name" });
    fireEvent.click(screen.getByRole("button", { name: "Advance" }));
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByText(/Nothing is ready yet/)).toBeTruthy();
    expect(
      (within(sheet).getAllByRole("button", { name: /Scan/ })[0] as HTMLButtonElement).disabled,
    ).toBe(true);
  });
});

describe("A refused campaign action", () => {
  it("keeps the refusal up after the campaign reloads", async () => {
    refuse = (path) =>
      path.endsWith("/choose") ? json({ detail: "The crew already chose a thread." }, 409) : null;
    const { campaigns } = await home();
    fireEvent.click(await within(campaigns).findByText("The Magpie's debt"));
    await screen.findByText("The Magpie's debt", { selector: ".rpg-head-t" });
    const choose = await screen.findByRole("button", { name: /Choose:/ });
    await act(async () => {
      fireEvent.click(choose);
    });
    expect(await screen.findByText("The crew already chose a thread.")).toBeTruthy();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(screen.getByText("The crew already chose a thread.")).toBeTruthy();
  });
});

describe("Making a character", () => {
  it("talks it through, then saves Jerv's proposal and opens the character", async () => {
    await home();
    fireEvent.click(screen.getByRole("button", { name: "New character" }));
    await waitFor(() =>
      expect(
        (screen.getByLabelText("Describe your character") as HTMLTextAreaElement).disabled,
      ).toBe(false),
    );
    const say = async (text: string) => {
      fireEvent.change(screen.getByLabelText("Describe your character"), {
        target: { value: text },
      });
      await act(async () => {
        fireEvent.click(screen.getByLabelText("Send"));
      });
    };
    await say("A salvage pilot who owes everyone");
    expect(await screen.findByText(/talk her way out/)).toBeTruthy();
    await say("She flies");
    expect(await screen.findByText("The GM proposes")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save Kit" }));
    });
    expect(await screen.findByText("Kit · Pilot", { selector: ".rpg-hero-name" })).toBeTruthy();
  });
});

describe("A character", () => {
  it("opens from the roster and saves an edit", async () => {
    const { characters } = await home();
    fireEvent.click(await within(characters).findByText("Rook · Pilot"));
    await screen.findByText("Rook · Pilot", { selector: ".rpg-hero-name" });
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Rook Vance" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
    });
    expect(calls.find((c) => c.method === "PUT")?.path).toBe("/api/rpg/characters/1");
    expect(
      await screen.findByText("Rook Vance · Pilot", { selector: ".rpg-hero-name" }),
    ).toBeTruthy();
  });
});

describe("New campaign without settings", () => {
  it("says why when the settings cannot be read", async () => {
    refuse = (path) =>
      path === "/api/rpg/settings" ? json({ detail: "No settings on this box." }, 503) : null;
    await home();
    fireEvent.click(screen.getByRole("button", { name: "New campaign" }));
    expect(await screen.findByText("No settings on this box.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Create" }) as HTMLButtonElement).disabled).toBe(
      true,
    );
  });
});

describe("Going back", () => {
  // The shell's top-bar chevron and the platform back gesture both pop the topmost back
  // layer, so each must climb ONE screen, not drop the owner out of the RPG.
  it("climbs setup → campaign → home one screen at a time", async () => {
    const { campaigns } = await home();
    fireEvent.click(await within(campaigns).findByText("The Magpie's debt"));
    await screen.findByText("The Magpie's debt", { selector: ".rpg-head-t" });
    fireEvent.click(screen.getByRole("button", { name: "Set the table" }));
    await screen.findByText("New game", { selector: ".rpg-head-t" });

    act(() => {
      expect(closeTopModalLayer()).toBe(true);
    });
    expect(await screen.findByText("The Magpie's debt", { selector: ".rpg-head-t" })).toBeTruthy();

    act(() => {
      expect(closeTopModalLayer()).toBe(true);
    });
    expect(await screen.findByLabelText("Campaigns")).toBeTruthy();
    // Home is the RPG's root: nothing of its own is left, so the shell closes the card.
    expect(closeTopModalLayer()).toBe(false);
  });
});
