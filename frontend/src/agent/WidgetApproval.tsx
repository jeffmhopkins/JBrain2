// The widget approval card (docs/plans/WIDGETS_PLAN.md §4.3; mock
// docs/mocks/widgets/approve-sources.png): jerv saved a widget from a turn that may not save its
// sources outright, so the card lists every address it would fetch and waits for the owner's
// Allow or Don't. The answer is bound to the list shown (`digest`); the server holds every rule.
// A tap on the chat's last turn also sends the owner's reply, so Dave carries on (runs what was
// just allowed) without the owner typing "I allowed it" (owner, 2026-12-28).

import { type ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { ApiError, type WidgetControl, type WidgetState, api } from "../api/client";
import { CoderAskContext } from "./CoderAskCard";
import type { ViewProps } from "./views/registry";
import { watchTitle } from "./watchWords";

interface Slot {
  name: string;
  kind: "number" | "choice";
  min?: number;
  max?: number;
  step?: number;
  unit?: string;
  options?: string[];
}

/** What an address answered on the save's try: the box's own facts, never page text. */
interface Tried {
  status: number | null;
  contentType: string;
  bytes: number | null;
}

interface Source {
  name: string;
  url: string;
  added: boolean;
  slots: Slot[];
  tried: Tried | null;
}

function triedOf(raw: unknown): Tried | null {
  if (!raw || typeof raw !== "object") return null;
  const t = raw as Record<string, unknown>;
  return {
    status: typeof t.status === "number" ? t.status : null,
    contentType: typeof t.content_type === "string" ? t.content_type : "",
    bytes: typeof t.bytes === "number" ? t.bytes : null,
  };
}

function triedLine(t: Tried): string {
  const size =
    t.bytes === null
      ? ""
      : t.bytes < 1000
        ? `, ${t.bytes} B`
        : `, ${Math.round(t.bytes / 1000)} kB`;
  // The box sends one word (JSON, CSV, XML, HTML, text, other), never the server's header.
  const kind = t.contentType ? `, ${t.contentType}` : "";
  return `Tried: answered ${t.status ?? "?"}${kind}${size}`;
}

/** One of the chat's files each run would read, by the name its code opens it under. */
interface ChatFile {
  name: string;
  filename: string;
  /** The attachment's id, shown short so two files named alike can be told apart. */
  id: string;
  size: number;
}

function fileSize(bytes: number): string {
  if (bytes >= 1_000_000) return `${(bytes / 1_000_000).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1000))} KB`;
}

/** What the widget's research helper looks for and hands its code, word for word, with the
 * limits every run keeps: the block the Allow binds. */
interface Research {
  name: string;
  brief: string;
  queries: string[];
  fields: { key: string; type: string; max: number; values: string[] }[];
  rows: number;
  maxAgeH: number;
  steps: number;
  minutes: number;
  /** `fixed`: the box searches only `queries`, word for word, and no model picks a search. */
  fixed: boolean;
}

function researchOf(raw: unknown): Research | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const word = (v: unknown): string => (typeof v === "string" ? v : "");
  const num = (v: unknown, d: number) => (typeof v === "number" ? v : d);
  const fields = (Array.isArray(r.fields) ? r.fields : []).flatMap((f) => {
    if (!f || typeof f !== "object") return [];
    const row = f as Record<string, unknown>;
    if (typeof row.key !== "string") return [];
    return [
      {
        key: row.key,
        type: word(row.type),
        max: num(row.max, 0),
        values: Array.isArray(row.values) ? row.values.filter((v) => typeof v === "string") : [],
      },
    ];
  });
  if (!word(r.brief)) return null;
  return {
    name: word(r.name),
    brief: word(r.brief),
    queries: Array.isArray(r.queries) ? r.queries.filter((q) => typeof q === "string") : [],
    fields,
    rows: num(r.rows, 0),
    maxAgeH: num(r.max_age_h, 24),
    steps: num(r.steps, 10),
    minutes: num(r.minutes, 6),
    fixed: r.mode === "fixed",
  };
}

