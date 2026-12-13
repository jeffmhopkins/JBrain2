// The Traveller character sheet (docs/mocks/traveller/b-coach.html): four tabs, Stats, Skills,
// Career and Gear, with an ⓘ on the terms. While the Traveller is still being made, the
// lifepath shows the same sheet under its steps (`TravellerSummary`); once made, the roster
// opens it here, with a way back into the lifepath for the group steps.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  type TravellerLifepath,
  type TravellerTerm,
  type TravellerView,
  api,
} from "../../api/client";
import { useBackLayer } from "../../backLayers";
import { CharacterExport } from "../CharacterExport";
import { Portrait } from "../CharacterView";
import { SavePoints } from "../SavePoints";
import { errorText } from "../bits";
import { GearEditor } from "./Gear";
import { DraftButton, TermInfo, characteristicDm, skillTerm, storyLine } from "./bits";

const CHARS = ["STR", "DEX", "END", "INT", "EDU", "SOC"] as const;
type Tab = "stats" | "skills" | "career" | "gear";

function credits(n: number): string {
  return `Cr${n.toLocaleString("en-GB")}`;
}

function title(id: string): string {
  return id.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/** Skills as rows, specialties spelled out: "Pilot (small craft)". */
function skillRows(path: TravellerLifepath): { name: string; level: number }[] {
  const rows: { name: string; level: number }[] = [];
  for (const [skill, level] of Object.entries(path.skills.base)) {
    const specs = path.skills.specialities[skill];
    if (specs && Object.keys(specs).length > 0) {
      for (const [spec, l] of Object.entries(specs))
        rows.push({ name: `${skill} (${spec})`, level: l });
      if (level > 0) rows.push({ name: skill, level });
    } else rows.push({ name: skill, level });
  }
  return rows.sort((a, b) => b.level - a.level || a.name.localeCompare(b.name));
}

export function TravellerSummary({
  path,
  terms,
  chars,
  skills,
  items,
}: {
  path: TravellerLifepath;
  terms: Record<string, TravellerTerm>;
  chars?: Record<string, TravellerTerm> | undefined;
  skills?: Record<string, TravellerTerm> | undefined;
  /** What each item on the sheet is, keyed by the name it shows. */
  items?: Record<string, TravellerTerm> | undefined;
}) {
  const [tab, setTab] = useState<Tab>("stats");
  if (!path.chars) return null;
  return (
    <>
      <div className="tv-tabs" role="tablist">
        {(["stats", "skills", "career", "gear"] as const).map((t) => (
          <button
            key={t}
            type="button"
            role="tab"
            aria-selected={tab === t}
            className={tab === t ? "on" : ""}
            onClick={() => setTab(t)}
          >
            {t[0]?.toUpperCase()}
            {t.slice(1)}
          </button>
        ))}
      </div>
      <section className="rpg-card rpg-pad tv-col" role="tabpanel">
        {tab === "stats" && <Stats path={path} terms={terms} chars={chars} />}
        {tab === "skills" && <Skills path={path} terms={terms} skills={skills} />}
        {tab === "career" && <Career path={path} />}
        {tab === "gear" && <Gear path={path} terms={terms} items={items ?? {}} />}
      </section>
    </>
  );
}

function Stats({
  path,
  terms,
  chars,
}: {
  path: TravellerLifepath;
  terms: Record<string, TravellerTerm>;
  chars?: Record<string, TravellerTerm> | undefined;
}) {
  const full = path.chars?.full ?? {};
  const lost = path.chars?.lost ?? {};
  return (
    <>
      <span className="rpg-f">
        Age {path.age} · {path.terms} {path.terms === 1 ? "term" : "terms"}
      </span>
      {path.upp && (
        <span className="tv-upp tv-with-info">
          {path.upp}
          <TermInfo
            term={terms.upp}
            lead={`Yours: ${CHARS.map((c) => `${c} ${full[c]}`).join(", ")}.`}
          />
        </span>
      )}
      <div className="tv-chars">
        {CHARS.map((c) => {
          const v = full[c] ?? 0;
          // Damage lowers the DM until healed (p74): the DM reads the value as it stands now.
          const now = v - (lost[c] ?? 0);
          const dm = characteristicDm(now);
          return (
            <div key={c} className="tv-ch">
              <b>{now === v ? v : `${now}/${v}`}</b>
              <span className="tv-with-info">
                {c}
                <TermInfo term={chars?.[c]} />
              </span>
              <em>{dm >= 0 ? `+${dm}` : dm}</em>
            </div>
          );
        })}
      </div>
    </>
  );
}

function Skills({
  path,
  terms,
  skills,
}: {
  path: TravellerLifepath;
  terms: Record<string, TravellerTerm>;
  skills?: Record<string, TravellerTerm> | undefined;
}) {
  const rows = skillRows(path);
  if (rows.length === 0) return <p className="rpg-empty">No skills yet.</p>;
  return (
    <>
      {rows.map((r) => (
        <div key={r.name} className="tv-row">
          <span className="tv-grow">
            <span className="tv-cap tv-with-info">
              {r.name}
              <TermInfo term={skillTerm(skills, r.name)} />
            </span>
          </span>
          <span className={`tv-skill-lvl${r.level === 0 ? " z" : ""}`}>{r.level}</span>
        </div>
      ))}
      <span className="rpg-f tv-with-info">
        Anything else: unskilled, DM −3 <TermInfo term={terms.unskilled} />
      </span>
    </>
  );
}

function Career({ path }: { path: TravellerLifepath }) {
  const careers = path.careers;
  return (
    <>
      {careers.length === 0 && <p className="rpg-empty">No career yet.</p>}
      {careers.map((c, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: careers in the order served
        <div key={i} className="tv-row">
          <span className="tv-grow">
            {title(c.career)} · {title(c.assignment)}
            <small>
              {c.terms} {c.terms === 1 ? "term" : "terms"} · rank {c.officer_rank ?? c.rank}
              {c.officer_rank !== null ? " (officer)" : ""}
              {c.mustered ? " · mustered out" : ""}
            </small>
          </span>
        </div>
      ))}
      {path.associates.length > 0 && (
        <>
          <span className="rpg-label">People</span>
          {path.associates.map((a, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: associates in the order met
            <div key={i} className="tv-row">
              <span className="tv-grow tv-cap">
                {a.kind}
                {a.about && <span className="tv-about">{a.about}</span>}
                <small>{a.note}</small>
              </span>
            </div>
          ))}
        </>
      )}
    </>
  );
}

function Gear({
  path,
  terms,
  items,
}: {
  path: TravellerLifepath;
  terms: Record<string, TravellerTerm>;
  items: Record<string, TravellerTerm>;
}) {
  const money: [string, string, TravellerTerm | undefined][] = [
    ["Credits", credits(path.credits), undefined],
    ["Pension", path.pension ? `${credits(path.pension)} a year` : "None", terms.pensions],
    ["Debt", credits(path.debt), terms.medical_debt],
    ["Ship shares", String(path.ship_shares), terms.ship_shares],
  ];
  return (
    <>
      {money.map(([k, v, t]) => (
        <div key={k} className="tv-row">
          <span className="tv-grow">
            <span className="tv-with-info">
              {k} <TermInfo term={t} />
            </span>
          </span>
          <span className="tv-val">{v}</span>
        </div>
      ))}
      <span className="rpg-label">Items</span>
      {path.items.length === 0 && <p className="rpg-empty">Nothing yet.</p>}
      {path.items.map((it, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: items may repeat
        <div key={i} className="tv-row">
          <span className="tv-grow">
            <span className="tv-with-info">
              {it} <TermInfo term={Object.hasOwn(items, it) ? items[it] : undefined} />
            </span>
          </span>
        </div>
      ))}
    </>
  );
}

const HISTORY_GUIDE: TravellerTerm = {
  id: "written_history",
  term: "Your character's history",
  kind: "rule",
  summary: [
    "A few paragraphs on who your Traveller is and how they got here, for you and the",
    "referee, who reads it at the table. Tap Write it for me and the AI drafts one from",
    "everything this life recorded (careers, ranks, events, allies and enemies, benefits)",
    "and your notes on each term, which it treats as true. Edit it as you like, ask for",
    "another, or keep it as is, then save. Nothing is saved until you tap Save.",
  ].join(" "),
  pages: "",
};

const PERSONALITY_GUIDE: TravellerTerm = {
  id: "personality",
  term: "Personality",
  kind: "rule",
  summary: [
    "How your Traveller acts: temperament, what drives them, how they talk, how they treat",
    "people, a habit and a flaw. When an AI crew member plays this character, it plays them",
    "from this. Write it for me drafts one from this life, your notes, the history and how",
    "they look; Expand my idea rewrites your own words in full. Like the history, it can't",
    "change while the Traveller is in a game that is still going.",
  ].join(" "),
  pages: "",
};

interface StoryField {
  title: string;
  /** The textbox's name, for a screen reader. */
  label: string;
  guide: TravellerTerm;
  cap: number;
  rows: number;
  empty: string;
  /** DraftButton's name for the thing drafted ("character history"). */
  what: string;
  saveLabel: string;
  value: (v: TravellerView) => string | null | undefined;
  draft: (id: number, idea: string) => Promise<string>;
  save: (id: number, text: string) => Promise<TravellerView>;
}

const HISTORY: StoryField = {
  title: "Who they are",
  label: "Character history",
  guide: HISTORY_GUIDE,
  cap: 1500,
  rows: 8,
  empty: "Let the AI write it from this life and your notes, then edit it or keep it.",
  what: "character history",
  saveLabel: "Save this history",
  value: (v) => v.history,
  draft: (id, idea) => api.travellerHistoryDraft(id, idea),
  save: (id, text) => api.travellerSaveHistory(id, text),
};

const PERSONALITY: StoryField = {
  title: "Personality",
  label: "Personality",
  guide: PERSONALITY_GUIDE,
  cap: 600,
  rows: 5,
  empty: "How they act and talk. An AI crew member playing them plays them from this.",
  what: "personality",
  saveLabel: "Save personality",
  value: (v) => v.personality,
  draft: (id, idea) => api.travellerPersonalityDraft(id, idea),
  save: (id, text) => api.travellerSavePersonality(id, text),
};

interface StoryCardProps {
  view: TravellerView;
  onSaved: (v: TravellerView) => void;
  busy?: boolean;
}

/** The finished Traveller's written history: drafted by the model on request, then the
 *  owner's to edit or keep. */
export function HistoryCard(props: StoryCardProps) {
  return <StoryCard field={HISTORY} {...props} />;
}

export function PersonalityCard(props: StoryCardProps) {
  return <StoryCard field={PERSONALITY} {...props} />;
}

/** A story field the owner writes or has drafted, then saves; nothing is kept until Save. */
function StoryCard({ field, view, onSaved, busy = false }: StoryCardProps & { field: StoryField }) {
  const saved = field.value(view) ?? "";
  const [text, setText] = useState(saved);
  const [working, setWorking] = useState<"" | "draft" | "save">("");
  const [error, setError] = useState("");
  const save = async () => {
    setWorking("save");
    setError("");
    try {
      const next = await field.save(view.id, text);
      setText(field.value(next) ?? "");
      onSaved(next);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setWorking("");
    }
  };
  const off = busy || working !== "";
  return (
    <section className="rpg-card rpg-pad tv-col" aria-label={field.title}>
      <span className="rpg-t tv-with-info">
        {field.title}
        {text.trim() === saved && saved ? " (saved)" : ""} <TermInfo term={field.guide} />
      </span>
      {!text && <span className="rpg-f">{field.empty}</span>}
      {(text || saved) && (
        <label className="tv-field">
          <textarea
            aria-label={field.label}
            rows={field.rows}
            maxLength={field.cap}
            value={text}
            disabled={busy || working !== ""}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
      )}
      {error && <p className="rpg-msg bad">{error}</p>}
      <DraftButton
        draft={(idea) => field.draft(view.id, idea)}
        text={text}
        onDraft={setText}
        what={field.what}
        onBusy={(on) => {
          setWorking(on ? "draft" : "");
          if (on) setError("");
        }}
        disabled={busy || working === "save"}
      />
      {text.trim() !== saved && (
        <button type="button" className="rpg-btn pri" disabled={off} onClick={() => void save()}>
          {working === "save" ? "Saving…" : field.saveLabel}
        </button>
      )}
    </section>
  );
}

/** A Traveller opened from the roster: the sheet, the history, and the lifepath again. */
/** The log, a term at a time, in the order it happened. */
function byTerm<T extends { term?: unknown }>(log: readonly T[]): [number, T[]][] {
  const out: [number, T[]][] = [];
  for (const e of log) {
    const t = Number(e.term ?? 0);
    const last = out.at(-1);
    if (last && last[0] === t) last[1].push(e);
    else out.push([t, [e]]);
  }
  return out;
}

/** How the Traveller looks now, in the owner's words. The referee and the Traveller's own AI
 *  seat read it, so it can change in play: a wound, a disguise, a new coat. */
export function AppearanceCard({
  view,
  onSaved,
  busy = false,
}: {
  view: TravellerView;
  onSaved: (v: TravellerView) => void;
  /** A creation step under way: its save would race this one (each checks the sheet is
   *  unchanged since read), so the card waits. */
  busy?: boolean;
}) {
  const saved = view.appearance ?? "";
  const [text, setText] = useState(saved);
  const [saving, setSaving] = useState(false);
  const [drafting, setDrafting] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const next = await api.travellerSaveAppearance(view.id, text);
      setText(next.appearance ?? "");
      onSaved(next);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setSaving(false);
    }
  };
  return (
    <section className="rpg-card rpg-pad tv-col" aria-label="Current appearance">
      <label className="tv-field">
        <span className="rpg-t">
          Current appearance{text.trim() === saved && saved ? " (saved)" : ""}
        </span>
        <textarea
          rows={3}
          maxLength={400}
          value={text}
          disabled={busy || saving || drafting}
          placeholder="What they look like right now: build, face, clothes, any fresh scars."
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      {view.marks && (
        <p className="tv-log-line tv-note">
          <em>Marked in play by the referee:</em> {view.marks}
        </p>
      )}
      <span className="rpg-f">
        Vesper and the AI crew read this. In a game, it counts from your next move.
      </span>
      {error && <p className="rpg-msg bad">{error}</p>}
      <DraftButton
        draft={(idea) => api.travellerAppearanceDraft(view.id, idea)}
        text={text}
        onDraft={setText}
        onBusy={(on) => {
          setDrafting(on);
          if (on) setError("");
        }}
        disabled={busy || saving}
        what="current appearance"
      />
      {text.trim() !== saved && (
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy || saving || drafting}
          onClick={() => void save()}
        >
          {saving ? "Saving…" : "Save appearance"}
        </button>
      )}
    </section>
  );
}

