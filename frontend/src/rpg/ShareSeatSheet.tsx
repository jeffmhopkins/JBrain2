// Share this seat (SCIFI_RPG_PLAN.md §3b): the owner lets someone else play one crew seat from
// their own phone, with no login. The link is shown once (only its hash is kept on the box),
// so it is copied or sent from here; below it, every link this game has had, each with its
// turns and expiry, any still holding its seat revocable (an expired one too, so its seat can
// come back to the owner).

import { useCallback, useEffect, useState } from "react";
import { ApiError, type RpgGame, type RpgSeatLink, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { CopyIcon, LinkIcon } from "../components/icons";
import { errorText } from "./bits";
import { seatUrl } from "./seat/link";

const STATUS_TONE: Record<RpgSeatLink["status"], "ok" | "amber" | "dim"> = {
  live: "ok",
  suspended: "amber",
  revoked: "dim",
  expired: "dim",
  ended: "dim",
};

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function clamp(n: number, lo: number, hi: number, fallback: number): number {
  return Number.isFinite(n) ? Math.min(hi, Math.max(lo, Math.round(n))) : fallback;
}

export function ShareSeatSheet({
  game,
  seat,
  name,
  onChanged,
  onClose,
}: {
  game: RpgGame;
  seat: string;
  name: string;
  /** A mint or a revoke changed a seat's kind: the game re-reads. */
  onChanged: () => void;
  onClose: () => void;
}) {
  const [hours, setHours] = useState("24");
  const [budget, setBudget] = useState("40");
  const [link, setLink] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const [links, setLinks] = useState<RpgSeatLink[]>([]);

  const load = useCallback(async () => {
    try {
      setLinks(await api.rpgSeatLinks(game.id));
    } catch (e) {
      setProblem(errorText(e));
    }
  }, [game.id]);

  useEffect(() => {
    void load();
  }, [load]);

  async function mint() {
    setBusy(true);
    setProblem("");
    try {
      const made = await api.rpgMintSeatLink(
        game.id,
        seat,
        clamp(Number(hours), 1, 168, 24),
        clamp(Number(budget), 1, 200, 40),
      );
      setLink(seatUrl(made.token));
      setCopied(false);
      onChanged();
      await load();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Couldn't make the link.");
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      setProblem("Couldn't reach the clipboard. Select the link and copy it.");
    }
  }

  async function send() {
    if (!link) return;
    try {
      await navigator.share({ title: `Play ${name} in ${game.title}`, url: link });
    } catch {
      // Dismissing the share sheet is not an error worth saying.
    }
  }

  async function revoke(id: string) {
    setProblem("");
    try {
      await api.rpgRevokeSeatLink(id);
      onChanged();
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "Couldn't revoke that link.");
    }
    await load();
  }

  const seatName = (id: string) =>
    id === seat
      ? name
      : (game.state.seats.find((s) => s.seat === id)?.sheet?.name ?? id.replace(/^s/, "Seat "));
  const canSend = typeof navigator.share === "function";

  return (
    <Sheet title={`Share ${name}'s seat`} onClose={onClose}>
      <div className="rpg-form">
        <p className="rpg-f rpg-sheet-note">
          Whoever opens the link plays {name} at this table from their own phone, with no login.
          They see the scene and {name}'s sheet, nothing else. It stops when it expires, runs out of
          turns, or you revoke it. Taking the seat back ends that link; sharing again makes a new
          one.
        </p>
        {link ? (
          <div className="rpg-form">
            <label className="rpg-field">
              <span className="rpg-label">Send this link. It is shown only once.</span>
              <input readOnly value={link} onFocus={(e) => e.currentTarget.select()} />
            </label>
            <div className="rpg-btns">
              <button type="button" className="rpg-btn pri" onClick={() => void copy()}>
                <CopyIcon size={16} />
                {copied ? "Copied" : "Copy link"}
              </button>
              {canSend && (
                <button type="button" className="rpg-btn" onClick={() => void send()}>
                  <LinkIcon size={16} />
                  Send…
                </button>
              )}
            </div>
          </div>
        ) : (
          <>
            <label className="rpg-field">
              <span className="rpg-label">Works for (hours)</span>
              <input
                type="number"
                inputMode="numeric"
                min={1}
                max={168}
                value={hours}
                onChange={(e) => setHours(e.target.value)}
              />
            </label>
            <label className="rpg-field">
              <span className="rpg-label">Turns it may take</span>
              <input
                type="number"
                inputMode="numeric"
                min={1}
                max={200}
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
              />
            </label>
            <button
              type="button"
              className="rpg-btn pri"
              disabled={busy}
              onClick={() => void mint()}
            >
              <LinkIcon size={16} />
              {busy ? "Making the link…" : "Create link"}
            </button>
          </>
        )}
        {problem && (
          <p className="rpg-msg bad" role="alert">
            {problem}
          </p>
        )}
        {links.length > 0 && (
          <div className="rpg-seat-rows" aria-label="Seat links">
            <span className="rpg-label">Links for this game</span>
            {links.map((l) => (
              <div key={l.link_id} className="rpg-seat-row">
                <span className="rpg-grow">
                  <span className="rpg-t">
                    {seatName(l.seat)}{" "}
                    <span className={`rpg-badge ${STATUS_TONE[l.status]}`}>{l.status}</span>
                  </span>
                  <span className="rpg-f">
                    {l.turns_used}/{l.turn_budget} turns · expires {when(l.expires_at)}
                  </span>
                </span>
                {(l.status === "live" || l.status === "expired" || l.status === "suspended") && (
                  <button
                    type="button"
                    className="rpg-btn sm"
                    aria-label={`Revoke the link for ${seatName(l.seat)}`}
                    onClick={() => void revoke(l.link_id)}
                  >
                    Revoke
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </Sheet>
  );
}
