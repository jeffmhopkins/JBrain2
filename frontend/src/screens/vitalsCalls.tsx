// Box vitals: the model calls, each saying what it is, where it came from, why it ran, and
// how fast it read and wrote (docs/mocks/vitals-v2/, mock A; the Speed tab from mock C).

import { type ReactNode, useState } from "react";

import type { CallSpeed, ModelCall, ModelCallGroup, ModelCalls, ModelSpeed } from "../api/client";
import { ChevronLeftIcon, ChevronRightIcon } from "../components/icons";

/** The features the page colors by, in a fixed order so a color always means one thing. */
export const ACTIVITIES = [
  { key: "chat", name: "Chat & assistant", color: "var(--steel)" },
  { key: "games", name: "Games & creatures", color: "var(--amber)" },
  { key: "coder", name: "Coder", color: "var(--violet)" },
  { key: "jobs", name: "Background jobs", color: "var(--green)" },
] as const;

export function activityColor(key: string): string {
  return ACTIVITIES.find((a) => a.key === key)?.color ?? "var(--text-3)";
}

/** How many rows a list shows before it offers the rest, on every list of the screen.
 *
 *  Chosen at the GUI gate — option J, `docs/mocks/vitals-scrolling/j-capped-lists.html`,
 *  over K (a collapsing graph header) and L (segmented lists). Four is the most a section
 *  can carry and still leave the next section's heading on screen. */
export const ROW_CAP = 4;

type Named = { kind: string; caller: string; who: string; label: string };

/** What a call is, in the owner's words. A described call says it itself ("Campaign GM");
 *  one from before calls were described, or made outside any scope, falls back on its
 *  caller and task label. */
export function callTitle(c: Named): string {
  if (c.kind !== "") return c.kind;
  if (c.caller === "creature") {
    const doing: Record<string, string> = {
      think: "thinking",
      "warm-up": "warming up",
      replay: "replaying a turn",
    };
    return `${c.who === "" ? "creature" : c.who} ${doing[c.label] ?? c.label}`;
  }
  if (c.caller === "code") return `code mode: ${c.label}`;
  return c.label;
}

/** Where it came from: the chat, campaign, repo or job, else a creature's name. */
function callWhere(c: { subject: string; who: string; kind: string }): string {
  if (c.subject !== "") return c.subject;
  return c.kind !== "" ? c.who : "";
}

export function formatCount(n: number): string {
  if (n < 1000) return String(n);
  if (n < 1_000_000) return `${(n / 1000).toFixed(n < 10_000 ? 1 : 0)}k`;
  return `${(n / 1_000_000).toFixed(1)}M`;
}

export function formatRate(tps: number | null): string {
  if (tps === null) return "—";
  return `${tps >= 100 ? Math.round(tps) : tps.toFixed(tps >= 10 ? 0 : 1)} t/s`;
}

export function formatDuration(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${String(s % 60).padStart(2, "0")}s`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}h ${String(m % 60).padStart(2, "0")}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

function ago(atMs: number, now: number): string {
  const s = Math.max(0, Math.round((now - atMs) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 172_800) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86_400)}d ago`;
}

function cachedShare(input: number | null, cached: number | null): string {
  if (input === null || input === 0 || cached === null || cached === 0) return "";
  return ` · ${Math.round((cached / input) * 100)}% cached`;
}

/** The numbers line under a call: prompt read (and how much came from cache), answer
 *  written, and both speeds. */
function CallNumbers({ call }: { call: ModelCall }) {
  const written = call.output_tokens ?? call.live_tokens;
  return (
    <span className="vc-nums">
      {call.input_tokens !== null && (
        <span>
          <b>{formatCount(call.input_tokens)}</b> in
          {cachedShare(call.input_tokens, call.cached_tokens)}
        </span>
      )}
      {written !== null && (
        <span>
          <b>{formatCount(written)}</b> out
        </span>
      )}
      {call.prefill_tps !== null && <span>prefill {formatRate(call.prefill_tps)}</span>}
      {call.decode_tps !== null && <span>decode {formatRate(call.decode_tps)}</span>}
      <span>
        {call.model}
        {call.local ? "" : " · cloud"}
      </span>
    </span>
  );
}

function Stripe({ activity }: { activity: string }) {
  return <span className="vc-stripe" style={{ background: activityColor(activity) }} />;
}

