// The card Dave shows when saving a widget to the box's library (docs/plans/WIDGETS_PLAN.md
// "Widget library"; mock docs/mocks/widgets/library.html, "Saving one"). Nothing is saved until
// the owner taps Save: he may change the name, the description and the topic first, and the card
// lists exactly what goes with the copy (its code, the hosts it fetches, its files by name and
// size) and what never does (the pad, his control settings). The Save is bound to the widget as
// the card showed it (`digest`): a widget changed since makes it a 409.

import { type ReactNode, useEffect, useState } from "react";
import { ApiError, api, generatedImageSmallUrl } from "../api/client";
import { AlertTriangleIcon, CheckIcon, LayersIcon } from "../components/icons";
import { fileSize } from "./WidgetLibrary";
import type { ViewProps } from "./views/registry";

interface Goes {
  codeBytes: number;
  sources: { name: string; host: string }[];
  files: { name: string; filename: string; size: number }[];
  pad: boolean;
  padFiles: string[];
  /** The pad files the code opens by name: they go with the copy. */
  padGoes: { name: string; size: number }[];
  inputs: number;
  buttons: number;
  alert: boolean;
  /** Its helper's result file and cited hosts: the result goes, the helper stays. */
  research: { name: string; hosts: string[] } | null;
}

interface SaveData {
  widgetId: string;
  imageId: string | null;
  title: string;
  description: string;
  topic: string;
  digest: string;
  goes: Goes;
  existing: { id: string; title: string } | null;
}

function str(v: unknown): string {
  return typeof v === "string" ? v : "";
}

function num(v: unknown): number {
  return typeof v === "number" && Number.isFinite(v) ? v : 0;
}

function list<T>(v: unknown, pick: (row: Record<string, unknown>) => T): T[] {
  return Array.isArray(v)
    ? v.flatMap((r) => (r && typeof r === "object" ? [pick(r as Record<string, unknown>)] : []))
    : [];
}

function strings(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
}

export function parseSave(data: Record<string, unknown>): SaveData | null {
  const widgetId = str(data.widget_id);
  const digest = str(data.digest);
  if (!widgetId || !digest) return null;
  const g = (data.goes && typeof data.goes === "object" ? data.goes : {}) as Record<
    string,
    unknown
  >;
  const existing = data.existing as { id?: unknown; title?: unknown } | null | undefined;
  return {
    widgetId,
    imageId: str(data.image_id) || null,
    title: str(data.title),
    description: str(data.description),
    topic: str(data.topic),
    digest,
    goes: {
      codeBytes: num(g.code_bytes),
      sources: list(g.sources, (r) => ({ name: str(r.name), host: str(r.host) })),
      files: list(g.files, (r) => ({
        name: str(r.name),
        filename: str(r.filename),
        size: num(r.size),
      })),
      pad: g.pad === true,
      padFiles: Array.isArray(g.pad_files) ? g.pad_files.filter((x) => typeof x === "string") : [],
      padGoes: list(g.pad_goes, (r) => ({ name: str(r.name), size: num(r.size) })),
      inputs: num(g.inputs),
      buttons: num(g.buttons),
      alert: g.alert === true,
      research:
        g.research && typeof g.research === "object"
          ? {
              name: str((g.research as Record<string, unknown>).name),
              hosts: strings((g.research as Record<string, unknown>).hosts),
            }
          : null,
    },
    existing:
      existing && typeof existing.id === "string"
        ? { id: existing.id, title: str(existing.title) }
        : null,
  };
}

function Ok({ children, note }: { children: ReactNode; note?: string }): ReactNode {
  return (
    <li className="wl-pk">
      <CheckIcon size={14} />
      <span>{children}</span>
      {note ? <i>{note}</i> : null}
    </li>
  );
}

function controlsLine(g: Goes): string {
  const parts = [];
  if (g.inputs) parts.push(`${g.inputs} input${g.inputs === 1 ? "" : "s"}`);
  if (g.buttons) parts.push(`${g.buttons} button${g.buttons === 1 ? "" : "s"}`);
  return parts.length ? `Controls: ${parts.join(", ")}` : "Controls: none";
}

type Standing = "open" | "saved" | "dismissed";

