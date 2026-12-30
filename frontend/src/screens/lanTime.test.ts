import { describe, expect, it } from "vitest";
import type { LanDevice } from "../api/client";
import {
  DAY,
  HOUR,
  MINUTE,
  clip,
  daysBefore,
  deviceStatus,
  dur,
  durShort,
  gaps,
  liveWatch,
  midnights,
  normalMac,
  pct,
  privateMac,
  runsOf,
  share,
  stretches,
  tickLabel,
  ticks,
  transitions,
  unknownFrom,
  uptime,
  watchedTime,
  when,
} from "./lanTime";

// Local 2:40 PM on a Tuesday, as the mock's clock reads.
const NOW = new Date(2026, 11, 29, 14, 40).getTime();
const iso = (t: number) => new Date(t).toISOString();

function device(over: Partial<LanDevice> = {}): LanDevice {
  return {
    id: "d1",
    name: "Jeff's Pixel",
    mac: "6a:00:00:00:00:01",
    private: true,
    last_ip: "192.168.1.54",
    offline_after_s: 300,
    notify_offline: true,
    notify_online: true,
    online: true,
    state_since: iso(NOW - 2 * HOUR),
    last_seen_at: iso(NOW - 10_000),
    created_at: iso(NOW - 9 * DAY),
    online_s_24h: 0,
    online_s_7d: 0,
    spans: [],
    ...over,
  };
}