/** A running call: what it is, where from, why, and what it is doing this second. */
function RunningCall({
  call,
  now,
  onOpen,
}: {
  call: ModelCall;
  now: number;
  onOpen: (call: ModelCall) => void;
}) {
  const reading = call.first_token_ms === null;
  const where = callWhere(call);
  return (
    <button type="button" className="vc-call" onClick={() => onOpen(call)}>
      <Stripe activity={call.activity} />
      <span className="vc-body">
        <span className="vc-what">
          <i className="vitals-dot run" />
          <span className="t">{callTitle(call)}</span>
          {!call.local && <span className="kind">cloud</span>}
          <span className="el">{formatDuration(now - call.started_ms)}</span>
        </span>
        {where !== "" && <span className="vc-where">{where}</span>}
        {call.purpose !== "" && <span className="vc-why">{call.purpose}</span>}
        <span className="vc-phase">
          {reading ? (
            "reading the prompt…"
          ) : (
            <>
              writing · <b>{formatRate(call.decode_tps)}</b>
            </>
          )}
        </span>
        <CallNumbers call={call} />
      </span>
      <ChevronRightIcon size={16} />
    </button>
  );
}

/** A settled call, one line of each. */
export function CallRow({
  call,
  now,
  onOpen,
}: {
  call: ModelCall;
  now: number;
  onOpen: (call: ModelCall) => void;
}) {
  const where = callWhere(call);
  const ended = call.status === "failed" || call.status === "stopped";
  const took = (call.ended_ms ?? now) - call.started_ms;
  return (
    <button type="button" className="vc-call compact" onClick={() => onOpen(call)}>
      <Stripe activity={call.activity} />
      <span className="vc-body">
        <span className="vc-what">
          <span className="t">{callTitle(call)}</span>
          {!call.local && <span className="kind">cloud</span>}
          {ended && <span className="kind bad">{call.status}</span>}
          <span className="el dim">
            {formatDuration(took)} · {ago(call.started_ms, now)}
          </span>
        </span>
        {where !== "" && <span className="vc-where">{where}</span>}
        {ended && call.error !== "" && <span className="vc-where bad">{call.error}</span>}
        <CallNumbers call={call} />
      </span>
      <ChevronRightIcon size={16} />
    </button>
  );
}

function sameGroup(g: ModelCallGroup, c: ModelCall): boolean {
  return (
    g.activity === c.activity &&
    g.kind === c.kind &&
    g.subject === c.subject &&
    g.caller === c.caller &&
    g.who === c.who &&
    g.label === c.label &&
    g.model === c.model
  );
}

/** One thing across the window: a chat, a campaign, a creature, a job kind. Taps open its
 *  newest calls in place. */
function GroupRow({
  group,
  calls,
  now,
  onOpen,
}: {
  group: ModelCallGroup;
  calls: ModelCall[];
  now: number;
  onOpen: (call: ModelCall) => void;
}) {
  const [open, setOpen] = useState(false);
  const where = callWhere(group);
  const mine = open ? calls.filter((c) => sameGroup(group, c)) : [];
  return (
    <>
      <button
        type="button"
        className="vc-call compact"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <Stripe activity={group.activity} />
        <span className="vc-body">
          <span className="vc-what">
            <span className="t">{callTitle(group)}</span>
            {!group.local && <span className="kind">cloud</span>}
            <span className="el dim">
              {formatDuration(group.busy_ms)}
              {group.last_ms !== null && ` · ${ago(group.last_ms, now)}`}
            </span>
          </span>
          {where !== "" && <span className="vc-where">{where}</span>}
          <span className="vc-nums">
            <span>
              <b>{group.calls}</b> {group.calls === 1 ? "call" : "calls"}
              {group.failed > 0 && `, ${group.failed} failed`}
            </span>
            {group.input_tokens > 0 && (
              <span>
                <b>{formatCount(group.input_tokens)}</b> in
                {cachedShare(group.input_tokens, group.cached_tokens)}
              </span>
            )}
            {group.output_tokens > 0 && (
              <span>
                <b>{formatCount(group.output_tokens)}</b> out
              </span>
            )}
            {group.prefill_tps !== null && <span>prefill {formatRate(group.prefill_tps)}</span>}
            {group.decode_tps !== null && <span>decode {formatRate(group.decode_tps)}</span>}
            <span>{group.model}</span>
          </span>
        </span>
      </button>
      {open &&
        (mine.length > 0 ? (
          mine.map((c) => <CallRow key={c.id} call={c} now={now} onOpen={onOpen} />)
        ) : (
          <p className="vc-empty">Older than the newest {calls.length} calls kept one by one.</p>
        ))}
    </>
  );
}

