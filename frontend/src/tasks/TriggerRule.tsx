// A place task's "only if" rule, built the way the owner picked (2026-12-27, "say it, then
// blocks"): he types or dictates the rule, the box reads it into pieces, and the blocks under it
// let him fix any piece, add more, or group them as "all of these" or "any of these". A plain
// sentence reads the whole rule back so a wrong piece shows in words.

import { type ReactNode, useState } from "react";
import {
  type PlaceGeofence,
  type PlaceTransition,
  type RuleDraft,
  type RuleGroup,
  type RuleLeaf,
  type RuleNode,
  type TileTracker,
  api,
} from "../api/client";
import { PickOne } from "../components/PickOne";

const DAY_SHORT = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
const DAY_NAME = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
// The same readings the box's prompt uses, so a preset and a spoken "morning" agree.
const PRESETS: { label: string; from: string; until: string }[] = [
  { label: "Morning", from: "05:00", until: "12:00" },
  { label: "Afternoon", from: "12:00", until: "17:00" },
  { label: "Evening", from: "17:00", until: "22:00" },
  { label: "Night", from: "22:00", until: "05:00" },
];

export const isGroup = (n: RuleNode): n is RuleGroup => "all" in n || "any" in n;
const kids = (g: RuleGroup): RuleNode[] => ("all" in g ? g.all : g.any);
const withKids = (g: RuleGroup, next: RuleNode[]): RuleGroup =>
  "all" in g ? { all: next } : { any: next };

/** The rule as the box should store it: empty groups dropped, an empty rule as none. */
export function tidyRule(rule: RuleGroup | null): RuleGroup | null {
  if (!rule) return null;
  const tidy = (g: RuleGroup): RuleGroup =>
    withKids(
      g,
      kids(g)
        .map((k) => (isGroup(k) ? tidy(k) : k))
        .filter((k) => !isGroup(k) || kids(k).length > 0),
    );
  const out = tidy(rule);
  return kids(out).length ? out : null;
}

function clock(hhmm: string): string {
  const [h, m] = hhmm.split(":").map(Number);
  if (h === undefined || m === undefined || Number.isNaN(h) || Number.isNaN(m)) return hhmm;
  const half = h < 12 ? "AM" : "PM";
  const hour = h % 12 === 0 ? 12 : h % 12;
  return m === 0 ? `${hour} ${half}` : `${hour}:${String(m).padStart(2, "0")} ${half}`;
}

function daysWords(days: number[]): string {
  const d = [...days].sort((a, b) => a - b);
  const run = d.length > 2 && d.every((v, i) => i === 0 || v === (d[i - 1] ?? 0) + 1);
  if (d.join() === "1,2,3,4,5") return "it's a weekday";
  if (d.join() === "0,6") return "it's the weekend";
  if (run) return `it's ${DAY_NAME[d[0] ?? 0]} to ${DAY_NAME[d[d.length - 1] ?? 0]}`;
  return `it's ${d.map((x) => DAY_NAME[x]).join(" or ")}`;
}

function leafWords(leaf: RuleLeaf, tileName: (id: string) => string): string {
  if (leaf.kind === "days") return daysWords(leaf.days);
  if (leaf.kind === "between") return `it's between ${clock(leaf.from)} and ${clock(leaf.until)}`;
  const name = tileName(leaf.tile);
  return leaf.is === "behind" ? `${name} stays behind` : `${name} comes with me`;
}

function nodeWords(node: RuleNode, tileName: (id: string) => string): string {
  if (!isGroup(node)) return leafWords(node, tileName);
  const parts = kids(node).map((k) => nodeWords(k, tileName));
  if (parts.length === 0) return "";
  const join = "all" in node ? " and " : " or ";
  return parts.length > 1 && "any" in node ? `(${parts.join(join)})` : parts.join(join);
}

/** The whole trigger in one sentence: "Runs when I leave Home, Wednesday to Friday, …". */
export function readBack(
  transition: PlaceTransition,
  placeName: string | null,
  who: string | null,
  rule: RuleGroup | null,
  tileName: (id: string) => string,
): string {
  const verb = who
    ? `${who} ${transition === "enter" ? "arrives at" : "leaves"}`
    : `I ${transition === "enter" ? "arrive at" : "leave"}`;
  const head = `Runs when ${verb} ${placeName ?? "a place"}`;
  const tidy = tidyRule(rule);
  const tail = tidy ? nodeWords(tidy, tileName) : "";
  return tail ? `${head}, only if ${tail}.` : `${head}.`;
}

// ---- the words box ----

