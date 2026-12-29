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
  liveWatch,
  midnights,
  normalMac,
  pct,
  privateMac,
  runsOf,
  stretches,
  tickLabel,
  ticks,
  transitions,
  unknownFrom,
  uptime,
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
