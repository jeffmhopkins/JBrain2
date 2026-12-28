// The box's food tables (FOOD_TRACKER_PLAN.md F8a): USDA FoodData Central and Open Food Facts,
// downloaded to the box so a lookup never leaves it. Each can be downloaded, fetched again or
// removed from here, never from a shell. The estimate and Jerv read them as references.

import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import { Sheet } from "../components/Sheet";
import type { FoodRefSource } from "./types";

const POLL_MS = 2000;

const ABOUT: Record<FoodRefSource["id"], string> = {
  usda: "Plain foods like eggs, coffee and chicken, measured by the USDA, plus US brands.",
  off: "Packaged products from around the world with their barcodes, entered by volunteers.",
};

/** What a reference row needs: the food tables' and the medical tables' sources share it. */
export interface RefSourceLike {
  title: string;
  size_bytes: number;
  state: "idle" | "downloading" | "importing" | "ready" | "failed";
  bytes_done: number;
  bytes_total: number;
  rows: number;
  release: string;
  error: string;
}

function size(bytes: number): string {
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  return `${Math.round(bytes / 1e6)} MB`;
}

function count(rows: number, noun: string): string {
  if (rows >= 1e6) return `${(rows / 1e6).toFixed(1)} million ${noun}`;
  return `${rows.toLocaleString()} ${noun}`;
}

export function refRunning(s: RefSourceLike): boolean {
  return s.state === "downloading" || s.state === "importing";
}

function status(s: RefSourceLike, noun: string): string {
  if (s.state === "downloading") {
    const pct =
      s.bytes_total > 0 ? Math.min(99, Math.floor((100 * s.bytes_done) / s.bytes_total)) : 0;
    return `Downloading… ${pct}%`;
  }
  if (s.state === "importing") return "Reading it in…";
  if (s.state === "ready") return `${count(s.rows, noun)}${s.release ? ` · ${s.release}` : ""}`;
  if (s.state === "failed") return said(s.error);
  return `Not downloaded · ${size(s.size_bytes)}`;
}

function progress(s: RefSourceLike): number | null {
  if (!refRunning(s) || s.bytes_total <= 0) return null;
  return Math.min(1, s.bytes_done / s.bytes_total);
}

/** A failure as the owner reads it. The box words its own since the fix for USDA's servers
 *  being out of step; an older box's raw URL-and-digest reason reads as this instead. */
function said(error: string): string {
  if (!error) return "The download failed.";
  if (/https?:\/\//.test(error) || /\b[0-9a-f]{40,}\b/.test(error)) {
    return "The download didn't match what was expected. Try again later.";
  }
  return error;
}

export function RefRow({
  source,
  license,
  about,
  noun = "foods",
  onInstall,
  onRemove,
}: {
  source: RefSourceLike;
  license: string;
  about: string;
  /** What a row of this table is, for "33,250 drugs". */
  noun?: string;
  onInstall: () => Promise<void>;
  onRemove: () => Promise<void>;
}) {
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const has = source.rows > 0;
  // A failed first download has no rows, but its error is cleared by removing it too.
  const removable = has || source.state === "failed";
  const frac = progress(source);

  async function act(fn: () => Promise<void>) {
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
      setArmed(false);
    }
  }

  return (
    <li className="food-ref">
      <div className="food-ref-head">
        <span className="food-ref-title">{source.title}</span>
        <span className="food-ref-licence">{license}</span>
      </div>
      <p className="food-ref-about">{about}</p>
      <p className={`food-ref-status${source.state === "failed" ? " food-error-line" : ""}`}>
        {status(source, noun)}
      </p>
      {source.state === "ready" && source.error && (
        // An update that did not finish: the old copy still answers, and this says why.
        <p className="food-ref-status food-error-line">{said(source.error)}</p>
      )}
      {refRunning(source) && (
        <progress
          className="food-ref-bar"
          aria-label={`${source.title} progress`}
          max={100}
          {...(frac === null ? {} : { value: Math.round(frac * 100) })}
        />
      )}
      {!refRunning(source) && (
        <div className="food-ref-actions">
          <button
            type="button"
            className={`food-btn${has ? "" : " food-btn-primary"}`}
            disabled={busy}
            onClick={() => void act(onInstall)}
          >
            {has
              ? "Update"
              : source.state === "failed"
                ? "Try again"
                : `Download ${size(source.size_bytes)}`}
          </button>
          {removable && (
            <button
              type="button"
              className={`food-btn food-btn-danger${armed ? " armed" : ""}`}
              disabled={busy}
              onBlur={() => setArmed(false)}
              onClick={() => {
                if (!armed) {
                  setArmed(true);
                  return;
                }
                void act(onRemove);
              }}
            >
              {armed ? "Tap again to remove" : "Remove"}
            </button>
          )}
        </div>
      )}
    </li>
  );
}

export function FoodRefsSheet({ onClose }: { onClose: () => void }) {
  const [sources, setSources] = useState<FoodRefSource[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setSources(await api.foodRefs());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const anyRunning = sources?.some(refRunning) ?? false;
  useEffect(() => {
    if (!anyRunning) return;
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [anyRunning, load]);

  async function install(id: FoodRefSource["id"]) {
    try {
      setSources(await api.foodInstallRef(id));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function remove(id: FoodRefSource["id"]) {
    try {
      await api.foodRemoveRef(id);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <Sheet title="Food references" onClose={onClose}>
      <div className="food-refs">
        <p className="food-hint">
          Calorie counts check these tables first. They are references: the model still decides, and
          looking a food up never leaves the box.
        </p>
        {sources === null && !error && <p className="food-hint">Loading…</p>}
        {sources && (
          <ul className="food-ref-list">
            {sources.map((s) => (
              <RefRow
                key={s.id}
                source={s}
                license={s.licence}
                about={ABOUT[s.id]}
                onInstall={() => install(s.id)}
                onRemove={() => remove(s.id)}
              />
            ))}
          </ul>
        )}
        {error && (
          <p className="food-error-line" role="alert">
            {error}
          </p>
        )}
      </div>
    </Sheet>
  );
}