function fieldLine(f: Research["fields"][number]): string {
  if (f.type === "enum") return `${f.key}: one of ${f.values.join(", ")}`;
  if (f.type === "string") return `${f.key}: text${f.max ? `, ${f.max} characters at most` : ""}`;
  if (f.type === "text")
    return `${f.key}: a write-up${f.max ? `, ${f.max.toLocaleString("en-US")} characters at most` : ""}`;
  if (f.type === "boolean") return `${f.key}: yes or no`;
  return `${f.key}: ${f.type === "integer" ? "a whole number" : "a number"}`;
}

interface CardData {
  sessionId: string;
  widgetId: string;
  name: string;
  /** The name the owner reads (its title, else its slug prettified). */
  title: string;
  change: "new" | "sources" | "controls" | "files" | "pad" | "alert" | "code" | "hold" | "research";
  files: ChatFile[];
  /** The helper the Allow sets, or null for none (on a `research` change: removing it). */
  research: Research | null;
  /** Whether the Allow also sets or removes the helper, whatever the headline change is. */
  researchChange: "set" | "removed" | null;
  pad: boolean;
  /** How many runs in a row an alert must last before a watch pushes, 1 to 3. */
  alertHold: number;
  /** The one line a watch would push to the owner's phone, `{field}` slots and all. */
  alertTemplate: string;
  sources: Source[];
  controls: WidgetControl[];
  digest: string;
  reason: string;
}

function slotsOf(raw: unknown): Slot[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((s): Slot[] => {
    if (!s || typeof s !== "object") return [];
    const row = s as Record<string, unknown>;
    if (typeof row.name !== "string") return [];
    if (row.kind === "choice")
      return [{ name: row.name, kind: "choice", options: (row.options as string[]) ?? [] }];
    return [
      {
        name: row.name,
        kind: "number",
        min: Number(row.min),
        max: Number(row.max),
        step: Number(row.step),
        unit: typeof row.unit === "string" ? row.unit : "",
      },
    ];
  });
}

/** What may fill a slot, in words: "10 to 60 nm, steps of 5" or "all, low". */
function slotRange(s: Slot): string {
  if (s.kind === "choice") return (s.options ?? []).join(", ");
  const unit = s.unit ? ` ${s.unit}` : "";
  return `${s.min} to ${s.max}${unit}, steps of ${s.step}`;
}

/** One control as the card lists it: what it is and where it starts. */
function controlLine(c: WidgetControl): ReactNode {
  switch (c.type) {
    case "number":
      return (
        <>
          <b>{c.label}</b> · a number {c.min} to {c.max}
          {c.unit ? ` ${c.unit}` : ""}, starts at {c.default}
        </>
      );
    case "choice":
      return (
        <>
          <b>{c.label}</b> · one of {c.options.join(", ")}, starts at {c.default}
        </>
      );
    case "toggle":
      return (
        <>
          <b>{c.label}</b> · on or off, starts {c.default ? "on" : "off"}
        </>
      );
    case "text":
      // The default is shown word for word: it reaches the code and can fill the Ask Dave
      // message, which posts as your own words.
      return (
        <>
          <b>{c.label}</b> · short text for the code and the Ask Dave message, starts as{" "}
          {c.default ? <q className="wg-askq">{c.default}</q> : "empty"}
        </>
      );
    case "button":
      return (
        <>
          <b>{c.label}</b> · a button that reruns it
        </>
      );
    default:
      return (
        <>
          <b>{c.label}</b> · posts as your message, after you confirm it:{" "}
          <q className="wg-askq">{c.message}</q>
        </>
      );
  }
}

