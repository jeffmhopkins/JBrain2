// `npm run dev:mock` fixtures for the Coder screens (CODER_SESSIONS_PLAN C4): four sessions in
// the states the binding mock draws (running with a held turn, starting, stopped, lost), and
// a running session's chat with a plan, Worked rows grouped by kind, and an edit's diff.
// Kept out of mock.ts, which is long enough; `mockCoder` answers a Coder path or returns null.

import type { CoderSession, NetworkMode } from "../coder/types";

const MINUTE = 60_000;
const iso = (msAgo: number): string => new Date(Date.now() - msAgo).toISOString();
const ahead = (ms: number): string => new Date(Date.now() + ms).toISOString();

function row(over: Partial<CoderSession> & Pick<CoderSession, "sid">): CoderSession {
  return {
    owner_id: "owner",
    session_id: null,
    state: "running",
    repo_url: "https://github.com/acme/widgets",
    branch: "main",
    model: "Flash-Next",
    network_mode: "code",
    extra_hosts: [],
    turn_open_until: null,
    created_at: iso(30 * MINUTE),
    last_owner_activity_at: iso(MINUTE),
    started_at: iso(30 * MINUTE),
    stopped_reason: null,
    desktop: false,
    hold: null,
    ...over,
  };
}

let sessions: CoderSession[] = [];
// Polls a starting session takes before it is running, so the list's poll is visible.
let startPolls = 0;

function seed(): CoderSession[] {
  return [
    row({
      sid: "cs-widgets",
      session_id: "coder-chat-widgets",
      turn_open_until: ahead(10 * MINUTE),
      hold: { reason: "busy", since: iso(42_000) },
      last_owner_activity_at: iso(20_000),
    }),
    row({
      sid: "cs-tidepool",
      session_id: "coder-chat-tidepool",
      state: "creating",
      repo_url: "https://github.com/orbit-labs/tidepool",
      branch: "fix/flaky-retry",
      network_mode: "off",
      created_at: iso(18_000),
      last_owner_activity_at: iso(18_000),
      started_at: null,
    }),
    row({
      sid: "cs-gardenlog",
      session_id: "coder-chat-gardenlog",
      state: "stopped",
      repo_url: "https://github.com/fernhollow/gardenlog",
      network_mode: "web",
      last_owner_activity_at: iso(90 * MINUTE),
      stopped_reason: "idle for 4 h",
    }),
    row({
      sid: "cs-static",
      session_id: "coder-chat-static",
      state: "lost",
      repo_url: "https://github.com/lumen-press/static-site",
      branch: "dev",
      last_owner_activity_at: iso(3 * 60 * MINUTE),
      stopped_reason: "the sandbox exited",
    }),
    row({
      sid: "cs-kestrel",
      session_id: "coder-chat-kestrel",
      state: "stopped",
      repo_url: "https://codeberg.org/kestrel/field-notes",
      network_mode: "off",
      created_at: iso(3 * 24 * 60 * MINUTE),
      last_owner_activity_at: iso(3 * 24 * 60 * MINUTE),
      stopped_reason: "owner",
    }),
  ];
}