/** The player's own note on a term, as at the end of the term in creation, kept editable on
 *  the finished sheet with the same draft from the life so far. */
function SheetTermNote({
  view,
  term,
  onSaved,
}: {
  view: TravellerView;
  term: number;
  onSaved: (v: TravellerView) => void;
}) {
  const saved = view.lifepath.notes?.[String(term)] ?? "";
  const [note, setNote] = useState(saved);
  const [saving, setSaving] = useState(false);
  const [drafting, setDrafting] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    setSaving(true);
    setError("");
    try {
      const next = await api.travellerStep(view.id, "term_note", { term, text: note });
      setNote(next.lifepath.notes?.[String(term)] ?? "");
      onSaved(next);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setSaving(false);
    }
  };
  return (
    <div className="tv-col">
      <label className="tv-field">
        <span>Your notes{note.trim() === saved && saved ? " (saved)" : ""}</span>
        <textarea
          aria-label={`Your notes on term ${term}`}
          rows={3}
          maxLength={1000}
          value={note}
          disabled={saving || drafting}
          placeholder="What happened this term, who they met, what it meant to them."
          onChange={(e) => setNote(e.target.value)}
        />
      </label>
      {error && <p className="rpg-msg bad">{error}</p>}
      <DraftButton
        draft={(idea) => api.travellerTermNoteDraft(view.id, term, idea)}
        text={note}
        onDraft={setNote}
        onBusy={(on) => {
          setDrafting(on);
          if (on) setError("");
        }}
        disabled={saving}
        what={`the note on term ${term}`}
      />
      {note.trim() !== saved && (
        <button
          type="button"
          className="rpg-btn pri"
          disabled={saving || drafting}
          onClick={() => void save()}
        >
          {saving ? "Saving…" : `Save the note on term ${term}`}
        </button>
      )}
    </div>
  );
}

