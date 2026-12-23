import { describe, expect, it } from "vitest";
import type { CameraActivity, CameraStatus } from "./api/client";
import {
  LIVE_SECONDS,
  activitySub,
  activityTitle,
  blobBase64,
  byDay,
  camerasTile,
  cardLine,
  filterActivity,
  liveLine,
  liveSecondsLabel,
  opensTo,
  shortAgo,
  stillAge,
  whoLabel,
  whoOf,
} from "./cameras";

const NOW = Date.parse("2026-12-22T14:40:00Z");
const at = (minsAgo: number) => new Date(NOW - minsAgo * 60_000).toISOString();

function row(over: Partial<CameraActivity> = {}): CameraActivity {
  return {
    id: "a",
    camera_id: "porch",
    camera_name: "Porch",
    kind: "look",
    action: "",
    actor: "jerv",
    session_id: null,
    session_title: null,
    task_id: null,
    task_name: null,
    from_pan: null,
    from_tilt: null,
    to_pan: null,
    to_tilt: null,
    view_name: null,
    image_id: null,
    ok: true,
    detail: "",
    created_at: at(4),
    ...over,
  };
}

function cam(online: boolean): CameraStatus {
  return {
    id: "c",
    name: "C",
    online,
    detail: "",
    pan_pct: 1,
    tilt_pct: 2,
    view: null,
    watch_view: null,
  };
}

describe("ages", () => {
  it("says a still's age on its badge", () => {
    expect(stillAge(NOW - 3_000, NOW)).toBe("now");
    expect(stillAge(NOW - 25_000, NOW)).toBe("25 s ago");
    expect(stillAge(NOW - 125_000, NOW)).toBe("2 min ago");
    expect(stillAge(NOW - 2 * 3_600_000, NOW)).toBe("2 h ago");
  });

  it("says the tile's age short", () => {
    expect(shortAgo(at(0.5), NOW)).toBe("just now");
    expect(shortAgo(at(4), NOW)).toBe("4m ago");
    expect(shortAgo(at(130), NOW)).toBe("2h ago");
    expect(shortAgo(at(60 * 49), NOW)).toBe("2d ago");
    expect(shortAgo("nope", NOW)).toBe("");
  });
});

describe("who", () => {
  it("names jerv, a task by its name, and the owner as you", () => {
    expect(whoOf(row())).toBe("jerv");
    expect(whoOf(row({ actor: "owner" }))).toBe("you");
    const task = row({ actor: "task", task_name: "Pet check" });
    expect(whoOf(task)).toBe("task");
    expect(whoLabel(task)).toBe("Pet check");
    expect(whoLabel(row({ actor: "task" }))).toBe("A task");
    expect(whoLabel(row({ actor: "owner" }))).toBe("you");
  });
});