function More({
  hidden,
  total,
  open,
  onToggle,
}: {
  hidden: number;
  total: number;
  open: boolean;
  onToggle: () => void;
}) {
  return (
    <button type="button" className="vitals-more" aria-expanded={open} onClick={onToggle}>
      <span>{open ? "Show fewer" : `Show all ${total}`}</span>
      {!open && <span className="hint">{hidden} more</span>}
    </button>
  );
}

/** Running calls first (what the GPU is doing this second), then one row per thing across
 *  the window, then, on request, the newest calls one by one. */
export function CallsSection({
  calls,
  rangeLabel,
  now,
  onOpen,
}: {
  calls: ModelCalls | null;
  rangeLabel: string;
  now: number;
  onOpen: (call: ModelCall) => void;
}) {
  const [all, setAll] = useState(false);
  const [each, setEach] = useState(false);
  if (calls === null) return <p className="vitals-quiet">reading the model calls…</p>;
  const total = calls.groups.reduce((n, g) => n + g.calls, 0);
  const groups = [...calls.groups].sort(
    (a, b) => b.running - a.running || (b.last_ms ?? 0) - (a.last_ms ?? 0),
  );
  const shown = all ? groups : groups.slice(0, ROW_CAP);
  return (
    <>
      {calls.running.length > 0 && (
        <>
          <div className="vitals-sec-head">
            Running now <span className="count live">{calls.running.length}</span>
          </div>
          <section className="vc-list">
            {calls.running.map((c) => (
              <RunningCall key={c.id} call={c} now={now} onOpen={onOpen} />
            ))}
          </section>
        </>
      )}
      <div className="vitals-sec-head">
        Model calls, last {rangeLabel} <span className="count">{formatCount(total)}</span>
      </div>
      {groups.length === 0 ? (
        <p className="vitals-quiet">No model calls in the last {rangeLabel}.</p>
      ) : (
        <section className="vc-list">
          {shown.map((g) => (
            <GroupRow
              key={JSON.stringify([
                g.activity,
                g.kind,
                g.subject,
                g.caller,
                g.who,
                g.label,
                g.model,
              ])}
              group={g}
              calls={calls.calls}
              now={now}
              onOpen={onOpen}
            />
          ))}
          {groups.length > ROW_CAP && (
            <More
              hidden={groups.length - shown.length}
              total={groups.length}
              open={all}
              onToggle={() => setAll((v) => !v)}
            />
          )}
          <button
            type="button"
            className="vitals-more"
            aria-expanded={each}
            onClick={() => setEach((v) => !v)}
          >
            <span>{each ? "Hide each call" : "Show each call"}</span>
            <span className="hint">
              {calls.calls.length < total ? `newest ${calls.calls.length}` : `${total}`}
            </span>
          </button>
          {each &&
            calls.calls.map((c) => <CallRow key={c.id} call={c} now={now} onOpen={onOpen} />)}
        </section>
      )}
      <p className="vitals-note">
        Every call to a model, whoever made it. Prefill is the prompt read fresh (not from cache);
        decode is the answer written. Cloud calls are listed but use no GPU.
      </p>
    </>
  );
}

function Metric({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="vc-metric">
      <span>{k}</span>
      <b>{v}</b>
    </div>
  );
}