/** The Traveller's face: blank (the initial) until the owner uploads one or has the box paint
 * one from the Traveller's appearance (a 512 px render beside the language model). */
function TravellerPortrait({
  view,
  onSaved,
}: {
  view: TravellerView;
  onSaved: (url: string) => void;
}) {
  const file = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<"" | "upload" | "paint">("");
  const [error, setError] = useState("");
  const run = async (kind: "upload" | "paint", work: () => Promise<string>) => {
    setBusy(kind);
    setError("");
    try {
      onSaved(await work());
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy("");
    }
  };
  const upload = (f: File) => run("upload", () => api.rpgUploadPortrait(view.id, f));
  // A painted face is a fresh random render and replacing one lets the old file go, so an
  // existing portrait takes a second tap (DESIGN.md: destructive actions confirm inline).
  const [armed, setArmed] = useState(false);
  const paint = () => {
    if (view.portrait_url && !armed) {
      setArmed(true);
      return;
    }
    setArmed(false);
    void run("paint", () => api.rpgPaintPortrait(view.id));
  };
  return (
    <section className="rpg-hero">
      <Portrait c={{ name: view.name, portrait_url: view.portrait_url ?? null }} size="lg" />
      <button
        type="button"
        className="rpg-btn sm"
        disabled={busy !== ""}
        onClick={() => file.current?.click()}
      >
        {busy === "upload"
          ? "Uploading…"
          : view.portrait_url
            ? "Change portrait"
            : "Upload a portrait"}
      </button>
      <button type="button" className="rpg-btn sm" disabled={busy !== ""} onClick={paint}>
        {busy === "paint" ? "Painting…" : armed ? "Tap again to replace" : "Paint a portrait"}
      </button>
      <input
        ref={file}
        type="file"
        accept="image/png,image/jpeg,image/gif,image/webp"
        hidden
        aria-label="Portrait file"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) void upload(f);
          e.target.value = "";
        }}
      />
      <span className="rpg-hero-name">{view.name}</span>
      {error && <p className="rpg-msg bad">{error}</p>}
    </section>
  );
}