describe("activity rows", () => {
  it("heads a look, a move to a view, home, a pan/tilt and a failure", () => {
    expect(activityTitle(row({ view_name: "Gate" }))).toEqual({
      verb: "Looked",
      rest: "· Porch, at Gate",
    });
    expect(activityTitle(row({ kind: "move", view_name: "Gate" })).rest).toBe("Porch to Gate");
    expect(activityTitle(row({ kind: "move", action: "home" })).rest).toBe("Porch home");
    expect(activityTitle(row({ kind: "move", to_pan: 92.4, to_tilt: 45 })).rest).toBe(
      "Porch to pan 92 · tilt 45",
    );
    expect(activityTitle(row({ kind: "move", ok: false })).verb).toBe("Couldn't move");
    expect(activityTitle(row({ ok: false })).verb).toBe("Couldn't look");
  });

  it("follows the time with the chat, the task, or why it failed", () => {
    expect(activitySub(row({ session_title: "Anyone home?" }), "UTC")).toBe(
      "14:36 · “Anyone home?”",
    );
    expect(activitySub(row({ actor: "task", session_title: "x" }), "UTC")).toBe(
      "14:36 · scheduled task",
    );
    expect(activitySub(row({ ok: false, detail: "timed out" }), "UTC")).toBe("14:36 · timed out");
    expect(activitySub(row({ actor: "owner" }), "UTC")).toBe("14:36");
  });

  it("heads a live cast, more time, a refusal and the door's own coming off", () => {
    const cast = (over: Partial<CameraActivity>) => row({ kind: "cast", action: "live", ...over });
    expect(activityTitle(cast({}))).toEqual({ verb: "Cast", rest: "Porch live" });
    expect(activityTitle(cast({ action: "extend" })).verb).toBe("Kept");
    expect(activityTitle(cast({ ok: false })).verb).toBe("Couldn't cast");
    expect(activityTitle(cast({ action: "off", actor: "motion" }))).toEqual({
      verb: "Took",
      rest: "Porch off the TV",
    });
    expect(activitySub(cast({ actor: "owner", detail: "On Living room TV for 5:00" }), "UTC")).toBe(
      "14:36 · On Living room TV for 5:00",
    );
    const door = cast({ actor: "motion" });
    expect([whoOf(door), whoLabel(door)]).toEqual(["you", "door switch"]);
    expect(cardLine([door], "porch", "UTC")).toBe("The door switch cast it live 14:36");
    expect(cardLine([cast({ actor: "motion", action: "off" })], "porch", "UTC")).toBe(
      "The door switch took it off the TV 14:36",
    );
    // The box sending a camera back to its watch view is not the door switch.
    const back = row({ kind: "move", actor: "motion" });
    expect(whoLabel(back)).toBe("jerv");
  });

  it("names a camera's own follow as the owner's switch, with its turns and the way back", () => {
    const start = row({ kind: "move", actor: "follow", action: "follow_start", detail: "x" });
    expect([whoOf(start), whoLabel(start)]).toEqual(["you", "follow"]);
    expect(activityTitle(start)).toEqual({ verb: "Started following", rest: "with Porch" });
    const turn = row({ kind: "move", actor: "follow", action: "follow", to_pan: 57, to_tilt: 50 });
    expect(activityTitle(turn)).toEqual({
      verb: "Followed",
      rest: "with Porch to pan 57 · tilt 50",
    });
    const home = row({ kind: "move", actor: "follow", action: "return", view_name: "Gate" });
    expect(activityTitle(home)).toEqual({ verb: "Moved", rest: "Porch to Gate" });
    expect(activitySub({ ...home, detail: "back: lost them for 10 s" }, "UTC")).toBe(
      "14:36 · back: lost them for 10 s",
    );
    expect(cardLine([home], "porch", "UTC")).toBe("Follow moved it 14:36");
  });

  it("opens jerv's chat, else the task, else nothing", () => {
    expect(opensTo(row({ session_id: "s", task_id: "t" }))).toEqual({ session: "s" });
    expect(opensTo(row({ task_id: "t" }))).toEqual({ task: "t" });
    expect(opensTo(row({ actor: "owner" }))).toBeNull();
  });

  it("filters by camera and by who together", () => {
    const rows = [
      row({ id: "1" }),
      row({ id: "2", camera_id: "living" }),
      row({ id: "3", actor: "owner" }),
      row({ id: "4", actor: "task" }),
    ];
    expect(filterActivity(rows, { camera: null, who: null })).toHaveLength(4);
    expect(filterActivity(rows, { camera: "porch", who: null }).map((r) => r.id)).toEqual([
      "1",
      "3",
      "4",
    ]);
    expect(filterActivity(rows, { camera: "porch", who: "you" }).map((r) => r.id)).toEqual(["3"]);
    expect(filterActivity(rows, { camera: null, who: "task" }).map((r) => r.id)).toEqual(["4"]);
  });

  it("groups newest-first rows by day", () => {
    const now = new Date(2026, 11, 22, 15, 0).getTime();
    const rows = [
      row({ id: "1", created_at: new Date(2026, 11, 22, 14, 0).toISOString() }),
      row({ id: "2", created_at: new Date(2026, 11, 22, 9, 0).toISOString() }),
      row({ id: "3", created_at: new Date(2026, 11, 21, 22, 0).toISOString() }),
      row({ id: "4", created_at: new Date(2026, 11, 18, 22, 0).toISOString() }),
    ];
    const groups = byDay(rows, now);
    expect(groups.map((g) => [g.day, g.rows.length]).slice(0, 2)).toEqual([
      ["Today", 2],
      ["Yesterday", 1],
    ]);
    expect(groups).toHaveLength(3);
  });
});

describe("the card's and the tile's lines", () => {
  it("says the newest thing done with each camera", () => {
    const rows = [
      row({ camera_id: "living", actor: "task", task_name: "Pet check" }),
      row({ ok: false }),
      row({ session_title: "Anyone at the door?" }),
    ];
    expect(cardLine(rows, "porch", "UTC")).toBe("jerv looked 14:36 · “Anyone at the door?”");
    expect(cardLine(rows, "living", "UTC")).toBe("Pet check task looked 14:36");
    expect(cardLine([row({ kind: "move", actor: "owner" })], "porch", "UTC")).toBe(
      "You moved it 14:36",
    );
    expect(cardLine(rows, "garage")).toBeNull();
  });

  it("counts the cameras that answer and when jerv or a task last looked", () => {
    expect(camerasTile(null, null, NOW)).toBeNull();
    expect(camerasTile([], [], NOW)).toBeNull();
    expect(camerasTile([cam(true), cam(true)], [row()], NOW)).toBe("2 · jerv 4m ago");
    expect(camerasTile([cam(true), cam(false)], null, NOW)).toBe("1 of 2");
    expect(
      camerasTile([cam(true), cam(true)], [row({ actor: "owner" }), row({ actor: "task" })], NOW),
    ).toBe("2 · task 4m ago");
  });
});

it("turns a still into bare base64", async () => {
  expect(await blobBase64(new Blob([new Uint8Array([0xff, 0xd8, 0xff])]))).toBe("/9j/");
});

describe("live casts", () => {
  const at = Date.parse("2026-12-22T14:00:00Z");
  it("says where it is up and the time left", () => {
    const live = { until: "2026-12-22T14:03:48Z", tvs: [{ name: "Big TV" }] };
    expect(liveLine(live, at)).toBe("On Big TV · 4 min left");
    expect(liveLine({ ...live, tvs: [{ name: "A" }, { name: "B" }] }, at)).toBe(
      "On 2 TVs · 4 min left",
    );
    expect(liveLine({ ...live, until: "2026-12-22T15:30:00Z" }, at)).toBe(
      "On Big TV · 1 h 30 min left",
    );
    expect(liveLine({ ...live, until: "2026-12-22T13:00:00Z" }, at)).toBe("On Big TV · ending");
  });
  it("names the picks", () => {
    expect(LIVE_SECONDS.map(liveSecondsLabel)).toEqual([
      "1 min",
      "5 min",
      "15 min",
      "Until I stop",
    ]);
  });
});