export function SayIt({ onRead }: { onRead: (draft: RuleDraft) => void }): ReactNode {
  const [words, setWords] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function read(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      onRead(await api.ruleFromWords(words.trim()));
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : "Couldn't read that just now.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="trule-say">
      <label className="trule-label" htmlFor="trule-words">
        Say when it runs
      </label>
      <textarea
        id="trule-words"
        className="ted-input trule-words"
        rows={3}
        maxLength={500}
        placeholder="When I leave home Wednesday to Friday in the morning and I left my keys"
        value={words}
        onChange={(e) => setWords(e.target.value)}
      />
      <button
        type="button"
        className="trule-read"
        disabled={busy || !words.trim()}
        onClick={() => void read()}
      >
        {busy ? "Reading…" : "Make it pieces"}
      </button>
      <p className="ted-hint">
        Type it, or use your keyboard's mic. You can fix every piece below.
      </p>
      {error && (
        <p className="ted-hint trule-warn" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

// ---- the blocks ----

function newLeaf(kind: RuleLeaf["kind"], tiles: TileTracker[]): RuleLeaf {
  if (kind === "days") return { kind, days: [1, 2, 3, 4, 5] };
  if (kind === "between") return { kind, from: "05:00", until: "12:00" };
  return { kind, tile: tiles[0]?.id ?? "", is: "behind" };
}

function LeafBlock({
  leaf,
  tiles,
  onChange,
  onRemove,
}: {
  leaf: RuleLeaf;
  tiles: TileTracker[];
  onChange: (next: RuleLeaf) => void;
  onRemove: () => void;
}): ReactNode {
  const title =
    leaf.kind === "days" ? "On these days" : leaf.kind === "between" ? "Between" : "A Tile";
  return (
    <div className={`trule-block trule-${leaf.kind}`}>
      <div className="trule-head">
        <span className="trule-title">{title}</span>
        <button
          type="button"
          className="trule-x"
          aria-label={`Remove ${title.toLowerCase()}`}
          onClick={onRemove}
        >
          ×
        </button>
      </div>
      {leaf.kind === "days" && (
        <div className="trule-days">
          {DAY_SHORT.map((d, i) => {
            const on = leaf.days.includes(i);
            return (
              <button
                key={d}
                type="button"
                className={`trule-day${on ? " on" : ""}`}
                aria-pressed={on}
                aria-label={DAY_NAME[i]}
                onClick={() => {
                  const next = on ? leaf.days.filter((x) => x !== i) : [...leaf.days, i];
                  if (next.length) onChange({ ...leaf, days: next.sort((a, b) => a - b) });
                }}
              >
                {d}
              </button>
            );
          })}
        </div>
      )}
      {leaf.kind === "between" && (
        <>
          <div className="trule-chips">
            {PRESETS.map((p) => {
              const on = p.from === leaf.from && p.until === leaf.until;
              return (
                <button
                  key={p.label}
                  type="button"
                  className={`trule-chip${on ? " on" : ""}`}
                  aria-pressed={on}
                  onClick={() => onChange({ ...leaf, from: p.from, until: p.until })}
                >
                  {p.label}
                </button>
              );
            })}
          </div>
          <div className="trule-times">
            <input
              type="time"
              className="ted-input"
              aria-label="From"
              value={leaf.from}
              onChange={(e) =>
                e.target.value &&
                e.target.value !== leaf.until &&
                onChange({ ...leaf, from: e.target.value })
              }
            />
            <span>to</span>
            <input
              type="time"
              className="ted-input"
              aria-label="Until"
              value={leaf.until}
              onChange={(e) =>
                e.target.value &&
                e.target.value !== leaf.from &&
                onChange({ ...leaf, until: e.target.value })
              }
            />
          </div>
          <p className="ted-hint">Judged on when you crossed. A window can pass midnight.</p>
        </>
      )}
      {leaf.kind === "tile" && (
        <>
          <select
            className="ted-input"
            aria-label="Tile"
            value={leaf.tile}
            onChange={(e) => onChange({ ...leaf, tile: e.target.value })}
          >
            {!tiles.some((t) => t.id === leaf.tile) && (
              <option value={leaf.tile}>
                {leaf.tile ? "A Tile no longer linked" : "Pick a Tile"}
              </option>
            )}
            {tiles.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
          <PickOne
            label="The Tile"
            className="ted-seg ted-seg-gap"
            options={[
              { key: "behind", label: "Stays behind" },
              { key: "with_me", label: "Comes with me" },
            ]}
            value={leaf.is}
            onPick={(is) => onChange({ ...leaf, is })}
          />
          <p className="ted-hint">
            Checked about 3 minutes after you cross: if your phone hasn't heard it by then, it
            stayed behind.
          </p>
        </>
      )}
    </div>
  );
}

function AddMenu({
  onAdd,
  allowGroup,
  hasTiles,
}: {
  onAdd: (node: RuleNode | "days" | "between" | "tile") => void;
  allowGroup: boolean;
  hasTiles: boolean;
}): ReactNode {
  const [open, setOpen] = useState(false);
  if (!open) {
    return (
      <button type="button" className="trule-add" onClick={() => setOpen(true)}>
        + Add a condition
      </button>
    );
  }
  const pick = (n: RuleNode | "days" | "between" | "tile") => {
    setOpen(false);
    onAdd(n);
  };
  return (
    <div className="trule-menu">
      <button type="button" className="trule-chip" onClick={() => pick("days")}>
        Days
      </button>
      <button type="button" className="trule-chip" onClick={() => pick("between")}>
        Times
      </button>
      {hasTiles && (
        <button type="button" className="trule-chip" onClick={() => pick("tile")}>
          A Tile
        </button>
      )}
      {allowGroup && (
        <button type="button" className="trule-chip" onClick={() => pick({ any: [] })}>
          A group
        </button>
      )}
      <button type="button" className="trule-chip" onClick={() => setOpen(false)}>
        Cancel
      </button>
    </div>
  );
}

function GroupBlock({
  group,
  tiles,
  depth,
  onChange,
  onRemove,
}: {
  group: RuleGroup;
  tiles: TileTracker[];
  depth: number;
  onChange: (next: RuleGroup) => void;
  onRemove?: () => void;
}): ReactNode {
  const list = kids(group);
  const set = (i: number, next: RuleNode | null) =>
    onChange(
      withKids(
        group,
        next === null ? list.filter((_, j) => j !== i) : list.map((k, j) => (j === i ? next : k)),
      ),
    );
  return (
    <div className={`trule-group${depth ? " nested" : ""}`}>
      <div className="trule-head">
        <span className="trule-title">{depth ? "A group" : "Only if"}</span>
        <PickOne
          label={depth ? "This group" : "Only if"}
          className="trule-mode"
          options={[
            { key: "all", label: "All of these" },
            { key: "any", label: "Any of these" },
          ]}
          value={"all" in group ? "all" : "any"}
          onPick={(m) => onChange(m === "all" ? { all: list } : { any: list })}
        />
        {onRemove && (
          <button type="button" className="trule-x" aria-label="Remove group" onClick={onRemove}>
            ×
          </button>
        )}
      </div>
      {list.map((k, i) =>
        isGroup(k) ? (
          <GroupBlock
            // biome-ignore lint/suspicious/noArrayIndexKey: pieces have no id of their own
            key={i}
            group={k}
            tiles={tiles}
            depth={depth + 1}
            onChange={(next) => set(i, next)}
            onRemove={() => set(i, null)}
          />
        ) : (
          <LeafBlock
            // biome-ignore lint/suspicious/noArrayIndexKey: pieces have no id of their own
            key={i}
            leaf={k}
            tiles={tiles}
            onChange={(next) => set(i, next)}
            onRemove={() => set(i, null)}
          />
        ),
      )}
      <AddMenu
        hasTiles={tiles.length > 0}
        allowGroup={depth === 0}
        onAdd={(n) =>
          onChange(withKids(group, [...list, typeof n === "string" ? newLeaf(n, tiles) : n]))
        }
      />
    </div>
  );
}

/** The blocks for one place task's rule, with the read-back under them. */
export function RuleBlocks({
  rule,
  onChange,
  tiles,
  transition,
  place,
  who,
}: {
  rule: RuleGroup | null;
  onChange: (next: RuleGroup | null) => void;
  tiles: TileTracker[];
  transition: PlaceTransition;
  place: PlaceGeofence | null;
  who: string | null;
}): ReactNode {
  const tileName = (id: string) => tiles.find((t) => t.id === id)?.name ?? "the Tile";
  return (
    <>
      <GroupBlock
        group={rule ?? { all: [] }}
        tiles={tiles}
        depth={0}
        onChange={(next) => onChange(kids(next).length || "any" in next ? next : null)}
      />
      <div className="trule-readback" aria-live="polite">
        <span className="trule-label">Reads as</span>
        <span>{readBack(transition, place?.name ?? null, who, rule, tileName)}</span>
      </div>
    </>
  );
}