export function TravellerSheet({
  id,
  onLifepath,
  onShop,
  onClose,
}: {
  id: number;
  onLifepath: () => void;
  /** The outfitting shop, for this Traveller. */
  onShop?: () => void;
  onClose: () => void;
}) {
  useBackLayer(onClose);
  const [view, setView] = useState<TravellerView | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(
    () =>
      api
        .traveller(id)
        .then(setView)
        .catch((e: unknown) => setError(errorText(e))),
    [id],
  );
  useEffect(() => {
    void load();
  }, [load]);
  if (!view) {
    return (
      <main className="screen-body rpg-screen">
        {error ? <p className="rpg-msg bad">{error}</p> : <p className="rpg-empty">Loading…</p>}
      </main>
    );
  }
  const terms = Object.fromEntries([...view.glossary, ...view.help].map((t) => [t.id, t]));
  const made = view.step === "done" || view.step === "dead";
  return (
    <main className="screen-body rpg-screen tv">
      <TravellerPortrait
        view={view}
        onSaved={(url) => setView((v) => (v ? { ...v, portrait_url: url } : v))}
      />
      <TravellerSummary
        path={view.lifepath}
        terms={terms}
        chars={view.characteristics}
        skills={view.skills}
        items={view.item_terms}
      />
      {view.training && (
        <p className="rpg-f" aria-label="Training">
          Studying {view.training.skill} toward level {view.training.level}: {view.training.weeks}{" "}
          of {view.training.period_weeks} weeks, {view.training.periods} of {view.training.needed}{" "}
          periods passed
          {view.training.due ? "; the study check is due." : "."}
        </p>
      )}
      <button type="button" className="rpg-btn pri" onClick={onLifepath}>
        {made && view.step === "done"
          ? "Training, group steps and history"
          : made
            ? "Group steps and history"
            : "Carry on making this Traveller"}
      </button>
      {view.step === "done" && (
        <GearEditor key={`gear-${view.id}`} view={view} onSaved={setView} onShop={onShop} />
      )}
      <AppearanceCard key={view.id} view={view} onSaved={setView} />
      {made ? (
        <>
          <PersonalityCard key={`personality-${view.id}`} view={view} onSaved={setView} />
          <HistoryCard key={`history-${view.id}`} view={view} onSaved={setView} />
        </>
      ) : (
        view.history && (
          <section className="rpg-card rpg-pad tv-log" aria-label="Character history">
            <span className="rpg-t">Who they are</span>
            {view.history.split(/\n\s*\n/).map((para, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: paragraphs of one saved text
              <p key={i} className="tv-log-line">
                {para}
              </p>
            ))}
          </section>
        )
      )}
      <span className="rpg-label">History</span>
      {byTerm(view.lifepath.log).map(([term, entries]) => (
        <section key={term} className="rpg-card rpg-pad tv-log" aria-label={`Term ${term}`}>
          {term > view.lifepath.terms ? (
            <span className="rpg-t">After the last term</span>
          ) : (
            <>
              <span className="rpg-t">Term {term}</span>
              <span className="rpg-f">
                Age {18 + (term - 1) * 4} to {18 + term * 4}
              </span>
              {view.term_heads?.[String(term)] && (
                <p className="tv-log-line tv-head">{view.term_heads[String(term)]}</p>
              )}
            </>
          )}
          {entries.map((e, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the log only grows
            <p key={i} className="tv-log-line">
              {storyLine(e)}
            </p>
          ))}
          {(term <= view.lifepath.terms || (!made && term === view.lifepath.terms + 1)) && (
            <SheetTermNote key={term} view={view} term={term} onSaved={setView} />
          )}
        </section>
      ))}
      <SavePoints characterId={view.id} name={view.name} onReverted={() => void load()} />
      <CharacterExport id={view.id} name={view.name} />
    </main>
  );
}
