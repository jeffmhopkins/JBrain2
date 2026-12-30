// The watched devices for `npm run dev:mock` (docs/mocks/lan-devices/c-timeline-lanes.html's
// fixture): a made-up week for four devices, relative to now, and a made-up Wi-Fi to pick from.
// Placeholder names and addresses only.

import type { LanDevice, LanDeviceInput, LanNeighbor, LanSpan, Task } from "./client";

const MIN = 60_000;
const DAY = 1440 * MIN;

let seed = 11;
const rnd = () => {
  seed = (seed * 9301 + 49297) % 233280;
  return seed / 233280;
};
const R = (a: number, b: number) => Math.round(a + rnd() * (b - a));

/** [start, end] in minutes after the first local midnight of the week; end null is open. */
type M = [number, number | null];

function pixel(today: number): M[] {
  const s: M[] = [];
  for (let d = 0; d < 6; d++) {
    const o = d * 1440;
    if (d === 3 || d === 4) {
      const out = R(600, 780);
      s.push([o, o + out], [o + out + R(70, 160), o + 1440]);
    } else s.push([o, o + R(470, 505)], [o + R(1040, 1100), o + 1440]);
  }
  const t = 6 * 1440;
  s.push([t, t + 490], [t + 750, today >= 760 ? null : t + 760]);
  return s;
}

function quorra(): M[] {
  const s: M[] = [];
  for (let d = 0; d < 6; d++) {
    const o = d * 1440;
    s.push([o, o + R(420, 450)]);
    let m = R(900, 960);
    while (m < 1410) {
      const on = R(18, 95);
      s.push([o + m, o + Math.min(1440, m + on)]);
      m += on + R(6, 40);
    }
  }
  const t = 6 * 1440;
  s.push([t, t + 445], [t + 770, t + 845]);
  return s;
}

const tv = (): M[] => [
  [0, 2 * 1440 + 200],
  [2 * 1440 + 204, 6 * 1440 + 190],
  [6 * 1440 + 194, null],
];
const printer = (): M[] => [
  [0, 3 * 1440 + 610],
  [3 * 1440 + 640, 5 * 1440 + 1082],
];

function merge(s: M[]): M[] {
  const out: M[] = [];
  for (const x of [...s].sort((a, b) => a[0] - b[0])) {
    const last = out[out.length - 1];
    if (last && last[1] !== null && x[0] <= last[1]) {
      last[1] = x[1] === null ? null : Math.max(last[1], x[1]);
    } else out.push([x[0], x[1]]);
  }
  return out;
}

interface MockDevice {
  d: Omit<LanDevice, "spans" | "online_s_24h" | "online_s_7d">;
  spans: LanSpan[];
}

function week0(now: number): number {
  const d = new Date(now);
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() - 6);
  return d.getTime();
}

function build(now: number): MockDevice[] {
  seed = 11;
  const start = week0(now);
  const nowMin = (now - start) / MIN;
  const todayMin = nowMin - 6 * 1440;
  const toSpans = (m: M[], waitS: number): LanSpan[] =>
    merge(m)
      .filter((x) => x[0] < nowMin)
      .map(([a, b]) => {
        const open = b === null || b >= nowMin;
        const on = new Date(start + a * MIN).toISOString();
        const off = open ? null : new Date(start + (b as number) * MIN).toISOString();
        const noticed = open ? null : new Date(start + (b as number) * MIN + waitS * 1000);
        return {
          online_at: on,
          last_seen_at: off ?? new Date(now - 12_000).toISOString(),
          offline_at: off,
          closed_at: noticed && noticed.getTime() <= now ? noticed.toISOString() : null,
        };
      })
      .reverse();
  const made = (
    id: string,
    name: string,
    mac: string,
    ip: string,
    wait: number,
    notify: { offline: boolean; online: boolean },
    m: M[],
  ): MockDevice => {
    const spans = toSpans(m, wait);
    const last = spans[0];
    const online = !!last && last.offline_at === null;
    return {
      d: {
        id,
        name,
        mac,
        private: (Number.parseInt(mac.slice(0, 2), 16) & 2) !== 0,
        last_ip: ip,
        offline_after_s: wait,
        notify_offline: notify.offline,
        notify_online: notify.online,
        online,
        state_since: last ? (online ? last.online_at : last.offline_at) : null,
        last_seen_at: last ? last.last_seen_at : null,
        created_at: new Date(start - 3 * DAY).toISOString(),
      },
      spans,
    };
  };
  const BOTH = { offline: true, online: true };
  const OFF = { offline: false, online: false };
  const LEAVING_ONLY = { offline: true, online: false };
  return [
    made(
      "d-pixel",
      "Jeff's Pixel",
      "aa:bb:cc:00:00:01",
      "192.168.1.54",
      300,
      BOTH,
      pixel(todayMin),
    ),
    made("d-quorra", "Quorra's phone", "aa:bb:cc:00:00:02", "192.168.1.58", 300, OFF, quorra()),
    made("d-tv", "Living room TV", "a8:bb:cc:00:00:03", "192.168.1.30", 60, OFF, tv()),
    made("d-printer", "Printer", "a8:bb:cc:00:00:04", "192.168.1.23", 60, LEAVING_ONLY, printer()),
  ];
}

let devices: MockDevice[] | null = null;
const removed = new Set<string>();
const added: MockDevice[] = [];
const changed = new Map<string, Partial<LanDevice>>();

function all(now: number): MockDevice[] {
  devices = build(now);
  return [...devices, ...added]
    .filter((x) => !removed.has(x.d.id))
    .map((x) => ({ ...x, d: { ...x.d, ...(changed.get(x.d.id) ?? {}) } }));
}

