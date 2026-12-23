import { describe, expect, it } from "vitest";
import type {
  CameraActivity,
  CameraStatus,
  CameraZone,
  DetectionSettings,
  MotionEvent,
  PackageVisit,
} from "./api/client";
import {
  DEFAULT_FOLLOW,
  backLine,
  boxFrom,
  buildFeed,
  byTime,
  closesAt,
  dayKeyIn,
  detectorLine,
  dropReasons,
  dropSummary,
  eventTitle,
  feedFloor,
  followLine,
  hasArea,
  lookingFor,
  notWatching,
  notificationFromUrl,
  notificationTarget,
  outcomeTag,
  packageState,
  pctOf,
  seconds,
  timeSpan,
  todayCounts,
  whoHears,
  zoneAround,
  zoneCounts,
  zoneSummary,
} from "./cameraMotion";

// Noon UTC, so "today" is one day in any zone a runner sits in.
const NOW = Date.parse("2026-12-22T12:00:00Z");
const ago = (min: number) => new Date(NOW - min * 60_000).toISOString();

function ev(over: Partial<MotionEvent> = {}): MotionEvent {
  return {
    id: "e1",
    camera_id: "porch",
    camera_name: "Porch",
    source: "detector",
    outcome: "wake",
    reason: "",
    zone_id: "z1",
    zone_name: "Path & gate",
    classes: ["person"],
    confidence: 0.91,
    box: { x: 50, y: 40, w: 5, h: 30 },
    quiet: false,
    image_id: "img",
    alert_state: "sent",
    alert_session_id: "s1",
    jerv_said: "",
    created_at: ago(5),
    ...over,
  };
}

function act(over: Partial<CameraActivity> = {}): CameraActivity {
  return {
    id: "a1",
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
    created_at: ago(10),
    ...over,
  };
}

function zone(over: Partial<CameraZone> = {}): CameraZone {
  return {
    id: "z1",
    camera_id: "porch",
    view_id: "v1",
    name: "Path & gate",
    kind: "watch",
    points: [
      [45, 63],
      [59, 63],
      [78, 100],
      [28, 100],
    ],
    rule: { classes: ["person", "package"], min_dwell_s: 2, hours: null, action: "wake_jerv" },
    ...over,
  };
}

const SETTINGS: DetectionSettings = {
  enabled: true,
  sensitivity: 50,
  quiet_hours: null,
  quiet_mode: "jerv_decides",
  repeat_s: 300,
  daily_wake_cap: 20,
  retention_days: 7,
  keep_dropped_stills: true,
  history_days: 30,
  return_after_s: 120,
  detector: true,
  packages: {
    enabled: false,
    view_id: null,
    zone_id: null,
    gone_after_s: 60,
    still_out_after_h: null,
    tell_taken: false,
  },
  cast_live: false,
  cast_tvs: [],
};

const PORCH: CameraStatus = {
  id: "porch",
  name: "Porch",
  online: true,
  detail: "",
  pan_pct: 92,
  tilt_pct: 45,
  view: "Driveway",
  watch_view: "Gate",
};