function sessionsNow(): CoderSession[] {
  if (sessions.length === 0) sessions = seed();
  return sessions;
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function advance(): void {
  startPolls += 1;
  if (startPolls < 3) return;
  sessions = sessionsNow().map((s) =>
    s.state === "creating"
      ? { ...s, state: "running", started_at: s.started_at ?? iso(0) }
      : s.state === "deleting"
        ? { ...s, state: "deleted" }
        : s,
  );
}

/** The chat sessions behind the Coder rows, for `/api/sessions`. */
export function coderAgentSessions(): Record<string, unknown>[] {
  return sessionsNow().map((s) => ({
    id: s.session_id,
    title: s.repo_url.replace(/^https:\/\/[^/]+\//, ""),
    status: "active",
    agent: "coder",
    domain_scopes: [],
    subject_ids: [],
    created_at: s.created_at,
    last_active_at: s.last_owner_activity_at,
    turn_count: s.sid === "cs-widgets" ? 1 : 0,
    context_tokens: s.sid === "cs-widgets" ? 36_000 : null,
    context_window: s.sid === "cs-widgets" ? 128_000 : null,
  }));
}

const FETCH_DIFF = `--- src/widgets/fetch.py
+++ src/widgets/fetch.py
@@ -41,9 +41,13 @@ def fetch_batch(urls, session):
-    while True:
+    for attempt in range(MAX_ATTEMPTS):
         try:
             return session.get_many(urls, timeout=5)
         except Timeout:
-            continue
+            if attempt == MAX_ATTEMPTS - 1:
+                raise
+            time.sleep(min(delay, 8.0))
+            delay *= 2
`;

function step(id: string, kind: string, args: Record<string, unknown>, extra = {}) {
  return { id, name: `coder.${kind}`, ok: true, args, sources: [], ...extra };
}

/** The running session's chat, as the transcript route (and a live snapshot's `plan`) gives it. */
export function coderTranscript(sessionId: string): unknown[] | null {
  if (sessionId !== "coder-chat-widgets") return null;
  const read = (id: string, path: string) =>
    step(id, "read", { title: `Read ${path}`, locations: [path] });
  return [
    {
      role: "user",
      content:
        "fetch_batch swallows timeouts and retries forever. Give it a capped exponential backoff and a test for the timeout path.",
      tools: [],
      attachments: [],
    },
    {
      role: "assistant",
      content:
        "`fetch_batch` now gives up after five tries, doubling the wait from 0.5 s to at most 8 s, and re-raises the last `Timeout` so callers see it. The upstream notes are at [the retry guide](https://docs.example.org/retries). Next, a test that forces three timeouts and then a success.",
      reasoning:
        "The loop never exits on Timeout. I'll bound it by MAX_ATTEMPTS and back off between tries, then cover it with a test.",
      elapsed_ms: 31_000,
      plan: [
        {
          content: "Find where fetch_batch swallows timeouts",
          status: "completed",
          priority: "high",
        },
        {
          content: "Replace the bare retry with capped backoff",
          status: "completed",
          priority: "high",
        },
        { content: "Add a test for the timeout path", status: "in_progress", priority: "medium" },
        { content: "Run the whole suite", status: "pending", priority: "low" },
      ],
      tools: [
        read("r1", "src/widgets/fetch.py"),
        read("r2", "src/widgets/retry.py"),
        read("r3", "tests/test_fetch.py"),
        read("r4", "pyproject.toml"),
        step(
          "x1",
          "execute",
          { title: 'rg -n "except Timeout" src', locations: [] },
          { summary: "src/widgets/fetch.py:44" },
        ),
        step(
          "x2",
          "execute",
          { title: "pytest -q tests/test_fetch.py", locations: [] },
          { summary: "6 passed in 0.41s" },
        ),
        step(
          "x3",
          "execute",
          { title: "python -m mypy src/widgets", locations: [] },
          { summary: "Success: no issues found" },
        ),
        step(
          "e1",
          "edit",
          { title: "Edit src/widgets/fetch.py", locations: ["src/widgets/fetch.py"] },
          {
            view: {
              view: "diff",
              surface: "inline",
              refs: [],
              data: {
                path: "src/widgets/fetch.py",
                diff: FETCH_DIFF,
                added: 5,
                removed: 2,
                truncated: false,
              },
            },
          },
        ),
        step(
          "e2",
          "edit",
          { title: "Edit tests/test_fetch.py", locations: ["tests/test_fetch.py"] },
          {
            view: {
              view: "diff",
              surface: "inline",
              refs: [],
              data: {
                path: "tests/test_fetch.py",
                too_large: true,
                note: "24 lines changed, too large to show",
              },
            },
          },
        ),
      ],
    },
  ];
}

function sidOf(path: string): string {
  return decodeURIComponent(path.split("/")[4] ?? "");
}

/** Answer a Coder route, or null for any other path. */
export function mockCoder(path: string, method: string, body: unknown): Response | null {
  if (!path.startsWith("/api/coder/")) return null;
  const all = sessionsNow();
  if (path === "/api/coder/settings" && method === "GET") {
    return json({ coder_max_live: 3, coder_code_hosts: [], code_hosts_default: [] });
  }
  if (path === "/api/coder/sessions" && method === "GET") {
    advance();
    return json(sessionsNow());
  }
  if (path === "/api/coder/sessions" && method === "POST") {
    const b = body as {
      repo_url: string;
      branch: string;
      network_mode: NetworkMode;
      desktop?: boolean;
    };
    if (b.repo_url && !b.repo_url.startsWith("https://")) {
      return json({ detail: "only public https repositories" }, 422);
    }
    const live = all.find((s) => s.state === "creating" || s.state === "running");
    if (all.filter((s) => s.state === "creating" || s.state === "running").length >= 3) {
      return json({ detail: "3 Coder sessions are live; stop one first" }, 409);
    }
    const created = row({
      sid: `cs-${Math.random().toString(36).slice(2, 8)}`,
      session_id: `coder-chat-${Date.now()}`,
      state: "creating",
      repo_url: b.repo_url,
      branch: b.branch,
      network_mode: b.network_mode,
      desktop: b.desktop === true,
      model: live?.model ?? "Flash-Next",
      created_at: iso(0),
      last_owner_activity_at: iso(0),
      started_at: null,
    });
    sessions = [created, ...all];
    startPolls = 0;
    return json(created, 202);
  }
  const sid = sidOf(path);
  const found = all.find((s) => s.sid === sid);
  if (!found) return json({ detail: "no such Coder session" }, 404);
  const put = (next: CoderSession) => {
    sessions = sessionsNow().map((s) => (s.sid === sid ? next : s));
    return next;
  };
  if (path.endsWith("/start") && method === "POST") {
    if (found.state !== "stopped") {
      return json(
        { detail: `the Coder session is ${found.state}; only a stopped session starts` },
        409,
      );
    }
    startPolls = 0;
    const desktop = (body as { desktop?: boolean } | null)?.desktop ?? found.desktop;
    return json(
      put({ ...found, state: "creating", started_at: iso(0), stopped_reason: null, desktop }),
      202,
    );
  }
  if (path.endsWith("/vnc-ticket") && method === "POST") {
    // The viewer's socket is the box's; a mock has no desktop to stream.
    return json({ detail: "the live desktop needs a real box" }, 409);
  }
  if (path.endsWith("/stop") && method === "POST") {
    return json(
      put({
        ...found,
        state: "stopped",
        stopped_reason: "owner",
        hold: null,
        turn_open_until: null,
      }),
    );
  }
  if (method === "DELETE") {
    startPolls = 0;
    return json(put({ ...found, state: "deleting" }), 202);
  }
  if (method === "PATCH") {
    const b = body as { network_mode: NetworkMode };
    return json({ ...put({ ...found, network_mode: b.network_mode }), tunnels_cut: null });
  }
  if (method === "GET") {
    advance();
    const now = sessionsNow().find((s) => s.sid === sid) ?? found;
    return json({ ...now, live: null });
  }
  return null;
}