describe("lanTime", () => {
  const spans = [
    { online_at: iso(NOW - 2 * HOUR), last_seen_at: iso(NOW), offline_at: null, closed_at: null },
    {
      online_at: iso(NOW - 6 * HOUR),
      last_seen_at: iso(NOW - 5 * HOUR),
      offline_at: iso(NOW - 5 * HOUR),
      closed_at: iso(NOW - 5 * HOUR + 5 * MINUTE),
    },
  ];

  it("orders stretches and clips them to the window and to now", () => {
    const st = stretches(spans);
    expect(st[0]?.on).toBe(NOW - 6 * HOUR);
    expect(clip(st, NOW - 3 * HOUR, NOW + HOUR, NOW)).toEqual([[NOW - 2 * HOUR, NOW]]);
  });

  it("counts uptime only from when it was added and up to now", () => {
    const st = stretches(spans);
    expect(uptime(st, NOW - 9 * DAY, NOW - 6 * HOUR, NOW, NOW)).toBeCloseTo(3 / 6);
    // Added an hour ago and online since: the whole of what it was watched.
    expect(uptime(st, NOW - HOUR, NOW - DAY, NOW, NOW)).toBe(1);
    expect(uptime(st, NOW + HOUR, NOW - DAY, NOW, NOW)).toBeNull();
    expect(pct(null)).toBe("—");
    expect(pct(0.574)).toBe("57%");
  });

  it("lists each change, but not the first check finding a new device", () => {
    const st = stretches(spans);
    const events = transitions(device(), st, NOW - DAY, NOW);
    expect(events.map((e) => e.edge)).toEqual(["online", "offline", "online"]);
    expect(events[1]?.noticed).toBe(NOW - 5 * HOUR + 5 * MINUTE);
    const fresh = device({ created_at: iso(NOW - 6 * HOUR - 20_000) });
    expect(transitions(fresh, st, NOW - DAY, NOW).map((e) => e.edge)).toEqual([
      "online",
      "offline",
    ]);
    // A task on "offline" runs when the box noticed; on "online" as it came back.
    expect(runsOf(events, "offline", NOW)).toEqual([NOW - 5 * HOUR + 5 * MINUTE]);
    expect(runsOf(events, "online", NOW)).toEqual([NOW - 2 * HOUR, NOW - 6 * HOUR]);
  });

  it("says what a device's state is, the watch's own trouble first", () => {
    expect(deviceStatus(device(), NOW, null)).toMatchObject({ tone: "ok", short: "Online 2 h" });
    const missed = deviceStatus(device({ last_seen_at: iso(NOW - 2 * MINUTE) }), NOW, null);
    expect(missed.tone).toBe("warn");
    expect(missed.missedFrom).toBe(NOW - 2 * MINUTE);
    expect(missed.line).toContain("unless it answers");
    const off = deviceStatus(
      device({ online: false, state_since: iso(NOW - 35 * MINUTE) }),
      NOW,
      null,
    );
    expect(off).toMatchObject({ tone: "bad", word: "Offline", short: "Offline 35 min" });
    expect(deviceStatus(device({ online: null }), NOW, null).word).toBe("Not seen yet");
    const failed = { state: "failed" as const, at: iso(NOW), checked_at: iso(NOW - HOUR) };
    expect(deviceStatus(device(), NOW, failed)).toMatchObject({ tone: "unk", word: "Unknown" });
    const paused = { state: "paused" as const, at: iso(NOW), checked_at: null };
    expect(deviceStatus(device(), NOW, paused).line).toBe("Location sharing is off");
  });

  it("formats times and lengths as the mock does", () => {
    expect(dur(20_000)).toBe("under a minute");
    expect(dur(35 * MINUTE)).toBe("35 min");
    expect(dur(130 * MINUTE)).toBe("2 h 10 min");
    expect(dur(27 * HOUR)).toBe("1 d 3 h");
    expect(when(NOW - HOUR, NOW)).toBe("1:40 PM");
    expect(when(NOW - DAY, NOW)).toBe("yesterday 2:40 PM");
    expect(when(NOW - 3 * DAY, NOW)).toBe("Sat 2:40 PM");
    expect(tickLabel(new Date(2026, 11, 29, 12).getTime())).toBe("noon");
    expect(tickLabel(new Date(2026, 11, 29, 6).getTime())).toBe("6 AM");
  });

  it("steps the axis by the calendar", () => {
    const from = NOW - DAY;
    expect(ticks(from, NOW).map(tickLabel)).toEqual(["6 PM", "12 AM", "6 AM", "noon"]);
    expect(midnights(daysBefore(NOW, 6), NOW)).toHaveLength(6);
    expect(new Date(daysBefore(NOW, 6)).getDate()).toBe(23);
  });

  it("steps a zoomed axis by minutes, and names a time off the hour", () => {
    const from = new Date(2026, 11, 29, 14, 2).getTime();
    expect(ticks(from, from + 40 * MINUTE, 15).map(tickLabel)).toEqual(["2:15 PM", "2:30 PM"]);
    expect(tickLabel(new Date(2026, 11, 29, 0).getTime())).toBe("12 AM");
  });

  it("reads a MAC the ways people paste one", () => {
    expect(normalMac("6A-00-00-00-00-01")).toBe("6a:00:00:00:00:01");
    expect(normalMac("6a00.0000.0001")).toBe("6a:00:00:00:00:01");
    expect(normalMac("nope")).toBeNull();
    expect(normalMac("6a:00:00:00:00")).toBeNull();
    expect(privateMac("6a:00:00:00:00:01")).toBe(true);
    expect(privateMac("a8:00:00:00:00:01")).toBe(false);
  });

  it("reads a stale watch report as failed, and grays from the last good check", () => {
    const ok = { state: "ok" as const, at: iso(NOW - 30_000), checked_at: iso(NOW - 30_000) };
    expect(liveWatch(ok, NOW)?.state).toBe("ok");
    expect(unknownFrom(ok, NOW)).toBeNull();
    const stale = { ...ok, at: iso(NOW - 5 * MINUTE), checked_at: iso(NOW - 5 * MINUTE) };
    expect(liveWatch(stale, NOW)?.state).toBe("failed");
    expect(unknownFrom(stale, NOW)).toBe(NOW - 5 * MINUTE);
    expect(deviceStatus(device(), NOW, stale).word).toBe("Unknown");
    const paused = { state: "paused" as const, at: iso(NOW), checked_at: iso(NOW - HOUR) };
    expect(unknownFrom(paused, NOW)).toBe(NOW - HOUR);
    expect(unknownFrom({ ...paused, checked_at: null }, NOW)).toBe(NOW);
    expect(unknownFrom(null, NOW)).toBeNull();
  });
});