function parse(data: Record<string, unknown>): CardData | null {
  const str = (v: unknown): string => (typeof v === "string" ? v : "");
  if (!str(data.session_id) || !str(data.widget_id) || !str(data.digest)) return null;
  const raw = Array.isArray(data.sources) ? data.sources : [];
  const sources = raw.flatMap((s): Source[] => {
    if (!s || typeof s !== "object") return [];
    const row = s as Record<string, unknown>;
    return str(row.url)
      ? [
          {
            name: str(row.name),
            url: str(row.url),
            added: row.added === true,
            slots: slotsOf(row.slots),
            tried: triedOf(row.tried),
          },
        ]
      : [];
  });
  const controls = Array.isArray(data.controls)
    ? (data.controls.filter((c) => c && typeof c === "object") as WidgetControl[])
    : [];
  const files = (Array.isArray(data.files) ? data.files : []).flatMap((f): ChatFile[] => {
    if (!f || typeof f !== "object") return [];
    const row = f as Record<string, unknown>;
    return str(row.name)
      ? [
          {
            name: str(row.name),
            filename: str(row.filename),
            id: str(row.attachment_id),
            size: typeof row.size === "number" ? row.size : 0,
          },
        ]
      : [];
  });
  return {
    sessionId: str(data.session_id),
    widgetId: str(data.widget_id),
    name: str(data.name),
    title: watchTitle({ name: str(data.name), title: str(data.title) }),
    change:
      data.change === "sources" ||
      data.change === "controls" ||
      data.change === "files" ||
      data.change === "pad" ||
      data.change === "alert" ||
      data.change === "code" ||
      data.change === "hold" ||
      data.change === "research"
        ? data.change
        : "new",
    files,
    research: researchOf(data.research),
    researchChange:
      data.research_change === "set" || data.research_change === "removed"
        ? data.research_change
        : null,
    pad: data.pad === true,
    alertHold: typeof data.alert_hold === "number" ? data.alert_hold : 1,
    alertTemplate: str(data.alert_template),
    sources,
    controls,
    digest: str(data.digest),
    reason: str(data.reason),
  };
}

/** Where the ask stands now: still open as shown, answered, or replaced by a newer save. */
type Standing = "asking" | "allowed" | "declined" | "kept" | "replaced";

function standing(card: CardData, now: WidgetState | null): Standing {
  if (!now) return "asking";
  if (now.waiting) return now.digest === card.digest ? "asking" : "replaced";
  if (!now.approved) return "declined";
  return now.digest === card.digest ? "allowed" : "kept";
}

