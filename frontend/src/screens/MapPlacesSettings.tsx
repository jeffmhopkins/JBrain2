// Server settings → The assistant → Map places: the US states whose shops and addresses are
// kept on the box, so Brain names a stop ("probably the grocer on Main St") from a local
// lookup instead of asking the owner or sending the point anywhere. A download runs on the
// box for a few minutes; the line polls until it leaves "loading", drawing the box's own
// report of how far it has got (step, places read, DuckDB's share of the scan) as a bar.

import { type ReactNode, useCallback, useEffect, useState } from "react";
import { type MapPlaces, type MapPlacesProgress, type MapRegion, api } from "../api/client";
import { SettingHint } from "../components/SettingsControls";

const POLL_MS = 3000;

export type MapPlacesState = {
  data: MapPlaces | null;
  error: string | null;
  download: (code: string) => void;
  remove: (code: string) => void;
};

// A box older than this screen answers the route with a 404 or an empty body.
function shaped(d: MapPlaces): MapPlaces | null {
  return Array.isArray(d?.regions) && Array.isArray(d?.states) ? d : null;
}

export function useMapPlaces(): MapPlacesState {
  const [data, setRaw] = useState<MapPlaces | null>(null);
  const [error, setError] = useState<string | null>(null);
  const setData = useCallback((d: MapPlaces) => {
    setRaw(shaped(d));
    // A read that worked clears a blip an earlier poll reported.
    setError(null);
  }, []);
  const load = useCallback(() => {
    void api
      .mapPlaces()
      .then(setData)
      .catch(() => setError("Couldn't read the map places on the box."));
  }, [setData]);
  useEffect(() => load(), [load]);
  const busy = data?.busy ?? "";
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(load, POLL_MS);
    return () => clearInterval(t);
  }, [busy, load]);
  const act = (call: Promise<MapPlaces>) => {
    setError(null);
    call.then(setData).catch((e: unknown) => {
      setError(e instanceof Error ? e.message : "That didn't work.");
      load();
    });
  };
  return {
    data,
    error,
    download: (code) => act(api.mapPlacesDownload(code)),
    remove: (code) => act(api.mapPlacesRemove(code)),
  };
}

export function mapPlacesSummary(m: MapPlacesState): string {
  if (!m.data) return "";
  const loading = m.data.regions.find((r) => r.status === "loading");
  if (loading) {
    const pct = m.data.progress?.percent;
    return pct == null
      ? `Downloading ${loading.name}…`
      : `Downloading ${loading.name} · ${Math.floor(pct)}%`;
  }
  const ready = m.data.regions.filter((r) => r.status === "ready" || r.place_count > 0);
  return ready.length ? ready.map((r) => r.name).join(" · ") : "None";
}

function count(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M places`;
  if (n >= 1_000) return `${Math.round(n / 1_000)}K places`;
  return `${n} places`;
}

function released(release: string): string {
  // Overture names a release by its date, "2026-12-16.0".
  const d = new Date(`${release.slice(0, 10)}T12:00:00`);
  return Number.isNaN(d.getTime())
    ? release
    : d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** What the running download is doing, from the box's own report. */
export function progressMeta(p: MapPlacesProgress): string {
  if (p.step === "release") return "Finding the newest Overture release…";
  if (p.step === "saving") return `Saving ${count(p.places)}…`;
  const read = p.places > 0 ? `${count(p.places)} so far` : "Starting the read…";
  return p.percent == null ? read : `${read} · ${Math.floor(p.percent)}%`;
}

export function regionMeta(r: MapRegion, progress?: MapPlacesProgress | null): string {
  if (r.status === "loading") {
    return progress ? progressMeta(progress) : "Downloading… a big state takes a few minutes";
  }
  const had = r.place_count > 0 ? `${count(r.place_count)} · ${released(r.release)}` : "";
  if (r.status === "failed") return [had && `Kept ${had}`, r.error].filter(Boolean).join(" · ");
  return had;
}

/** The bar under a downloading state. Full width of the row; without a figure from the box it
 *  sweeps rather than guess one. */
function ProgressBar({ name, percent }: { name: string; percent: number | null }): ReactNode {
  const known = percent != null;
  return (
    // biome-ignore lint/a11y/useFocusableInteractive: a progressbar is a live status, not a control.
    <span
      className={`mp-bar${known ? "" : " sweep"}`}
      role="progressbar"
      aria-label={`Downloading ${name}`}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={known ? Math.floor(percent) : undefined}
    >
      <span className="mp-bar-fill" style={known ? { width: `${percent}%` } : undefined} />
    </span>
  );
}

function RegionRow({
  r,
  progress,
  busy,
  onRefresh,
  onRemove,
}: {
  r: MapRegion;
  progress: MapPlacesProgress | null;
  busy: boolean;
  onRefresh: () => void;
  onRemove: () => void;
}): ReactNode {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 4000);
    return () => clearTimeout(t);
  }, [armed]);
  const loading = r.status === "loading";
  return (
    <li className="mp-row">
      <span className="mp-main">
        <span className="mp-name">{r.name}</span>
        <span className={`settings-meta${r.status === "failed" ? " settings-error" : ""}`}>
          {regionMeta(r, loading ? progress : null)}
        </span>
        {loading && <ProgressBar name={r.name} percent={progress?.percent ?? null} />}
      </span>
      {!loading && (
        <span className="mp-acts">
          <button type="button" className="plan-mini" disabled={busy} onClick={onRefresh}>
            Refresh
          </button>
          <button
            type="button"
            className={`plan-mini mp-remove${armed ? " armed" : ""}`}
            onClick={() => (armed ? onRemove() : setArmed(true))}
          >
            {armed ? "Tap to remove" : "Remove"}
          </button>
        </span>
      )}
    </li>
  );
}

export function MapPlacesLines({ m }: { m: MapPlacesState }): ReactNode {
  const { data } = m;
  const onBox = new Set(data?.regions.map((r) => r.code));
  const left = data?.states.filter((s) => !onBox.has(s.code)) ?? [];
  const [pick, setPick] = useState("");
  const chosen = left.some((s) => s.code === pick) ? pick : (left[0]?.code ?? "");
  const busy = Boolean(data?.busy);
  const progress = data?.progress ?? null;
  // Flush in the category like any block that is no setting of its own, padded like its lines.
  return (
    <div className="sl-nest-block mp-block">
      <SettingHint>
        Shops, restaurants and addresses kept on the box, so Brain can say where you stopped without
        asking anyone. From Overture Maps, open data under CDLA Permissive 2.0; a big state is a few
        minutes and a few hundred MB.
      </SettingHint>
      {data && data.regions.length > 0 && (
        <ul className="mp-list" aria-label="States on the box">
          {data.regions.map((r) => (
            <RegionRow
              key={r.code}
              r={r}
              progress={r.code === data.busy ? progress : null}
              busy={busy}
              onRefresh={() => m.download(r.code)}
              onRemove={() => m.remove(r.code)}
            />
          ))}
        </ul>
      )}
      {data && left.length > 0 && (
        <div className="mp-pick">
          <select
            aria-label="State to download"
            value={chosen}
            onChange={(e) => setPick(e.currentTarget.value)}
          >
            {left.map((s) => (
              <option key={s.code} value={s.code}>
                {s.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="plan-mini"
            disabled={busy || !chosen}
            onClick={() => m.download(chosen)}
          >
            Download
          </button>
        </div>
      )}
      {m.error && (
        <p className="settings-meta settings-error" role="alert">
          {m.error}
        </p>
      )}
    </div>
  );
}