/** jerv's `widget_library_save` card. */
export function WidgetLibrarySaveCard({ data }: ViewProps): ReactNode {
  const card = parseSave(data);
  const [title, setTitle] = useState(card?.title ?? "");
  const [description, setDescription] = useState(card?.description ?? "");
  const [topic, setTopic] = useState(card?.topic ?? "");
  const [taken, setTaken] = useState(card?.existing ?? null);
  const [standing, setStanding] = useState<Standing>("open");
  const [savedAs, setSavedAs] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const wid = card?.widgetId;
  const digest = card?.digest;

  useEffect(() => {
    if (!wid || !digest) return;
    let live = true;
    // A card reopened after its Save reads as saved, if the copy is of the widget it showed.
    api.librarySavedFrom(wid).then(
      (got) => {
        if (live && got.item && got.digest === digest) {
          setSavedAs(got.item.title);
          setStanding("saved");
        }
      },
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [wid, digest]);

  if (!card) return null;
  if (standing === "saved")
    return (
      <div className="pc-receipt ft-receipt">
        <span className="pc-receipt-txt">
          <b>Saved to the library</b> · {savedAs || title}. Ask Dave in any chat to add it.
        </span>
      </div>
    );
  if (standing === "dismissed")
    return (
      <div className="pc-receipt ft-receipt">
        <span className="pc-receipt-txt">
          <b>Not saved</b> · {title || card.title} stays in this chat only
        </span>
      </div>
    );

  async function save(replace: boolean): Promise<void> {
    if (!card || busy) return;
    if (!title.trim()) {
      setError("Give it a name.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const got = await api.saveToLibrary({
        widget_id: card.widgetId,
        digest: card.digest,
        title,
        description,
        topic,
        replace_id: replace && taken ? taken.id : null,
        image_id: card.imageId,
      });
      if (got.item) {
        setSavedAs(got.item.title);
        setStanding("saved");
      } else if (got.taken) {
        setTaken(got.taken);
        setError(`The library already has “${got.taken.title}”. Replace it, or pick another name.`);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.");
    }
    setBusy(false);
  }

  const g = card.goes;
  return (
    <div className="plan-card wl-save">
      <div className="wl-save-h">
        <LayersIcon size={16} />
        <b>Save to the widget library</b>
      </div>
      {card.imageId && (
        <div className="wl-pic">
          <img src={generatedImageSmallUrl(card.imageId, 1280)} alt="" />
        </div>
      )}
      <label className="wl-fl">
        Name
        <input
          value={title}
          maxLength={60}
          onChange={(e) => {
            setTitle(e.target.value);
            // A new name is a new item: the one it clashed with is no longer what Replace
            // would write over, and the server says again if this name is taken too.
            if (taken) {
              setTaken(null);
              setError("");
            }
          }}
        />
      </label>
      <label className="wl-fl">
        Description
        <textarea
          value={description}
          maxLength={200}
          onChange={(e) => setDescription(e.target.value)}
        />
      </label>
      <label className="wl-fl">
        Topic
        <input value={topic} maxLength={16} onChange={(e) => setTopic(e.target.value)} />
      </label>
      <p className="wl-gname">What goes with it</p>
      <ul className="wl-pks" aria-label="What goes with it">
        <Ok note={fileSize(g.codeBytes)}>Its code</Ok>
        {g.sources.length === 0 ? (
          <Ok>Fetches nothing; it only computes</Ok>
        ) : (
          [...new Set(g.sources.map((s) => s.host))].map((host) => (
            <Ok key={host} note="allowed already">
              Fetches {host}
            </Ok>
          ))
        )}
        {g.files.map((f) => (
          <Ok key={f.name} note={fileSize(f.size)}>
            {f.filename || f.name}
          </Ok>
        ))}
        {g.padGoes.map((f) => (
          <Ok key={`pad:${f.name}`} note={`from the pad · ${fileSize(f.size)}`}>
            {f.name}
          </Ok>
        ))}
        {g.pad && (g.padFiles.length > 0 || g.padGoes.length === 0) && (
          <li className="wl-pk warn">
            <AlertTriangleIcon size={14} />
            <span>
              {g.padFiles.length
                ? `${g.padGoes.length ? "The rest of its pad" : "Its pad"} holds ${g.padFiles.join(", ")}`
                : "It reads this chat’s pad"}
            </span>
            <i>left out</i>
          </li>
        )}
        <Ok note="defaults, not your settings">{controlsLine(g)}</Ok>
        {g.alert && <Ok>A watch’s push words</Ok>}
        {g.research && (
          <Ok note="kept current; the helper stays here">
            {`Its helper’s newest result (${g.research.name})`}
          </Ok>
        )}
      </ul>
      {g.pad && (
        <p className="wl-fn">
          {g.padGoes.length
            ? "The pad files its code opens go with it, into the pad of each chat it’s added to. Anything else it relied on in the pad may need edits once added."
            : "The library copy reads no pad, so a widget that relies on it may need edits once added."}
        </p>
      )}
      <p className="wl-fn">A copy goes in the library. This chat keeps its own widget and watch.</p>
      {taken && (
        <p className="wl-fn wl-taken">
          The library already has “{taken.title}”. Replace it, or change the name to save a new one.
        </p>
      )}
      <div className="wl-acts">
        {taken ? (
          <>
            <button
              type="button"
              className="wl-btn go"
              disabled={busy}
              onClick={() => void save(true)}
            >
              Replace it
            </button>
            <button
              type="button"
              className="wl-btn"
              disabled={busy}
              onClick={() => void save(false)}
            >
              Save as new
            </button>
          </>
        ) : (
          <button
            type="button"
            className="wl-btn go"
            disabled={busy}
            onClick={() => void save(false)}
          >
            Save to library
          </button>
        )}
        <button
          type="button"
          className="wl-btn"
          disabled={busy}
          onClick={() => setStanding("dismissed")}
        >
          Not now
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
