// The Puppets screen's mock (`/api/puppets`): Tom and Scout locked, one saved puppet of the
// owner's, a drawing that takes a few polls, and a line that "says" silence with real cues so
// the mouth moves in the mock too. The rigs are stand-ins drawn here, not the box's rigs.

import type { Puppet, PuppetJob } from "./client";

const MOCK_THINKING =
  "The owner wants a sea captain. A big white beard means the mouth sits low, so the\n" +
  "mouth rect goes under the mustache line. A peaked cap, a peacoat, a lips mouth.";

function json(body: unknown, status = 200): Response {
  return new Response(body === null ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function rig(key: string, skin: string, coat: string): string {
  return [
    `<svg xmlns="http://www.w3.org/2000/svg" id="${key}" width="100%" height="100%"`,
    ` preserveAspectRatio="xMidYMax meet" viewBox="-260 -250 520 610">`,
    `<g id="${key}-body"><path d="M-200,360 C-200,250 -120,215 0,215 C120,215 200,250 200,360 Z"`,
    ` fill="${coat}"/></g>`,
    `<g id="${key}-head"><circle r="170" fill="${skin}" stroke="#2a323b" stroke-width="7"/>`,
    `<circle id="${key}-eye-l" cx="-60" cy="-30" r="20" fill="#1b1b1b"/>`,
    `<circle id="${key}-eye-r" cx="60" cy="-30" r="20" fill="#1b1b1b"/>`,
    `<g transform="translate(0,80)"><rect id="${key}-mouth" x="-50" y="-30" width="100"`,
    ` height="60" fill="none"/></g></g></svg>`,
  ].join("");
}

function puppet(id: string, key: string, name: string, over: Partial<Puppet> = {}): Puppet {
  const skin = over.prompt?.includes("robot") ? "#ffb84d" : "#e7b791";
  return {
    id,
    key,
    name,
    prompt: "",
    svg: rig(key, skin, "#5d6b7a"),
    thumb: rig(`${key}t`, skin, "#5d6b7a"),
    mouth: { style: "lips", line: "#3e2718", fill: "#4a1616", tongue: "#c9605a" },
    motion: { bob: 0.5, blink: 0.5, brow: 0.5 },
    voice: "kokoro-am_michael",
    speed: 1,
    seed: 7,
    kept: true,
    locked: false,
    ...over,
  };
}

const PUPPETS: Puppet[] = [
  puppet("tom", "tom", "Tinker Tom", { locked: true }),
  puppet("scout", "scout", "Scout", { locked: true, seed: 11, prompt: "a robot" }),
  puppet("0b6a54f2-5d1e-4c8e-9f0a-3e2d1c4b5a69", "p0b6a54f25d1e4c", "Grandpa Walt", {
    prompt: "A kind grandpa in a cardigan",
    seed: 71,
  }),
];

const JOBS = new Map<string, { polls: number; job: PuppetJob }>();
let made = 0;

/** A WAV of silence `seconds` long, as base64: the mock has no voice, only its length. */
function silence(seconds: number): string {
  const rate = 8000;
  const n = Math.round(rate * seconds);
  const buf = new DataView(new ArrayBuffer(44 + n));
  const text = (at: number, s: string) => {
    for (let i = 0; i < s.length; i++) buf.setUint8(at + i, s.charCodeAt(i));
  };
  text(0, "RIFF");
  buf.setUint32(4, 36 + n, true);
  text(8, "WAVEfmt ");
  buf.setUint32(16, 16, true);
  buf.setUint16(20, 1, true);
  buf.setUint16(22, 1, true);
  buf.setUint32(24, rate, true);
  buf.setUint32(28, rate, true);
  buf.setUint16(32, 1, true);
  buf.setUint16(34, 8, true);
  text(36, "data");
  buf.setUint32(40, n, true);
  for (let i = 0; i < n; i++) buf.setUint8(44 + i, 128);
  let bin = "";
  const bytes = new Uint8Array(buf.buffer);
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i] ?? 0);
  return btoa(bin);
}

function body(init?: RequestInit): Record<string, unknown> {
  return typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : {};
}