describe("downtime", () => {
  // The owner's screenshot (2026-12-29): added at 1:23 PM, online 1:24 PM → 3:09 PM and
  // 5:44 PM → now at 5:57 PM. Today's lane read 43%; the downtime is the gap between.
  const at = (h: number, m: number, sec = 0) => new Date(2026, 11, 29, h, m, sec).getTime();
  const now = at(17, 57);
  const created = at(13, 23, 50);
  const st = [
    { on: at(13, 24), off: at(15, 9), noticed: at(15, 14) },
    { on: at(17, 44), off: null, noticed: null },
  ];
  const day = [daysBefore(now, 0), daysBefore(now, -1)] as const;

  it("reads the screenshot's day: 43%, 1 h 58 min online, 2 h 35 min offline", () => {
    const t = watchedTime(st, created, day[0], day[1], now);
    expect(t).not.toBeNull();
    expect(dur(t?.online ?? 0)).toBe("1 h 58 min");
    expect(dur(t?.offline ?? 0)).toBe("2 h 35 min");
    expect(durShort(t?.offline ?? null)).toBe("2h 35m");
    expect(pct(uptime(st, created, day[0], day[1], now))).toBe("43%");
  });

  it("lists the gaps between stretches, and none before its first check or after now", () => {
    // The ten seconds between adding it and its first check are it being found.
    expect(gaps(st, created, day[0], day[1], now)).toEqual([[at(15, 9), at(17, 44)]]);
    // Offline at the end of the day runs to now, not to midnight.
    const left = [{ on: at(13, 24), off: at(15, 9), noticed: at(15, 14) }];
    expect(gaps(left, created, day[0], day[1], now).at(-1)).toEqual([at(15, 9), now]);
  });

  it("leaves out the time the box couldn't look, as the share does", () => {
    // The watch paused at 5:00 PM: the gray after it is neither online nor offline.
    const upTo = at(17, 0);
    const t = watchedTime(st, created, day[0], day[1], upTo);
    expect(dur(t?.online ?? 0)).toBe("1 h 45 min");
    expect(dur(t?.offline ?? 0)).toBe("1 h 51 min");
    expect(gaps(st, created, day[0], day[1], upTo).at(-1)).toEqual([at(15, 9), upTo]);
    // A day before it was added was never watched: a dash, not a whole day offline.
    const before = [daysBefore(now, 1), day[0]] as const;
    expect(watchedTime(st, created, before[0], before[1], now)).toBeNull();
    expect(gaps(st, created, before[0], before[1], now)).toEqual([]);
    expect(durShort(null)).toBe("—");
  });

  it("counts online and offline to the watched time, so they always add up", () => {
    const t = watchedTime(st, created, day[0], day[1], now);
    expect((t?.online ?? 0) + (t?.offline ?? 0)).toBe(now - at(13, 24));
    // A first check long after adding it (the box was down) does count as away.
    const late = watchedTime(st, at(12, 0), day[0], day[1], now);
    expect(late?.offline).toBe(at(13, 24) - at(12, 0) + (at(17, 44) - at(15, 9)));
    expect(durShort(0)).toBe("0m");
    expect(durShort(20_000)).toBe("<1m");
    expect(durShort(35 * MINUTE)).toBe("35m");
    expect(durShort(2 * HOUR)).toBe("2h");
    expect(durShort(DAY + 3 * HOUR)).toBe("1d 3h");
  });

  it("never reads 100% beside a minute or more of downtime", () => {
    // Four minutes off in a day rounds to 100%; beside "4m off" it reads 99%.
    expect(share({ online: DAY - 4 * MINUTE, offline: 4 * MINUTE })).toBe("99%");
    expect(pct(0.9999, MINUTE)).toBe("99%");
    // Under a minute down shows no downtime, so the share rounds as it is.
    expect(share({ online: DAY - 30_000, offline: 30_000 })).toBe("100%");
    expect(pct(1)).toBe("100%");
    expect(pct(0.994, 5 * MINUTE)).toBe("99%");
    expect(pct(0.43)).toBe("43%");
    expect(share(null)).toBe("—");
  });

  it("an always-online device reads 100%, with no gap before its first check", () => {
    const always = [{ on: at(13, 24, 30), off: null, noticed: null }];
    const t = watchedTime(always, created, day[0], day[1], now);
    expect(t?.offline).toBe(0);
    expect(share(t)).toBe("100%");
    expect(gaps(always, created, day[0], day[1], now)).toEqual([]);
  });

  it("counts overlapping stretches once", () => {
    const twice = [
      { on: at(13, 24), off: at(15, 0), noticed: null },
      { on: at(14, 0), off: at(15, 9), noticed: null },
      { on: at(17, 44), off: null, noticed: null },
    ];
    const t = watchedTime(twice, created, day[0], day[1], now);
    expect(dur(t?.online ?? 0)).toBe("1 h 58 min");
    expect(dur(t?.offline ?? 0)).toBe("2 h 35 min");
    // Out of order is the same.
    expect(watchedTime([...twice].reverse(), created, day[0], day[1], now)).toEqual(t);
  });
});
