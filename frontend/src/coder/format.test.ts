import { describe, expect, it } from "vitest";
import {
  elapsed,
  holdText,
  isToday,
  normalizeRepoUrl,
  repoLabel,
  rowDetail,
  stateDot,
  stateLabel,
} from "./format";
import type { CoderSession } from "./types";

function row(over: Partial<CoderSession> = {}): CoderSession {
  return {
    sid: "s1",
    owner_id: "o",
    session_id: "c1",
    state: "running",
    repo_url: "https://github.com/acme/widgets",
    branch: "main",
    model: "Flash-Next",
    network_mode: "code",
    extra_hosts: [],
    turn_open_until: null,
    created_at: "2026-12-12T10:00:00Z",
    last_owner_activity_at: "2026-12-12T10:00:00Z",
    started_at: null,
    stopped_reason: null,
    desktop: false,
    ...over,
  };
}

describe("coder format", () => {
  it("names a repo by owner/name", () => {
    expect(repoLabel("https://github.com/acme/widgets.git")).toBe("acme/widgets");
    expect(repoLabel("https://codeberg.org/a/b/")).toBe("a/b");
    expect(repoLabel("")).toBe("Empty workspace");
  });

  it("takes a bare host path or an https URL, and refuses any other scheme", () => {
    expect(normalizeRepoUrl("github.com/acme/widgets")).toBe("https://github.com/acme/widgets");
    expect(normalizeRepoUrl(" https://github.com/acme/widgets ")).toBe(
      "https://github.com/acme/widgets",
    );
    expect(normalizeRepoUrl("http://github.com/acme/widgets")).toBeNull();
    expect(normalizeRepoUrl("git@github.com:acme/widgets.git")).toBeNull();
    expect(normalizeRepoUrl("widgets")).toBeNull();
    expect(normalizeRepoUrl("")).toBeNull();
  });

  it("says why a turn is held", () => {
    expect(holdText("busy")).toBe("Waiting for the model");
    expect(holdText("update")).toBe("Waiting for the box update to finish");
    expect(holdText("reattach")).toBe("Reconnecting");
  });

  it("counts a hold's wait in m:ss, and h:mm:ss past an hour", () => {
    const since = "2026-12-12T10:00:00Z";
    const at = (s: number) => Date.parse(since) + s * 1000;
    expect(elapsed(since, at(42))).toBe("0:42");
    expect(elapsed(since, at(725))).toBe("12:05");
    expect(elapsed(since, at(3729))).toBe("1:02:09");
    expect(elapsed(since, at(-5))).toBe("0:00");
  });

  it("calls a creating session starting, and reads each state's dot", () => {
    expect(stateLabel("creating")).toBe("starting");
    expect(stateDot("running")).toBe("run");
    expect(stateDot("deleting")).toBe("start");
    expect(stateDot("lost")).toBe("lost");
    expect(stateDot("stopped")).toBe("stop");
  });

  it("buckets by the owner's last activity", () => {
    const now = new Date("2026-12-12T15:00:00");
    expect(isToday(row({ last_owner_activity_at: "2026-12-12T09:00:00" }), now)).toBe(true);
    expect(isToday(row({ last_owner_activity_at: "2026-12-10T09:00:00" }), now)).toBe(false);
  });

  it("tells a first clone from a restart, and shows why a session stopped", () => {
    expect(rowDetail(row({ state: "creating" }))).toBe("Cloning…");
    expect(rowDetail(row({ state: "creating", repo_url: "" }))).toBe("Setting up…");
    expect(rowDetail(row({ state: "creating", started_at: "2026-12-12T10:00:00Z" }))).toBe(
      "Starting on its disk…",
    );
    expect(rowDetail(row({ state: "stopped", stopped_reason: "idle for 4 h" }))).toBe(
      "idle for 4 h",
    );
    expect(rowDetail(row({ hold: { reason: "update", since: "2026-12-12T10:00:00Z" } }))).toBe(
      "Waiting for the box update to finish",
    );
  });
});