describe("events", () => {
  it("say what was seen and the zone it was in", () => {
    expect(eventTitle(ev())).toEqual({ verb: "Person", rest: "Path & gate" });
    expect(eventTitle(ev({ classes: [], zone_name: null }))).toEqual({ verb: "Motion", rest: "" });
    expect(eventTitle(ev({ classes: ["drone"] })).verb).toBe("Drone");
  });

  it("tag what came of them: jerv violet, the phone steel, the rest gray", () => {
    expect(outcomeTag(ev())).toEqual({ text: "woke jerv · told you", tone: "violet" });
    expect(outcomeTag(ev({ alert_state: "quiet" })).text).toBe("woke jerv · stayed quiet");
    expect(outcomeTag(ev({ alert_state: "running" })).text).toBe("woke jerv · looking");
    expect(outcomeTag(ev({ alert_state: null })).text).toBe("woke jerv");
    expect(outcomeTag(ev({ outcome: "notify" }))).toEqual({ text: "told you", tone: "steel" });
    expect(outcomeTag(ev({ outcome: "logged", reason: "repeat" })).text).toBe(
      "logged · same zone again",
    );
    expect(outcomeTag(ev({ outcome: "logged" })).text).toBe("logged");
    expect(outcomeTag(ev({ outcome: "dropped", reason: "ignore_zone" }))).toEqual({
      text: "ignore zone",
      tone: "gray",
    });
    expect(outcomeTag(ev({ outcome: "dropped", reason: "some_new_reason" })).text).toBe(
      "some new reason",
    );
  });

  it("read today's counts in the owner's time zone, zero when today had none", () => {
    const counts = {
      timezone: "UTC",
      days: [
        { day: "2026-12-21", motion: 9, dropped: 9, logged: 0, notify: 0, wake: 0, reasons: {} },
        { day: "2026-12-22", motion: 12, dropped: 8, logged: 2, notify: 1, wake: 1, reasons: {} },
      ],
    };
    expect(todayCounts(counts, NOW)).toEqual({
      motion: 12,
      dropped: 8,
      logged: 2,
      notify: 1,
      woke: 1,
    });
    expect(todayCounts({ ...counts, days: counts.days.slice(0, 1) }, NOW).motion).toBe(0);
    expect(todayCounts(null).motion).toBe(0);
    expect(dayKeyIn("Not/AZone", NOW)).toBe("2026-12-22");
  });

  it("say why dropped motion was dropped, an ignore zone by its name, most first", () => {
    const drops = [
      ev({ outcome: "dropped", reason: "ignore_zone", zone_name: "Street" }),
      ev({ outcome: "dropped", reason: "ignore_zone", zone_name: "Street" }),
      ev({ outcome: "dropped", reason: "nothing_found", zone_name: null }),
      ev({ outcome: "dropped", reason: "", zone_name: null }),
      ev({ outcome: "dropped", reason: "camera_moving", zone_name: null }),
    ];
    expect(dropReasons(drops).map((w) => [w.label, w.count])).toEqual([
      ["Street (ignore zone)", 2],
      ["Nothing found", 2],
      ["Camera moving", 1],
    ]);
    expect(dropSummary(drops, 2)).toBe("Street 2 · nothing found 2");
  });

  it("span a run of events oldest to newest", () => {
    const zone = "UTC";
    expect(timeSpan([ev({ created_at: ago(0) }), ev({ created_at: ago(30) })], zone)).toBe(
      "11:30 to 12:00",
    );
    expect(timeSpan([ev({ created_at: ago(0) })], zone)).toBe("12:00");
    expect(timeSpan([])).toBe("");
  });
});

describe("the Activity feed", () => {
  it("merges the log and motion by time and folds dropped motion next to each other", () => {
    const feed = buildFeed(
      [act({ id: "a1", created_at: ago(10) })],
      [
        ev({ id: "w", created_at: ago(1) }),
        ev({ id: "d1", outcome: "dropped", created_at: ago(5) }),
        ev({ id: "d2", outcome: "dropped", created_at: ago(6) }),
        ev({ id: "d3", outcome: "dropped", created_at: ago(20) }),
      ],
      NOW,
    );
    expect(feed).toHaveLength(1);
    const items = feed[0]?.items ?? [];
    expect(items.map((i) => i.kind)).toEqual(["event", "dropped", "activity", "dropped"]);
    const fold = items[1];
    expect(fold?.kind === "dropped" && fold.events.map((e) => e.id)).toEqual(["d1", "d2"]);
  });

  it("never folds dropped motion across days", () => {
    const feed = buildFeed(
      [],
      [
        ev({ id: "d1", outcome: "dropped", created_at: ago(5) }),
        ev({ id: "d2", outcome: "dropped", created_at: ago(60 * 24) }),
      ],
      NOW,
    );
    expect(feed.map((g) => g.day)).toEqual(["Today", "Yesterday"]);
  });

  it("shows nothing older than what both lists cover while either has more", () => {
    const a = [act({ created_at: ago(10) }), act({ created_at: ago(50) })];
    const e = [ev({ created_at: ago(5) }), ev({ created_at: ago(30) })];
    expect(feedFloor(a, true, e, true)).toBe(ago(30));
    expect(feedFloor(a, true, e, false)).toBe(ago(50));
    expect(feedFloor(a, false, e, false)).toBeNull();
    expect(feedFloor([], true, [], true)).toBeNull();
  });

  it("orders times as instants, not as text", () => {
    // The same instant written with an offset and without fraction digits sorts wrong as text.
    const a = [act({ created_at: "2026-06-01T12:00:00+02:00" })];
    const e = [ev({ created_at: "2026-06-01T11:00:00.5Z" })];
    expect(feedFloor(a, true, e, true)).toBe("2026-06-01T11:00:00.5Z");
    const feed = buildFeed(a, [ev({ id: "w", created_at: "2026-06-01T10:30:00Z" })], NOW);
    expect(feed.flatMap((g) => g.items.map((i) => i.kind))).toEqual(["event", "activity"]);
    expect(byTime("2026-06-01T12:00:00+02:00", "2026-06-01T10:30:00Z")).toBeLessThan(0);
  });
});