/** Level 2: one call, whichever list it was opened from. */
export function CallDetail({
  call,
  now,
  onClose,
  turnAction,
}: {
  call: ModelCall;
  now: number;
  onClose: () => void;
  /** "Turn details" for a chat call whose turn is in the run log, or nothing. */
  turnAction: ReactNode;
}) {
  const running = call.ended_ms === null;
  const end = call.ended_ms ?? now;
  const first = call.first_token_ms;
  const prefillMs = first !== null ? first - call.started_ms : end - call.started_ms;
  const writeMs = first !== null ? end - first : 0;
  const where = callWhere(call);
  const fresh =
    call.input_tokens !== null ? Math.max(0, call.input_tokens - (call.cached_tokens ?? 0)) : null;
  const status = running
    ? "Running"
    : call.status === "ok"
      ? "Finished"
      : call.status.charAt(0).toUpperCase() + call.status.slice(1);
  return (
    <div className="subscreen vitals-level2">
      <header className="top-bar">
        <button type="button" className="back-btn" onClick={onClose} aria-label="Back">
          <ChevronLeftIcon size={22} />
          <span className="screen-title">{callTitle(call)}</span>
        </button>
      </header>
      <main className="screen-body vitals-detail">
        <section className="card vc-hero">
          <div className="vc-hero-top">
            <i
              className={`vitals-dot ${running ? "run" : call.status === "ok" ? "done" : "err"}`}
            />
            <span>
              {status} · {formatDuration(end - call.started_ms)} · started{" "}
              {new Date(call.started_ms).toLocaleTimeString([], {
                hour: "numeric",
                minute: "2-digit",
              })}
            </span>
            <span className="vc-badge" style={{ borderColor: activityColor(call.activity) }}>
              {ACTIVITIES.find((a) => a.key === call.activity)?.name ?? call.activity}
            </span>
          </div>
          <div className="vc-hero-title">{callTitle(call)}</div>
          {where !== "" && <div className="vc-where">{where}</div>}
          {call.purpose !== "" && <div className="vc-why">{call.purpose}</div>}
          {call.error !== "" && <div className="vc-error">{call.error}</div>}
        </section>

        <div className="vitals-sec-head">Where the time went</div>
        <section className="card vc-time">
          <div className="vc-phases" aria-hidden="true">
            <i className="prefill" style={{ flex: Math.max(prefillMs, 1) }} />
            {writeMs > 0 && <i className="write" style={{ flex: writeMs }} />}
          </div>
          <div className="vc-phase-labels">
            <span>
              {first === null && running ? "reading the prompt… " : "prefill "}
              {formatDuration(prefillMs)}
            </span>
            {writeMs > 0 && (
              <span>
                {running ? "writing " : "decode "}
                {formatDuration(writeMs)}
                {running ? "…" : ""}
              </span>
            )}
          </div>
          <div className="vc-metrics">
            <Metric
              k="Prompt in"
              v={call.input_tokens === null ? "—" : formatCount(call.input_tokens)}
            />
            <Metric
              k="From cache"
              v={
                call.input_tokens && call.cached_tokens !== null
                  ? `${Math.round((call.cached_tokens / call.input_tokens) * 100)}%`
                  : "—"
              }
            />
            <Metric k="Prefill speed" v={formatRate(call.prefill_tps)} />
            <Metric
              k={running ? "Written so far" : "Written"}
              v={formatCount(call.output_tokens ?? call.live_tokens ?? 0)}
            />
            <Metric k="Decode speed" v={formatRate(call.decode_tps)} />
            <Metric
              k="First word"
              v={first === null ? "—" : formatDuration(first - call.started_ms)}
            />
          </div>
          <p className="vitals-note">
            {call.timed_by_engine
              ? `Timed by the engine. Prefill read ${fresh === null ? "the" : formatCount(fresh)} fresh prompt tokens.`
              : "Split at the first word, so a cold model load counts as prefill."}
          </p>
        </section>

        <div className="vitals-sec-head">Ran on</div>
        <section className="card vitals-kv">
          <Field k="model" v={`${call.model}${call.local ? " · on the GPU" : " · cloud"}`} />
          {call.task !== "" && <Field k="task" v={call.task} mono />}
          <Field k="caller" v={call.caller} />
          <Field k="process" v={call.source} />
          {call.ref !== "" && <Field k="belongs to" v={call.ref} mono />}
        </section>
        {turnAction}
      </main>
    </div>
  );
}

function Field({ k, v, mono = false }: { k: string; v: string; mono?: boolean }) {
  return (
    <div className="vitals-field">
      <span className="k">{k}</span>
      <span className={`v${mono ? " mono" : ""}`}>{v}</span>
    </div>
  );
}

// ---- the Speed tab ----------------------------------------------------------

/** A small line chart of one speed across the window, its own scale (never two measures
 *  on one axis): the median as a line, and a band where the 10th–90th range is known. */