function seconds(spans: LanSpan[], from: number, to: number): number {
  let t = 0;
  for (const s of spans) {
    const a = Math.max(Date.parse(s.online_at), from);
    const b = Math.min(s.offline_at ? Date.parse(s.offline_at) : to, to);
    if (b > a) t += b - a;
  }
  return Math.round(t / 1000);
}

function full(x: MockDevice, now: number, since: number): LanDevice {
  return {
    ...x.d,
    online_s_24h: seconds(x.spans, now - DAY, now),
    online_s_7d: seconds(x.spans, now - 7 * DAY, now),
    spans: x.spans.filter((s) => s.offline_at === null || Date.parse(s.offline_at) >= since),
  };
}

const NEIGHBORS: Omit<LanNeighbor, "watched">[] = [
  { ip: "192.168.1.1", mac: "a8:bb:cc:00:00:10", private: false, hostname: "router.lan" },
  { ip: "192.168.1.23", mac: "a8:bb:cc:00:00:04", private: false, hostname: "HPLJ-M234" },
  { ip: "192.168.1.30", mac: "a8:bb:cc:00:00:03", private: false, hostname: "Samsung-TV" },
  { ip: "192.168.1.33", mac: "a8:bb:cc:00:00:11", private: false, hostname: "chromecast" },
  { ip: "192.168.1.40", mac: "a8:bb:cc:00:00:12", private: false, hostname: "echo-kitchen" },
  { ip: "192.168.1.54", mac: "aa:bb:cc:00:00:01", private: true, hostname: null },
  { ip: "192.168.1.61", mac: "aa:bb:cc:00:00:13", private: true, hostname: null },
  { ip: "192.168.1.62", mac: "aa:bb:cc:00:00:14", private: true, hostname: "Galaxy-Tab-A9" },
  { ip: "192.168.1.70", mac: "a8:bb:cc:00:00:15", private: false, hostname: null },
  { ip: "192.168.1.71", mac: "a8:bb:cc:00:00:16", private: false, hostname: "roku-ultra" },
];

/** Two device tasks on Jeff's Pixel, for the Tasks list and the device page. */
export function mockLanTasks(base: Task): Task[] {
  const t = (id: string, name: string, prompt: string, edge: "online" | "offline"): Task => ({
    ...base,
    id,
    name,
    prompt,
    schedule_kind: "on_device",
    schedule_freq: null,
    schedule_time: null,
    device_id: "d-pixel",
    device_transition: edge,
    allowances: { cast_tvs: [], tools_off: [], tools_on: ["location"] },
  });
  return [
    t(
      "mock-task-lan-1",
      "Phone off the Wi-Fi",
      "Tell me my phone left the Wi-Fi, and when.",
      "offline",
    ),
    t(
      "mock-task-lan-2",
      "Phone back on the Wi-Fi",
      "Tell me my phone is back on the Wi-Fi.",
      "online",
    ),
  ];
}

export function lanRoute(
  path: string,
  method: string,
  url: URL,
  init: RequestInit | undefined,
  json: (body: unknown, status?: number) => Response,
): Response | null {
  const now = Date.now();
  if (path === "/api/lan-devices" && method === "GET") {
    const range = url.searchParams.get("range") === "7d" ? "7d" : "24h";
    const since = now - (range === "7d" ? 7 : 1) * DAY;
    return json({
      now: new Date(now).toISOString(),
      range,
      devices: all(now).map((x) => full(x, now, since)),
      watch: {
        state: "ok",
        at: new Date(now).toISOString(),
        checked_at: new Date(now).toISOString(),
      },
    });
  }
  if (path === "/api/lan-devices" && method === "POST") {
    const body = JSON.parse(String(init?.body ?? "{}")) as LanDeviceInput;
    const d: MockDevice = {
      d: {
        id: `d-${added.length + 1}`,
        name: body.name,
        mac: body.mac,
        private: (Number.parseInt(body.mac.slice(0, 2), 16) & 2) !== 0,
        last_ip: null,
        offline_after_s: body.offline_after_s,
        notify_offline: body.notify_offline,
        notify_online: body.notify_online,
        online: null,
        state_since: null,
        last_seen_at: null,
        created_at: new Date(now).toISOString(),
      },
      spans: [],
    };
    added.push(d);
    return json(full(d, now, now), 201);
  }
  if (path === "/api/lan-devices/discover" && method === "POST") {
    const byMac = new Map(all(now).map((x) => [x.d.mac, x.d.id]));
    return json({
      devices: NEIGHBORS.map((n) => ({ ...n, watched: byMac.get(n.mac) ?? null })),
      address: "192.168.1.10",
      gateway: "192.168.1.1",
    });
  }
  const spans = path.match(/^\/api\/lan-devices\/([^/]+)\/spans$/);
  if (spans && method === "GET") {
    const x = all(now).find((y) => y.d.id === spans[1]);
    if (!x) return json({ detail: "no such watched device" }, 404);
    const since = Date.parse(url.searchParams.get("since") ?? "") || now - 7 * DAY;
    return json({ now, since, spans: full(x, now, since).spans });
  }
  const one = path.match(/^\/api\/lan-devices\/([^/]+)$/);
  if (one) {
    const id = one[1] as string;
    const x = all(now).find((y) => y.d.id === id);
    if (!x) return json({ detail: "no such watched device" }, 404);
    if (method === "PATCH") {
      const patch = JSON.parse(String(init?.body ?? "{}")) as Partial<LanDevice>;
      changed.set(id, { ...(changed.get(id) ?? {}), ...patch });
      return json(full({ ...x, d: { ...x.d, ...patch } }, now, now - DAY));
    }
    if (method === "DELETE") {
      removed.add(id);
      return new Response(null, { status: 204 });
    }
  }
  return null;
}
