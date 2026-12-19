import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type GeneratedMusicOut, type ShareItem, api } from "../api/client";
import {
  MusicLibrary,
  groupByTag,
  matchesQuery,
  sortTracks,
  tidyLyrics,
  trackName,
  withTags,
} from "./MusicLibrary";
import type { TrackPlayer } from "./MusicPlayer";

function track(over: Partial<GeneratedMusicOut>): GeneratedMusicOut {
  return {
    id: "t1",
    prompt: "derelict hull, metallic creaks",
    durationS: 90,
    bpm: 60,
    keyscale: "A minor",
    timesignature: "4",
    seed: 1,
    model: "ace-step-1.5-turbo",
    renderSeconds: 40,
    createdAt: "2026-12-14T10:00:00Z",
    lyrics: "",
    language: "en",
    mediaType: "audio/mpeg",
    loopBars: null,
    title: "",
    starred: false,
    tags: [],
    inLibrary: true,
    cover: false,
    ...over,
  };
}

// Newest first, as the server lists them.
const LIB = [
  track({ id: "c", prompt: "combat, drums", tags: ["boss", "combat"] }),
  track({ id: "b", prompt: "starport bustle", starred: true, tags: ["calm"] }),
  track({ id: "a", prompt: "ambient pads", title: "Zen garden" }),
];

function player(): TrackPlayer {
  return {
    now: { id: null, playing: false, t: 0, duration: null },
    audioRef: { current: null },
    toggle: vi.fn(),
    seek: vi.fn(),
    swap: vi.fn(),
    urlFor: vi.fn(),
    forget: vi.fn(),
    audioHandlers: {
      onTimeUpdate: vi.fn(),
      onLoadedMetadata: vi.fn(),
      onPlay: vi.fn(),
      onPause: vi.fn(),
      onEnded: vi.fn(),
    },
  };
}

function show(over: Partial<Parameters<typeof MusicLibrary>[0]> = {}) {
  const props = {
    tracks: LIB,
    player: player(),
    fresh: null,
    whenLabel: () => "today",
    onOpen: vi.fn(),
    onFiled: vi.fn(),
    onDelete: vi.fn(),
    ...over,
  };
  render(<MusicLibrary {...props} />);
  return props;
}

function names(): string[] {
  return screen
    .getAllByRole("button", { name: /^Open / })
    .map((b) => (b.getAttribute("aria-label") ?? "").replace(/^Open /, ""));
}

function openRail(name: string): HTMLElement {
  fireEvent.click(screen.getAllByRole("button", { name: `Actions for ${name}` })[0] as HTMLElement);
  return screen
    .getAllByRole("button", { name: `Open ${name}` })[0]
    ?.closest(".swipe-row") as HTMLElement;
}

describe("the library's order", () => {
  it("names a track by its title, else its style", () => {
    expect(trackName(LIB[2] as GeneratedMusicOut)).toBe("Zen garden");
    expect(trackName(LIB[0] as GeneratedMusicOut)).toBe("Combat · drums");
    expect(trackName({ title: "", prompt: " " })).toBe("Untitled track");
  });

  it("sorts by date as given, by name A to Z, and starred first", () => {
    expect(sortTracks(LIB, "date").map((t) => t.id)).toEqual(["c", "b", "a"]);
    expect(sortTracks(LIB, "name").map(trackName)).toEqual([
      "Combat · drums",
      "Starport bustle",
      "Zen garden",
    ]);
    expect(sortTracks(LIB, "starred").map((t) => t.id)).toEqual(["b", "c", "a"]);
  });

  it("groups by tag A to Z, a track under each of its tags, untagged last", () => {
    expect(groupByTag(LIB).map(([tag, ts]) => [tag, ts.map((t) => t.id)])).toEqual([
      ["boss", ["c"]],
      ["calm", ["b"]],
      ["combat", ["c"]],
      ["", ["a"]],
    ]);
  });
});