describe("zones on the picture", () => {
  it("places a tap in percent of the picture, clamped to the frame", () => {
    const rect = { left: 10, top: 20, width: 200, height: 100 };
    expect(pctOf(110, 70, rect)).toEqual([50, 50]);
    expect(pctOf(-50, 500, rect)).toEqual([0, 100]);
    expect(pctOf(5, 5, { left: 0, top: 0, width: 0, height: 0 })).toEqual([0, 0]);
  });

  it("makes a box's corners whichever way it was dragged", () => {
    expect(boxFrom([60, 40], [20, 10])).toEqual([
      [20, 10],
      [60, 10],
      [60, 40],
      [20, 40],
    ]);
  });

  it("grows an event's box into an ignore zone, inside the frame", () => {
    expect(zoneAround({ x: 1, y: 90, w: 10, h: 8 })).toEqual([
      [0, 86],
      [15, 86],
      [15, 100],
      [0, 100],
    ]);
  });

  it("closes a shape on a tap near its first corner", () => {
    expect(closesAt([46, 64], [45, 63])).toBe(true);
    expect(closesAt([46, 69], [45, 63])).toBe(true);
    expect(closesAt([55, 63], [45, 63])).toBe(false);
    expect(closesAt([45, 63], undefined)).toBe(false);
    // On a square picture the target is as tall as it is wide in percent too.
    expect(closesAt([45, 68], [45, 63], 1)).toBe(false);
    expect(closesAt([45, 66], [45, 63], 1)).toBe(true);
  });

  it("refuses a shape with no area", () => {
    expect(hasArea(zone().points)).toBe(true);
    expect(
      hasArea([
        [10, 10],
        [20, 20],
        [30, 30],
      ]),
    ).toBe(false);
    expect(hasArea([[0, 0]])).toBe(false);
  });

  it("says what the follow does, or why it can't", () => {
    const on = { ...DEFAULT_FOLLOW, enabled: true };
    expect(followLine(DEFAULT_FOLLOW, null, true)).toMatch(/^Off/);
    expect(followLine(on, null, false)).toMatch(/object model/);
    expect(followLine(on, null, true)).toBe("Turns to keep them in the picture, then goes back");
    expect(followLine(on, { following: true, mode: "smooth", note: "" }, true)).toBe(
      "Following now",
    );
    const slow = { following: false, mode: "views" as const, note: "Too slow" };
    expect(followLine(on, slow, true)).toBe("Too slow");
  });

  it("counts a sound a zone listens for, and says a zone answers the door", () => {
    const knock = zone({
      rule: { classes: ["knock"], min_dwell_s: 0, hours: null, action: "notify", answer: true },
    });
    expect(lookingFor([knock])).toEqual(["knock"]);
    expect(zoneSummary(knock)).toBe("Watch · Knock · tells you · answers the door");
  });

  it("sums a zone up in its row's line", () => {
    expect(zoneSummary(zone())).toBe("Watch · Person, Package · stays 2 s · wakes jerv");
    expect(
      zoneSummary(
        zone({
          rule: {
            classes: [],
            min_dwell_s: 0,
            hours: { start: "08:00", end: "20:00" },
            action: "notify",
          },
        }),
      ),
    ).toBe("Watch · nothing · 08:00–20:00 · tells you");
    expect(zoneSummary(zone({ kind: "ignore", rule: { classes: null } }))).toBe(
      "Ignore · everything",
    );
    expect(zoneSummary(zone({ kind: "ignore", rule: { classes: [] } }))).toBe("Ignore · nothing");
    expect(zoneSummary(zone({ kind: "ignore", rule: { classes: ["vehicle", "animal"] } }))).toBe(
      "Ignore · vehicle, animal",
    );
  });

  it("says what a camera looks for and who hears, from its watch zones", () => {
    const zones = [
      zone(),
      zone({
        id: "z2",
        rule: { classes: ["animal"], min_dwell_s: 0, hours: null, action: "log" },
      }),
      zone({ id: "z3", kind: "ignore", rule: { classes: ["vehicle"] } }),
    ];
    expect(lookingFor(zones)).toEqual(["person", "animal", "package"]);
    expect(whoHears(zones)).toEqual({ wake_jerv: 1, notify: 0, log: 1 });
    expect(zoneCounts(zones)).toBe("2 watch · 1 ignore");
    expect(zoneCounts([])).toBe("None yet");
    expect(zoneCounts([zones[2] as CameraZone])).toBe("1 ignore");
  });
});

