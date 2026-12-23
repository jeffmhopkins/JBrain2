// A Traveller's gear as a history (owner, 2026-12-12): what they carry, each thing's comment,
// the log of every gain, buy, sale and loss, the owner's own edits on the sheet, and the
// outfitting shop, both between games (any tech level the owner picks) and on a shopping trip
// the referee opens in a game (capped at the world's tech level). The engine keeps every
// number: a buy pays the rules' list price, a sale gets half back.

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  type RpgGame,
  type RpgPersona,
  type TravellerShopGear as TravellerGear,
  type TravellerGearEntry,
  type TravellerHeld,
  type TravellerView,
  api,
} from "../../api/client";
import { useBackLayer } from "../../backLayers";
import { Sheet } from "../../components/Sheet";
import { errorText } from "../bits";
import { seatName } from "../game";
import { travellerSheet } from "./body";

export function credits(n: number): string {
  return `Cr${n.toLocaleString("en-GB")}`;
}

const VERBS: Record<TravellerGearEntry["change"], string> = {
  start: "Started with",
  gain: "Gained",
  buy: "Bought",
  lose: "Lost",
  sell: "Sold",
  note: "Note on",
};

const WHERE: Record<TravellerGearEntry["where"], string> = {
  creation: "creation",
  play: "in play",
  shop: "the shop",
  sheet: "by hand",
};

/** One log line: "Bought 2 × Dart Pistol for Cr600". */
export function gearLine(e: TravellerGearEntry): string {
  const qty = e.qty > 1 && e.change !== "note" ? `${e.qty} × ` : "";
  const money = e.cost !== undefined ? ` for ${credits(e.cost)}` : "";
  return `${VERBS[e.change] ?? e.change} ${qty}${e.item}${money}`;
}