describe("the library's search and filters", () => {
  it("matches every word across name, style, tags and lyrics", () => {
    const t = track({ title: "Night drive", prompt: "creepy goth, female vocals", tags: ["boss"] });
    expect(matchesQuery(t, "goth VOCAL")).toBe(true);
    expect(matchesQuery(t, "night boss")).toBe(true);
    expect(matchesQuery(t, "goth jazz")).toBe(false);
    expect(matchesQuery(track({ lyrics: "the kettle sings" }), "kettle")).toBe(true);
    expect(matchesQuery(t, "  ")).toBe(true);
  });

  it("keeps the tracks carrying every picked tag", () => {
    expect(withTags(LIB, []).length).toBe(3);
    expect(withTags(LIB, ["combat"]).map((t) => t.id)).toEqual(["c"]);
    expect(withTags(LIB, ["combat", "calm"])).toEqual([]);
  });
});

describe("MusicLibrary", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("sorts by the picked order and remembers it", () => {
    show();
    expect(names()).toEqual(["Combat · drums", "Starport bustle", "Zen garden"]);
    fireEvent.click(screen.getByRole("button", { name: "Starred" }));
    expect(names()[0]).toBe("Starport bustle");
    expect(screen.getByRole("button", { name: "Starred" }).getAttribute("aria-pressed")).toBe(
      "true",
    );
    cleanup();
    show();
    expect(names()[0]).toBe("Starport bustle");
  });

  it("search narrows the rows, and an empty result offers to clear", () => {
    show();
    fireEvent.change(screen.getByLabelText("Search the library"), { target: { value: "zen" } });
    expect(names()).toEqual(["Zen garden"]);
    fireEvent.change(screen.getByLabelText("Search the library"), { target: { value: "jazz" } });
    expect(screen.getByText(/No tracks match/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Clear the search and filters" }));
    expect(names().length).toBe(3);
  });

  it("a tag filter shows only its tracks, and tapping it again shows all", () => {
    show();
    const calm = screen.getByRole("button", { name: "calm" });
    fireEvent.click(calm);
    expect(calm.getAttribute("aria-pressed")).toBe("true");
    expect(names()).toEqual(["Starport bustle"]);
    fireEvent.click(calm);
    expect(names().length).toBe(3);
  });

  it("the Tag sort shows a heading per tag", () => {
    show();
    fireEvent.click(screen.getByRole("button", { name: "Tag" }));
    const boss = screen.getByRole("region", { name: "boss" });
    expect(within(boss).getByRole("button", { name: "Open Combat · drums" })).toBeTruthy();
    expect(screen.getByRole("region", { name: "untagged" })).toBeTruthy();
  });

  it("play is its own button and the row opens the track", () => {
    const props = show();
    fireEvent.click(screen.getByRole("button", { name: "Play Zen garden" }));
    expect(props.player.toggle).toHaveBeenCalledWith(LIB[2]);
    fireEvent.click(screen.getByRole("button", { name: "Open Zen garden" }));
    expect(props.onOpen).toHaveBeenCalledWith(LIB[2]);
  });

  it("the rail stars a track", async () => {
    const starred = { ...(LIB[2] as GeneratedMusicOut), starred: true };
    const file = vi.spyOn(api, "fileGeneratedMusic").mockResolvedValue(starred);
    const props = show();
    const row = openRail("Zen garden");
    fireEvent.click(within(row).getByRole("button", { name: /^Star$/ }));
    await waitFor(() => expect(props.onFiled).toHaveBeenCalledWith(starred));
    expect(file).toHaveBeenCalledWith("a", { starred: true });
  });

  it("delete asks for a second tap", () => {
    const props = show();
    const row = openRail("Zen garden");
    fireEvent.click(within(row).getByRole("button", { name: /Delete/ }));
    expect(props.onDelete).not.toHaveBeenCalled();
    fireEvent.click(within(row).getByRole("button", { name: /tap again/ }));
    expect(props.onDelete).toHaveBeenCalledWith(LIB[2]);
  });

  it("names and tags a track, offering the tags already in use", async () => {
    const saved = { ...(LIB[2] as GeneratedMusicOut), title: "Calm one", tags: ["calm", "menu"] };
    const file = vi.spyOn(api, "fileGeneratedMusic").mockResolvedValue(saved);
    const props = show();
    fireEvent.click(within(openRail("Zen garden")).getByRole("button", { name: /Name & tags/ }));
    fireEvent.change(screen.getByLabelText("name"), { target: { value: " Calm one " } });
    fireEvent.click(screen.getByRole("button", { name: "Add tag calm" }));
    // A typed tag not yet added is still saved.
    fireEvent.change(screen.getByLabelText("New tag"), { target: { value: "  Menu " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(props.onFiled).toHaveBeenCalledWith(saved));
    expect(file).toHaveBeenCalledWith("a", { title: "Calm one", tags: ["calm", "menu"] });
  });

  it("removes a tag", async () => {
    const file = vi.spyOn(api, "fileGeneratedMusic").mockResolvedValue(LIB[0] as GeneratedMusicOut);
    show();
    fireEvent.click(
      within(openRail("Combat · drums")).getByRole("button", { name: /Name & tags/ }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Remove tag boss" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(file).toHaveBeenCalledWith("c", { title: "", tags: ["combat"] }));
  });

  it("shares a track at its JShare link and copies it", async () => {
    const item: ShareItem = {
      id: "s1",
      slug: "a".repeat(26),
      title: "Zen garden",
      kind: "audio",
      filename: "zen-garden.mp3",
      media_type: "audio/mpeg",
      size_bytes: 10,
      url: "https://box.example/s/aaaaaaaaaaaaaaaaaaaaaaaaaa/",
      created_at: "2026-12-14T10:00:00Z",
      last_viewed_at: null,
      view_count: 0,
    };
    const share = vi.spyOn(api, "shareGeneratedMusic").mockResolvedValue(item);
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    show();
    fireEvent.click(within(openRail("Zen garden")).getByRole("button", { name: /Share/ }));
    const link = (await screen.findByLabelText("Share link")) as HTMLInputElement;
    expect(link.value).toBe(item.url);
    expect(share).toHaveBeenCalledWith("a");
    fireEvent.click(screen.getByRole("button", { name: /Copy link/ }));
    await screen.findByText("Link copied");
    expect(writeText).toHaveBeenCalledWith(item.url);
  });

  it("says so when the box has no public address for the link", async () => {
    vi.spyOn(api, "shareGeneratedMusic").mockResolvedValue({
      id: "s1",
      slug: "a".repeat(26),
      title: "x",
      kind: "audio",
      filename: "x.mp3",
      media_type: "audio/mpeg",
      size_bytes: 1,
      url: "",
      created_at: "2026-12-14T10:00:00Z",
      last_viewed_at: null,
      view_count: 0,
    });
    show();
    fireEvent.click(within(openRail("Zen garden")).getByRole("button", { name: /Share/ }));
    await screen.findByText(/no public address/);
  });
});

describe("tidyLyrics", () => {
  it("folds a song double-spaced line by line, keeping its section breaks", () => {
    const raw = "[Verse 1]\n\nA pink elephant\n\nWith a box\n\n\n\n[Chorus]\n\nMerry Christmas";
    expect(tidyLyrics(raw)).toBe(
      "[Verse 1]\nA pink elephant\nWith a box\n\n[Chorus]\nMerry Christmas",
    );
  });
  it("leaves a song written with single breaks as written, and folds stray runs to one", () => {
    const raw = "[Verse]\r\nDown in the swamp\r\nLittle mud puppies\n\n\n\n[Chorus]\nSwamp puppies";
    expect(tidyLyrics(raw)).toBe(
      "[Verse]\nDown in the swamp\nLittle mud puppies\n\n[Chorus]\nSwamp puppies",
    );
  });
  it("keeps the break before a section tag even when every gap is one blank line", () => {
    expect(tidyLyrics("[Verse]\n\nA\n\nB\n\n[Chorus]\n\nC")).toBe("[Verse]\nA\nB\n\n[Chorus]\nC");
  });
});