describe("the camera card", () => {
  it("is not watching only while detection is on and it points off its watch view", () => {
    expect(notWatching(PORCH, SETTINGS)).toBe(true);
    expect(notWatching({ ...PORCH, view: "Gate" }, SETTINGS)).toBe(false);
    expect(notWatching(PORCH, { ...SETTINGS, enabled: false })).toBe(false);
    expect(notWatching({ ...PORCH, watch_view: null }, SETTINGS)).toBe(false);
    expect(notWatching({ ...PORCH, online: false }, SETTINGS)).toBe(false);
    expect(notWatching(PORCH, null)).toBe(false);
  });

  it("counts down to going back from the camera's last move", () => {
    const moved = [act({ kind: "move", created_at: new Date(NOW - 20_000).toISOString() })];
    expect(backLine(PORCH, SETTINGS, moved, NOW)).toBe("Back to Gate in 1:40");
    expect(backLine(PORCH, SETTINGS, moved, NOW + 200_000)).toBe("Going back to Gate");
    expect(backLine(PORCH, SETTINGS, [], NOW)).toBe("Back to Gate after 2 min still");
    expect(backLine(PORCH, { ...SETTINGS, return_after_s: null }, moved, NOW)).toBe(
      "Stays until it's sent back to Gate",
    );
  });

  it("words durations", () => {
    expect(seconds(null)).toBe("Never");
    expect(seconds(5)).toBe("5 s");
    expect(seconds(120)).toBe("2 min");
    expect(seconds(3600)).toBe("1 h");
  });
});

describe("notifications", () => {
  it("open a motion alert's event and a woken jerv's chat, and nothing else", () => {
    expect(notificationTarget("camera_motion", "e1")).toEqual({ event: "e1" });
    expect(notificationTarget("camera_alert", "s1")).toEqual({ session: "s1" });
    expect(notificationTarget("camera_package", "p1")).toEqual({ package: "p1" });
    expect(notificationTarget("reminder", "s1")).toBeNull();
    expect(notificationTarget("camera_motion", "")).toBeNull();
    expect(notificationTarget("camera_motion", "0b6c1f0e-2a4d-4f7e-9c11-3d5e7a9b1c2d")).toEqual({
      event: "0b6c1f0e-2a4d-4f7e-9c11-3d5e7a9b1c2d",
    });
    expect(notificationTarget("camera_motion", "../settings")).toBeNull();
    expect(notificationTarget("camera_alert", "a".repeat(65))).toBeNull();
    expect(notificationTarget("camera_alert", "s 1")).toBeNull();
    expect(
      notificationTarget("door_talk", "a1b2c3d4e5f6:0b6c1f0e-2a4d-4f7e-9c11-3d5e7a9b1c2d"),
    ).toEqual({
      door: { camera: "a1b2c3d4e5f6", talk: "0b6c1f0e-2a4d-4f7e-9c11-3d5e7a9b1c2d" },
    });
    expect(notificationTarget("door_talk", "e1")).toBeNull();
  });

  it("read a tap handed over as the page's address", () => {
    expect(notificationFromUrl("?notify=camera_motion&ref=e1")).toEqual({
      kind: "camera_motion",
      ref: "e1",
    });
    expect(notificationFromUrl("?notify=camera_motion")).toBeNull();
    expect(notificationFromUrl("")).toBeNull();
  });
});

describe("packages at the door", () => {
  const visit = (over: Partial<PackageVisit> = {}): PackageVisit => ({
    id: "p1",
    camera_id: "porch",
    camera_name: "Front door",
    view_id: "v1",
    state: "left",
    reason: "",
    before_image_id: "b1",
    after_image_id: "a1",
    box: null,
    started_at: ago(30),
    last_seen_at: ago(29),
    checked_at: ago(28),
    told_at: ago(28),
    reminded_at: null,
    closed_at: null,
    alert_session_id: null,
    jerv_said: "PACKAGE",
    created_at: ago(30),
    ...over,
  });

  it("names a visit's state, and why one was not checked", () => {
    expect(packageState(visit())).toBe("Package left");
    expect(packageState(visit({ reminded_at: ago(1) }))).toBe("Still there");
    expect(packageState(visit({ state: "taken", closed_at: ago(1) }))).toBe("Taken");
    expect(packageState(visit({ state: "skipped", reason: "off_door_view" }))).toBe(
      "Not checked: the camera pointed away from the door",
    );
    expect(packageState(visit({ state: "skipped", reason: "odd" }))).toBe("Not checked: odd");
  });

  it("says what the object model does, or why it does nothing", () => {
    expect(detectorLine(false, true)).toMatch(/^Off/);
    expect(detectorLine(true, false)).toMatch(/^Not answering/);
    expect(detectorLine(true, null)).toMatch(/not asked yet/);
    expect(detectorLine(true, true)).toMatch(/on the box/);
  });
});