function SpeedChart({
  mid,
  lo,
  hi,
  color,
  label,
}: {
  mid: (number | null)[];
  lo?: (number | null)[];
  hi?: (number | null)[];
  color: string;
  label: string;
}) {
  const n = Math.max(mid.length, 2);
  const values = [...mid, ...(hi ?? [])].filter((v): v is number => v !== null);
  const top = Math.max(...values, 1) * 1.1;
  const y = (v: number) => 40 - (v / top) * 40;
  const x = (i: number) => (i / (n - 1)) * 100;
  let line = "";
  mid.forEach((v, i) => {
    if (v === null) return;
    const prev = i > 0 ? mid[i - 1] : null;
    line += `${prev === null || prev === undefined ? "M" : "L"}${x(i)},${y(v)}`;
  });
  let band = "";
  if (lo !== undefined && hi !== undefined) {
    const pts = hi.map((h, i) => ({ i, h, l: lo[i] })).filter((p) => p.h !== null && p.l !== null);
    if (pts.length > 1) {
      band = `M${pts.map((p) => `${x(p.i)},${y(p.h as number)}`).join("L")}`;
      band += `L${[...pts]
        .reverse()
        .map((p) => `${x(p.i)},${y(p.l as number)}`)
        .join("L")}Z`;
    }
  }
  return (
    <div className="vc-speed-chart">
      <span className="lbl">{label}</span>
      {values.length > 0 && <span className="top">top {formatRate(Math.round(top / 1.1))}</span>}
      <svg viewBox="0 0 100 40" preserveAspectRatio="none" role="img" aria-label={label}>
        {band !== "" && <path d={band} style={{ fill: color, opacity: 0.18 }} />}
        <path d={line} style={{ stroke: color }} className="ln" />
        <line x1={0} x2={100} y1={40} y2={40} className="base" />
      </svg>
    </div>
  );
}

function ModelSpeedCard({ model }: { model: ModelSpeed }) {
  return (
    <section className="card vc-speed">
      <div className="vc-speed-head">
        <b>{model.model}</b>
        <span>
          {model.local ? "on the GPU" : "cloud"} · {formatCount(model.calls)} calls
        </span>
      </div>
      <div className="vc-metrics">
        <Metric k="Decode, median" v={formatRate(model.decode_tps)} />
        <Metric k="Prefill, median" v={formatRate(model.prefill_tps)} />
        <Metric
          k="From cache"
          v={model.cache_reuse === null ? "—" : `${Math.round(model.cache_reuse * 100)}%`}
        />
        <Metric k="First word" v={model.ttft_ms === null ? "—" : formatDuration(model.ttft_ms)} />
        <Metric k="Read" v={formatCount(model.input_tokens)} />
        <Metric k="Written" v={formatCount(model.output_tokens)} />
      </div>
      {model.series !== null && (
        <>
          <SpeedChart
            label="Decode (band: slowest to fastest tenth)"
            mid={model.series.decode}
            lo={model.series.decode_lo}
            hi={model.series.decode_hi}
            color="var(--amber)"
          />
          <SpeedChart label="Prefill" mid={model.series.prefill} color="var(--steel)" />
        </>
      )}
    </section>
  );
}

export function SpeedSection({
  speed,
  rangeLabel,
  now,
  onOpen,
}: {
  speed: CallSpeed | null;
  rangeLabel: string;
  now: number;
  onOpen: (call: ModelCall) => void;
}) {
  if (speed === null) return <p className="vitals-quiet">reading the speeds…</p>;
  if (speed.models.length === 0) {
    return <p className="vitals-quiet">No finished model calls in the last {rangeLabel}.</p>;
  }
  return (
    <>
      {speed.models.map((m) => (
        <ModelSpeedCard key={m.model} model={m} />
      ))}
      {speed.slowest.length > 0 && (
        <>
          <div className="vitals-sec-head">Slowest calls, last {rangeLabel}</div>
          <section className="vc-list">
            {speed.slowest.map((c) => (
              <CallRow key={c.id} call={c} now={now} onOpen={onOpen} />
            ))}
          </section>
        </>
      )}
      <p className="vitals-note">
        Medians over finished calls big enough to time. Prefill counts only the prompt read fresh; a
        prompt served from cache costs almost nothing.
      </p>
    </>
  );
}