function shown(url: string): string {
  return url.replace(/^https:\/\//, "");
}

function why(reason: string): string {
  const tail = "Nothing it computes can change these.";
  if (reason === "firewalled")
    return `Its searches leave the box from a health, finance or location chat, so they always wait for you. ${tail}`;
  if (reason === "outside")
    return `Asked after Dave read outside text (a page, mail or file), so it waits for you. ${tail}`;
  return `Asked from a run you didn’t start, so it waits for you. ${tail}`;
}

function Fold({ text }: { text: ReactNode }): ReactNode {
  return (
    <div className="pc-receipt ft-receipt">
      <span className="pc-receipt-txt">{text}</span>
    </div>
  );
}

/** What the reply a tap starts says, in the owner's voice: the tap is his. It names the widget
 * by its slug (never its title, which a turn after outside text may have written), so the turn
 * it starts takes it as consent to that widget and nothing else Dave proposed. */
export const widgetReply = (answer: "allow" | "kept" | "declined", name: string): string =>
  answer === "allow"
    ? `I allowed the widget ${name}. Run it.`
    : answer === "kept"
      ? `Don’t change the widget ${name}. Keep what it fetched before.`
      : `Don’t add the widget ${name}.`;

/** jerv's `widget_approval` card: the ask, or one line once it is answered. */
export function WidgetApprovalCard({ data }: ViewProps): ReactNode {
  const card = parse(data);
  const ask = useContext(CoderAskContext);
  // Read after the answer comes back: the owner may have written, or another card sent, since.
  const askRef = useRef(ask);
  askRef.current = ask;
  const [now, setNow] = useState<WidgetState | null>(null);
  const [gone, setGone] = useState(false);
  const [kept, setKept] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sid = card?.sessionId;
  const wid = card?.widgetId;

  useEffect(() => {
    if (!sid || !wid) return;
    let live = true;
    api.widget(sid, wid).then(
      (w) => {
        if (live) setNow(w);
      },
      (err) => {
        // A new widget the owner declined is gone; anything else, the card shows what it said.
        if (live && err instanceof ApiError && err.status === 404) setGone(true);
      },
    );
    return () => {
      live = false;
    };
  }, [sid, wid]);

  const answer = useCallback(
    async (allow: boolean) => {
      if (!card || busy) return;
      setBusy(true);
      setError("");
      try {
        let kind: "widget_allow" | "widget_kept" | "widget_declined";
        if (allow) {
          setNow(await api.approveWidget(card.sessionId, card.widgetId, card.digest));
          kind = "widget_allow";
        } else {
          const { state } = await api.declineWidget(card.sessionId, card.widgetId, card.digest);
          if (state === "declined") setGone(true);
          else setKept(true);
          kind = state === "declined" ? "widget_declined" : "widget_kept";
        }
        // Only on the chat's last turn with nothing running: an old card answered later, or
        // one the owner already wrote past, stays a tap (his next turn reads the answer). The
        // tap is the answer: the box writes the turn's words and the chat draws no bubble.
        const live = askRef.current;
        if (live?.live) {
          const reply = widgetReply(
            kind === "widget_allow" ? "allow" : kind === "widget_kept" ? "kept" : "declined",
            card.name,
          );
          if (live.sendCard) live.sendCard(reply, { kind, name: card.name });
          else live.send(reply);
        }
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.");
        const fresh = await api.widget(card.sessionId, card.widgetId).catch(() => null);
        if (fresh) setNow(fresh);
      } finally {
        setBusy(false);
      }
    },
    [busy, card],
  );

  if (!card) return null;
  const state: Standing = gone ? "declined" : kept ? "kept" : standing(card, now);
  if (state === "allowed")
    return (
      <Fold
        text={
          <>
            <b>Allowed</b> · {card.title} fetches{" "}
            {card.sources.length === 1 ? "this address" : "these addresses"}
          </>
        }
      />
    );
  if (state === "declined")
    return (
      <Fold
        text={
          <>
            <b>Not allowed</b> · you said Don’t · {card.title}
          </>
        }
      />
    );
  if (state === "kept")
    return (
      <Fold
        text={
          <>
            <b>Kept as it was</b> · {card.title} fetches only what you allowed before
          </>
        }
      />
    );
  if (state === "replaced")
    return (
      <Fold
        text={
          <>
            <b>Replaced</b> · a newer card asks about {card.title}
          </>
        }
      />
    );

  const added = card.sources.some((s) => s.added);
  return (
    <div className="plan-card ft-card ft-ask wg-ask">
      <div className="plan-head">
        <span className="plan-title ft-title">Let this widget fetch?</span>
        <output className="ft-chip amb">Needs you</output>
      </div>
      <p className="ft-words wg-words">
        {card.change === "research" ? (
          card.research ? (
            <>Dave wants to change what the research helper looks for in </>
          ) : (
            <>Dave wants to remove the research helper from </>
          )
        ) : card.change === "code" ? (
          <>
            Dave wants to change the code of a watched widget, which decides when it pushes and
            wakes him,{" "}
          </>
        ) : card.change === "hold" ? (
          <>
            Dave wants a watch’s alert to last {card.alertHold} run{card.alertHold === 1 ? "" : "s"}{" "}
            in a row before it pushes, on{" "}
          </>
        ) : card.change === "alert" ? (
          <>Dave wants to change what a watch’s push says for </>
        ) : card.change === "pad" ? (
          <>Dave wants to let this chat’s pad files into </>
        ) : card.change === "files" ? (
          <>Dave wants to change which of this chat’s files go into </>
        ) : card.change === "controls" ? (
          <>Dave wants to change the controls of </>
        ) : card.change === "sources" ? (
          added ? (
            <>Dave wants to add a source to </>
          ) : (
            <>Dave wants to change what </>
          )
        ) : (
          <>Dave wants a widget named </>
        )}
        <span className="wg-name">{card.title}</span>
        {card.change === "sources" && !added ? " fetches." : "."}{" "}
        {card.sources.length
          ? "These exact addresses are all it will ever fetch:"
          : "It fetches nothing; it only computes."}
      </p>
      {card.sources.length > 0 && (
        <ul className="wg-urls" aria-label="Addresses it will fetch">
          {card.sources.map((s) => (
            <li key={`${s.name}:${s.url}`} className={s.added ? "added" : undefined}>
              {s.added && (
                <span className="wg-plus" aria-label="New">
                  +{" "}
                </span>
              )}
              {shown(s.url)}
              {s.slots.map((slot) => (
                <span key={slot.name} className="wg-slot">
                  {`{${slot.name}}`} is your pick: {slotRange(slot)}
                </span>
              ))}
              {s.url.includes("{now}") && (
                <span className="wg-slot">
                  {"{now}"} is the time of each run, so a cached picture is fetched fresh
                </span>
              )}
              {s.tried && <span className="wg-tried">{triedLine(s.tried)}</span>}
            </li>
          ))}
        </ul>
      )}
      {card.controls.length > 0 && (
        <ul className="wg-ctls" aria-label="Controls on its card">
          {card.controls.map((c) => (
            <li key={"name" in c ? c.name : `${c.type}:${c.label}`}>{controlLine(c)}</li>
          ))}
        </ul>
      )}
      {card.alertTemplate && (
        <p className="ft-fine wg-alertline">
          A watch’s push says <q className="wg-askq">{card.alertTemplate}</q>, each {"{slot}"}{" "}
          filled from the feed as letters and numbers only.
        </p>
      )}
      {card.files.length > 0 && (
        <>
          <p className="ft-fine">Each run also reads these files from this chat:</p>
          <ul className="wg-urls" aria-label="Files it will read">
            {card.files.map((f) => (
              <li key={f.name}>
                {f.filename || f.name}
                <span className="wg-slot">
                  {[
                    f.id ? `att:${f.id.slice(0, 8)}` : "",
                    f.size ? fileSize(f.size) : "",
                    f.filename && f.filename !== f.name ? `as ${f.name}` : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {card.pad && <p className="ft-fine">Each run also reads and saves this chat’s pad.</p>}
      {card.researchChange === "removed" && card.change !== "research" && (
        <p className="ft-fine">It also removes the widget’s research helper.</p>
      )}
      {card.research && (
        <section className="wg-research" aria-label="Its research helper">
          {card.research.fixed ? (
            <p className="ft-fine">
              A research helper also gathers for it on its schedule. No model picks a search: the
              box runs only the searches below, word for word, reads the top pages and pulls out:
            </p>
          ) : (
            <p className="ft-fine">
              A research helper also searches the web for it on its schedule (web search, news and
              pages only; no pad, files or memory; {card.research.steps} steps and{" "}
              {card.research.minutes} minutes at most). It looks for:
            </p>
          )}
          <p className="ft-fine">
            <q className="wg-askq">{card.research.brief}</q>
          </p>
          {card.research.queries.length > 0 && (
            <p className="ft-fine">
              {card.research.fixed
                ? "These searches leave the box, word for word: "
                : "Starting with "}
              {card.research.queries.map((q, i) => (
                <span key={`${i}:${q}`}>
                  {i > 0 && ", "}
                  <q className="wg-askq">{q}</q>
                </span>
              ))}
              .
            </p>
          )}
          <p className="ft-fine">
            It hands the code up to {card.research.rows} row{card.research.rows === 1 ? "" : "s"} in{" "}
            {card.research.name}, each citing a page it read, stale after {card.research.maxAgeH} h:
          </p>
          <ul className="wg-ctls" aria-label="What each row holds">
            {card.research.fields.map((f) => (
              <li key={f.key}>{fieldLine(f)}</li>
            ))}
          </ul>
        </section>
      )}
      <p className="ft-fine">{why(card.reason)}</p>
      <div className="ft-ask-acts">
        <button
          type="button"
          className="ft-act ft-yes"
          disabled={busy}
          onClick={() => void answer(true)}
        >
          Allow
          {added && <small>adds the new address</small>}
        </button>
        <button
          type="button"
          className="ft-act ft-no"
          disabled={busy}
          onClick={() => void answer(false)}
        >
          Don’t
        </button>
      </div>
      {error && (
        <p className="pc-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