export function mockPuppets(url: URL, method: string, init?: RequestInit): Response | null {
  const path = url.pathname;
  if (path === "/api/puppets" && method === "GET") {
    const drafts = url.searchParams.get("drafts") === "true";
    return json({
      puppets: PUPPETS.filter((p) => drafts || p.kept),
      voices: ["kokoro-am_michael", "kokoro-af_sky"],
    });
  }
  if (path === "/api/puppets/generate" && method === "POST") {
    const words = String(body(init).words ?? "");
    made += 1;
    const id = `5e1f0c2a-0000-4000-8000-00000000000${made % 10}`;
    const fresh = puppet(id, `p5e1f0c2a0000${made % 10}`, `New puppet ${made}`, {
      prompt: words,
      kept: false,
      seed: 100 + made,
    });
    const job: PuppetJob = {
      job_id: `job-${made}`,
      words,
      status: "drawing",
      puppet: null,
      error: "",
    };
    JOBS.set(job.job_id, { polls: 0, job: { ...job, status: "done", puppet: fresh } });
    PUPPETS.push(fresh);
    return json(job, 202);
  }
  if (path === "/api/puppets/jobs" && method === "GET") {
    return json({ jobs: [...JOBS.values()].map((h) => h.job).reverse() });
  }
  const stopMatch = path.match(/^\/api\/puppets\/jobs\/([^/]+)\/stop$/);
  if (stopMatch && method === "POST") {
    const held = JOBS.get(decodeURIComponent(stopMatch[1] ?? ""));
    if (!held) return json({ detail: "No such drawing." }, 404);
    held.job = { ...held.job, status: "stopped", puppet: null };
    return json(held.job);
  }
  const liveMatch = path.match(/^\/api\/puppets\/jobs\/([^/]+)\/live$/);
  if (liveMatch && method === "GET") {
    if (!JOBS.has(decodeURIComponent(liveMatch[1] ?? ""))) {
      return json({ detail: "No such drawing." }, 404);
    }
    // Word by word, as the box streams a model's thinking, over the drawing's few polls.
    const words = MOCK_THINKING.split(/(?<= )/);
    const enc = new TextEncoder();
    const frame = (e: unknown) => enc.encode(`data: ${JSON.stringify(e)}\n\n`);
    const stream = new ReadableStream<Uint8Array>({
      async start(controller) {
        controller.enqueue(frame({ type: "snapshot", thinking: "", written: 0 }));
        for (const w of words) {
          await new Promise((r) => setTimeout(r, 60));
          controller.enqueue(frame({ type: "thinking", text: w }));
        }
        controller.enqueue(frame({ type: "written", written: 2400 }));
        controller.enqueue(frame({ type: "end", status: "done" }));
        controller.close();
      },
    });
    return new Response(stream, { headers: { "Content-Type": "text/event-stream" } });
  }
  const jobMatch = path.match(/^\/api\/puppets\/jobs\/([^/]+)$/);
  if (jobMatch && method === "GET") {
    const held = JOBS.get(decodeURIComponent(jobMatch[1] ?? ""));
    if (!held) return json({ detail: "No such drawing." }, 404);
    held.polls += 1;
    // The poll carries the result only; the thinking streams on the live route.
    return json(
      held.polls < 3
        ? { ...held.job, status: "drawing", puppet: null }
        : { ...held.job, thinking: MOCK_THINKING },
    );
  }
  const sayMatch = path.match(/^\/api\/puppets\/([^/]+)\/say$/);
  if (sayMatch && method === "POST") {
    const words = String(body(init).text ?? "").trim();
    const dur = Math.min(8, 0.4 + words.split(/\s+/).length * 0.32);
    const shapes = ["B", "C", "D", "E", "F", "C", "B", "G", "H", "A"];
    const cues = [];
    for (let t = 0, i = 0; t < dur - 0.1; t += 0.12, i++) {
      cues.push({
        start: t,
        end: Math.min(dur, t + 0.12),
        value: shapes[i % shapes.length] ?? "B",
      });
    }
    return json({ audio: silence(dur), media_type: "audio/wav", duration_s: dur, cues });
  }
  const one = path.match(/^\/api\/puppets\/([^/]+)$/);
  if (one) {
    const id = decodeURIComponent(one[1] ?? "");
    const at = PUPPETS.findIndex((p) => p.id === id);
    const found = PUPPETS[at];
    if (!found) return json({ detail: "No such puppet." }, 404);
    if (method === "GET") return json(found);
    if (method === "PATCH") {
      const change = body(init);
      const next = {
        ...found,
        ...(typeof change.name === "string" ? { name: change.name } : {}),
        ...(change.kept === true ? { kept: true } : {}),
      };
      PUPPETS[at] = next;
      return json(next);
    }
    if (method === "DELETE") {
      if (found.locked) return json({ detail: "Tom and Scout are locked." }, 409);
      PUPPETS.splice(at, 1);
      return json(null, 204);
    }
  }
  return null;
}