function when(e: TravellerGearEntry): string {
  if (!e.at) return "Before play";
  const d = new Date(e.at);
  return Number.isNaN(d.getTime())
    ? e.at
    : d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

/** The whole log, newest first. */
export function GearLog({ log }: { log: TravellerGearEntry[] }) {
  if (log.length === 0) return <p className="rpg-empty">Nothing recorded yet.</p>;
  return (
    <>
      {[...log].reverse().map((e, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: the log only grows
        <div key={i} className="tv-row">
          <span className="tv-grow">
            {gearLine(e)}
            <small>
              {when(e)} · {e.place || WHERE[e.where] || e.where}
              {e.why ? ` · ${e.why}` : ""}
            </small>
          </span>
          {e.credits !== undefined && <span className="tv-val">{credits(e.credits)}</span>}
        </div>
      ))}
    </>
  );
}

type Edit = { item: string; mode: "note" | "lose" } | null;

/** What they carry, editable by the owner between games: add anything, take some away, or
 *  change the comment on a thing. Every edit is a log entry. */
export function GearEditor({
  view,
  onSaved,
  onShop,
}: {
  view: TravellerView;
  onSaved: (v: TravellerView) => void;
  onShop?: (() => void) | undefined;
}) {
  const inv = view.inventory ?? { held: [], log: [] };
  const [edit, setEdit] = useState<Edit>(null);
  const [text, setText] = useState("");
  const [qty, setQty] = useState(1);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [showLog, setShowLog] = useState(false);
  const made = view.step === "done";

  const send = async (go: () => Promise<TravellerView>) => {
    setBusy(true);
    setError("");
    try {
      onSaved(await go());
      setEdit(null);
      setAdding(false);
      setText("");
      setName("");
      setQty(1);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const open = (h: TravellerHeld, mode: "note" | "lose") => {
    setAdding(false);
    setEdit({ item: h.name, mode });
    setText(mode === "note" ? h.note : "");
    setQty(1);
  };

  return (
    <section className="rpg-card rpg-pad tv-col" aria-label="Gear">
      <span className="rpg-t">Gear · {credits(view.lifepath.credits)}</span>
      {inv.held.length === 0 && <p className="rpg-empty">They carry nothing yet.</p>}
      {inv.held.map((h) => (
        <div key={h.name} className="tv-gear-item">
          <div className="tv-row">
            <span className="tv-grow">
              <span>
                {h.name}
                {h.qty > 1 ? ` × ${h.qty}` : ""}
              </span>
              {h.note && <small>{h.note}</small>}
            </span>
            {made && (
              <>
                <button
                  type="button"
                  className="rpg-btn sm"
                  disabled={busy}
                  onClick={() => open(h, "note")}
                >
                  Comment
                </button>
                <button
                  type="button"
                  className="rpg-btn sm"
                  disabled={busy}
                  onClick={() => open(h, "lose")}
                >
                  Remove
                </button>
              </>
            )}
          </div>
          {edit?.item === h.name && (
            <div className="rpg-form tv-gear-form">
              {edit.mode === "lose" && h.qty > 1 && (
                <label className="rpg-field">
                  How many
                  <input
                    type="number"
                    min={1}
                    max={h.qty}
                    value={qty}
                    onChange={(e) => setQty(Math.max(1, Number(e.target.value) || 1))}
                  />
                </label>
              )}
              <label className="rpg-field">
                {edit.mode === "note" ? "Comment" : "Why it's gone"}
                <input
                  value={text}
                  maxLength={300}
                  placeholder={
                    edit.mode === "note"
                      ? "A gift from the captain for a job well done"
                      : "Sold, broken, lost…"
                  }
                  onChange={(e) => setText(e.target.value)}
                />
              </label>
              <div className="tv-gear-btns">
                <button
                  type="button"
                  className="rpg-btn pri sm"
                  disabled={busy || (edit.mode === "lose" && !text.trim())}
                  onClick={() =>
                    void send(() =>
                      api.travellerGear(
                        view.id,
                        edit.mode === "note"
                          ? { change: "note", item: h.name, why: text }
                          : { change: "lose", item: h.name, qty, why: text },
                      ),
                    )
                  }
                >
                  {edit.mode === "note" ? "Save comment" : "Remove"}
                </button>
                <button type="button" className="rpg-btn sm" onClick={() => setEdit(null)}>
                  Cancel
                </button>
              </div>
            </div>
          )}
        </div>
      ))}
      {made && adding && (
        <div className="rpg-form tv-gear-form">
          <label className="rpg-field">
            Item
            <input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="rpg-field">
            How many
            <input
              type="number"
              min={1}
              max={999}
              value={qty}
              onChange={(e) => setQty(Math.max(1, Number(e.target.value) || 1))}
            />
          </label>
          <label className="rpg-field">
            Where it came from
            <input
              value={text}
              maxLength={300}
              placeholder="A gift from the captain for a job well done"
              onChange={(e) => setText(e.target.value)}
            />
          </label>
          <div className="tv-gear-btns">
            <button
              type="button"
              className="rpg-btn pri sm"
              disabled={busy || !name.trim() || !text.trim()}
              onClick={() =>
                void send(() =>
                  api.travellerGear(view.id, { change: "gain", item: name, qty, why: text }),
                )
              }
            >
              Add
            </button>
            <button type="button" className="rpg-btn sm" onClick={() => setAdding(false)}>
              Cancel
            </button>
          </div>
        </div>
      )}
      {error && <p className="rpg-msg bad">{error}</p>}
      {made && (
        <div className="tv-gear-btns">
          {!adding && (
            <button
              type="button"
              className="rpg-btn sm"
              disabled={busy}
              onClick={() => {
                setEdit(null);
                setText("");
                setQty(1);
                setAdding(true);
              }}
            >
              Add an item
            </button>
          )}
          {onShop && (
            <button type="button" className="rpg-btn sm" onClick={onShop}>
              Outfitting shop
            </button>
          )}
        </div>
      )}
      <button
        type="button"
        className="rpg-btn sm"
        aria-expanded={showLog}
        onClick={() => setShowLog((v) => !v)}
      >
        {showLog ? "Hide the gear log" : `Gear log (${inv.log.length})`}
      </button>
      {showLog && <GearLog log={inv.log} />}
    </section>
  );
}

// ---------- the shop ----------

const SECTIONS = [
  ["all", "All"],
  ["weapons", "Weapons"],
  ["armour", "Armor"],
  ["equipment", "Equipment"],
] as const;
type Section = (typeof SECTIONS)[number][0];

function title(text: string): string {
  return text.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/** The numbers a row shows beside its price: weight, damage, range, protection. */
export function gearStats(g: TravellerGear): string {
  const s = g.stats;
  const out: string[] = [];
  if (s.damage !== undefined) out.push(`dmg ${String(s.damage)}`);
  if (s.range !== undefined) out.push(`range ${String(s.range)}`);
  if (s.protection !== undefined) out.push(`prot ${String(s.protection)}`);
  if (s.protection_vs_lasers !== undefined) out.push(`${String(s.protection_vs_lasers)} vs lasers`);
  if (s.stacks_with_other_armour === true) out.push("worn over other armor");
  if (typeof s.skill_required === "string" && s.skill_required)
    out.push(`needs ${s.skill_required}`);
  if (s.kg !== undefined) out.push(`${String(s.kg)} kg`);
  if (Array.isArray(s.traits) && s.traits.length) out.push(s.traits.join(", "));
  else if (typeof s.traits === "string" && s.traits) out.push(s.traits);
  return out.join(" · ");
}

/** The shelves, by section and category, with each thing's TL, price, weight and numbers. */
export function ShopShelves({
  shelf,
  money,
  held,
  busy,
  onBuy,
  onSell,
}: {
  shelf: TravellerGear[];
  money: number;
  held: { name: string; qty: number }[];
  busy: boolean;
  onBuy: (g: TravellerGear) => void;
  onSell: (name: string) => void;
}) {
  const [section, setSection] = useState<Section>("all");
  const [q, setQ] = useState("");
  const names = useMemo(() => new Set(shelf.map((g) => g.name.toLowerCase())), [shelf]);
  const shown = shelf.filter(
    (g) =>
      (section === "all" || g.section === section) &&
      (!q.trim() ||
        `${g.name} ${g.category ?? ""} ${g.summary}`
          .toLowerCase()
          .includes(q.trim().toLowerCase())),
  );
  const groups: [string, TravellerGear[]][] = [];
  for (const g of shown) {
    const head = `${title(g.section)}${g.category ? ` · ${title(g.category)}` : ""}`;
    const last = groups.at(-1);
    if (last && last[0] === head) last[1].push(g);
    else groups.push([head, [g]]);
  }
  const sellable = held.filter((h) => names.has(h.name.toLowerCase()));
  return (
    <>
      {sellable.length > 0 && (
        <>
          <span className="rpg-label">Sell (half the list price)</span>
          <section className="rpg-card rpg-pad">
            {sellable.map((h) => (
              <div key={h.name} className="tv-row">
                <span className="tv-grow">
                  {h.name}
                  {h.qty > 1 ? ` × ${h.qty}` : ""}
                </span>
                <button
                  type="button"
                  className="rpg-btn sm"
                  disabled={busy}
                  onClick={() => onSell(h.name)}
                >
                  Sell one
                </button>
              </div>
            ))}
          </section>
        </>
      )}
      <div className="seg-row tv-tabs" role="tablist">
        {SECTIONS.map(([k, label]) => (
          <button
            key={k}
            type="button"
            role="tab"
            aria-selected={section === k}
            className={`seg${section === k ? " seg-on" : ""}`}
            onClick={() => setSection(k)}
          >
            {label}
          </button>
        ))}
      </div>
      <label className="rpg-field">
        <input
          type="search"
          aria-label="Search the shop"
          placeholder="Search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </label>
      {shelf.length === 0 && (
        <p className="rpg-empty">The rules pack lists no priced gear to sell.</p>
      )}
      {shelf.length > 0 && shown.length === 0 && <p className="rpg-empty">Nothing matches.</p>}
      {groups.map(([head, rows]) => (
        <section key={head} className="rpg-card rpg-pad" aria-label={head}>
          <span className="rpg-t">{head}</span>
          {rows.map((g) => (
            <div key={g.id} className="tv-row">
              <span className="tv-grow">
                <span>
                  {g.name} <span className="rpg-badge dim">TL{g.tl}</span>
                </span>
                <small>
                  {[gearStats(g), g.summary, g.pages ? `p${g.pages}` : ""]
                    .filter(Boolean)
                    .join(" · ")}
                </small>
              </span>
              <span className="tv-val">{credits(g.cost)}</span>
              <button
                type="button"
                className="rpg-btn sm"
                disabled={busy || g.cost > money}
                aria-label={`Buy ${g.name}`}
                onClick={() => onBuy(g)}
              >
                Buy
              </button>
            </div>
          ))}
        </section>
      ))}
    </>
  );
}

const TLS = Array.from({ length: 16 }, (_, i) => i);

/** The outfitting shop between games: any finished Traveller, any tech level the owner picks
 *  for the trip (a backwater sells less than a high-tech world). */
export function TravellerShop({ id, onClose }: { id: number; onClose: () => void }) {
  useBackLayer(onClose);
  const [view, setView] = useState<TravellerView | null>(null);
  const [shelf, setShelf] = useState<TravellerGear[] | null>(null);
  const [tl, setTl] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [said, setSaid] = useState("");

  useEffect(() => {
    api
      .traveller(id)
      .then(setView)
      .catch((e: unknown) => setError(errorText(e)));
  }, [id]);
  const pack = view?.pack;
  useEffect(() => {
    if (!pack) return;
    let live = true;
    api
      .travellerShelf(pack, tl)
      .then((s) => live && setShelf(s))
      .catch((e: unknown) => live && setError(errorText(e)));
    return () => {
      live = false;
    };
  }, [pack, tl]);

  const trade = useCallback(
    async (change: "buy" | "sell", item: string, label: string) => {
      setBusy(true);
      setError("");
      try {
        const next = await api.travellerGear(
          id,
          change === "buy" ? { change, item, tl } : { change, item },
        );
        setView(next);
        setSaid(`${change === "buy" ? "Bought" : "Sold"} ${label}.`);
      } catch (e) {
        setError(errorText(e));
      } finally {
        setBusy(false);
      }
    },
    [id, tl],
  );

  if (!view) {
    return (
      <main className="screen-body rpg-screen">
        {error ? <p className="rpg-msg bad">{error}</p> : <p className="rpg-empty">Loading…</p>}
      </main>
    );
  }
  const made = view.step === "done";
  const held = view.inventory?.held ?? [];
  return (
    <main className="screen-body rpg-screen tv">
      <section className="rpg-card rpg-pad tv-col" aria-label="Outfitting shop">
        <span className="rpg-t">Outfitting shop · {view.name}</span>
        <span className="rpg-f">
          {credits(view.lifepath.credits)} to spend. Prices are the rules' list prices; every buy
          and sale goes on the gear log.
        </span>
        <label className="rpg-field">
          The world's tech level
          <select
            value={tl === null ? "" : String(tl)}
            onChange={(e) => setTl(e.target.value === "" ? null : Number(e.target.value))}
          >
            <option value="">Any (everything in the rules)</option>
            {TLS.map((n) => (
              <option key={n} value={n}>
                TL{n}
              </option>
            ))}
          </select>
        </label>
      </section>
      {!made && <p className="rpg-msg bad">Finish making this Traveller before they shop.</p>}
      {said && <p className="rpg-msg">{said}</p>}
      {error && <p className="rpg-msg bad">{error}</p>}
      {made && shelf === null && !error && <p className="rpg-empty">Loading the shelves…</p>}
      {made && shelf && (
        <ShopShelves
          shelf={shelf}
          money={view.lifepath.credits}
          held={held}
          busy={busy}
          onBuy={(g) => void trade("buy", g.id, g.name)}
          onSell={(name) => void trade("sell", name, name)}
        />
      )}
    </main>
  );
}

/** Count what a seat's sheet carries, from its items list (the log keeps it current). */
function carried(items: string[]): { name: string; qty: number }[] {
  const out = new Map<string, { name: string; qty: number }>();
  for (const n of items) {
    const k = n.toLowerCase();
    const got = out.get(k);
    if (got) got.qty += 1;
    else out.set(k, { name: n, qty: 1 });
  }
  return [...out.values()];
}

/** A shopping trip the referee opened in a game: the owner outfits any of the crew, up to the
 *  world's tech level. Each buy shows in the story; the turn is not taken. */
export function GameShopSheet({
  game,
  personas,
  onClose,
  onBought,
}: {
  game: RpgGame;
  personas: RpgPersona[];
  onClose: () => void;
  onBought: () => void;
}) {
  const trip = game.state.shop;
  // The living crew: the dead only lose things, and that is the referee's to say.
  const crew = game.state.seats.filter((s) => {
    const sheet = s.seat !== "gm" && s.kind !== "empty" ? travellerSheet(s) : null;
    return sheet !== null && !sheet.dead;
  });
  const [seat, setSeat] = useState(crew[0]?.seat ?? "");
  const [shelf, setShelf] = useState<TravellerGear[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const tl = trip?.tl;
  // Each Traveller buys from the pack they were made on, as the server prices it.
  const pack = travellerSheet(crew.find((s) => s.seat === seat))?.pack;
  useEffect(() => {
    setShelf(null);
    if (!pack || tl === undefined) return;
    let live = true;
    api
      .travellerShelf(pack, tl)
      .then((s) => live && setShelf(s))
      .catch((e: unknown) => live && setError(errorText(e)));
    return () => {
      live = false;
    };
  }, [pack, tl]);
  const chosen = crew.find((s) => s.seat === seat);
  const sheet = chosen ? travellerSheet(chosen) : null;
  const trade = async (change: "buy" | "sell", what: string) => {
    setBusy(true);
    setError("");
    try {
      await api.rpgShop(game.id, seat, change, what);
      onBought();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Sheet title={trip ? `Shopping at ${trip.place}` : "Shopping"} onClose={onClose}>
      <div className="rpg-form">
        {!trip ? (
          <p className="rpg-empty">The shop has closed.</p>
        ) : (
          <>
            <span className="rpg-f">
              Up to TL{trip.tl}. Each buy pays the list price and shows in the story.
            </span>
            <label className="rpg-field">
              Shopping for
              <select value={seat} onChange={(e) => setSeat(e.target.value)}>
                {crew.map((s) => (
                  <option key={s.seat} value={s.seat}>
                    {seatName(s, personas)}
                  </option>
                ))}
              </select>
            </label>
            {sheet && (
              <span className="rpg-t">{credits(sheet.lifepath.credits ?? 0)} to spend</span>
            )}
            {error && <p className="rpg-msg bad">{error}</p>}
            {shelf === null && !error && <p className="rpg-empty">Loading the shelves…</p>}
            {shelf && sheet && (
              <ShopShelves
                shelf={shelf}
                money={sheet.lifepath.credits ?? 0}
                held={carried(sheet.lifepath.items ?? [])}
                busy={busy}
                onBuy={(g) => void trade("buy", g.id)}
                onSell={(name) => void trade("sell", name)}
              />
            )}
          </>
        )}
      </div>
    </Sheet>
  );
}
