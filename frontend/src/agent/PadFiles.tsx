// The chat's pad in the Artifacts panel (owner 2026-12-17: "have them visible in artifacts ...
// if code, show syntax highlighting", then "revisions control too"). The pad is the text files
// jerv keeps and edits in place (backend agent/padtools.py): a video page, a document, a
// script. They live in the database, not the transcript, so the panel reads them from the
// pad routes, again whenever the chat moves on. A file opens as a numbered listing colored by
// its extension, with its kept versions: pick one to read it, see what changed from the one
// before, restore it (a restore is a new version, so nothing is lost), or delete the file.
//
// The desk (docs/archive/BUILDER_AGENTS_PLAN.md B1) is the part of the pad jerv's helpers reach:
// files named `desk/<name>`, each saved by jerv or by one helper. They list under their own
// heading with who saved each, and the crew's desk row opens the same files in a sheet.
//
// SAFETY: the text is the model's, so it reaches the DOM only as text, through the same
// hast-to-React walk the chat's code blocks use (`codeBlock.tsx`), never innerHTML.

import { type ReactNode, useEffect, useMemo, useState } from "react";
import { type PadFile, type PadText, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { FileIcon } from "../components/icons";
import { useHighlighted } from "./codeBlock";
import { type FenceLang, fenceLang } from "./codeLang";

/** The grammar a file's extension names, or plain text for one we don't color. */
export function padLang(name: string): FenceLang {
  const dot = name.lastIndexOf(".");
  if (dot <= 0) return "text";
  return fenceLang(`\`\`\`${name.slice(dot + 1)}`);
}

// What the desk holds (backend models/pad.py DESK_MAX_FILES).
const DESK_FILES = 16;

function fmtSize(bytes: number): string {
  return bytes < 1000 ? `${bytes} B` : `${(bytes / 1000).toFixed(1)} KB`;
}

/** The chat's pad files, read when the panel shows and again as the chat grows (`stamp`). */
export function usePadFiles(
  sessionId: string | undefined,
  shown: boolean,
  stamp: number,
): [PadFile[], () => void] {
  const [files, setFiles] = useState<PadFile[]>([]);
  const [tick, setTick] = useState(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: stamp and tick are re-read triggers
  useEffect(() => {
    if (!sessionId || !shown) return;
    let live = true;
    api.listPad(sessionId).then(
      (got) => {
        if (live) setFiles(got);
      },
      // A chat with no pad (or a box without the route yet) simply shows none.
      () => {
        if (live) setFiles([]);
      },
    );
    return () => {
      live = false;
    };
  }, [sessionId, shown, stamp, tick]);
  return [files, () => setTick((t) => t + 1)];
}

export const DESK = "desk/";

export function isDesk(name: string): boolean {
  return name.startsWith(DESK);
}

/** Who saved a desk file, in words: a helper by its label when this turn's crew names it. */
export function savedBy(author: string | undefined, labels?: ReadonlyMap<string, string>): string {
  if (!author || author === "jerv") return "shared by jerv";
  if (author === "owner") return "by you";
  const [kind, child] = author.split(":", 2);
  if ((kind === "helper" || kind === "builder" || kind === "reviewer") && child) {
    const label = labels?.get(child);
    return label ? `by ${label}` : `by a ${kind}`;
  }
  return `by ${author}`;
}

function PadRows({
  files,
  onOpen,
  labels,
}: {
  files: readonly PadFile[];
  onOpen: (name: string) => void;
  labels?: ReadonlyMap<string, string> | undefined;
}): ReactNode {
  return (
    <ul className="art-pad-list">
      {files.map((f) => (
        <li key={f.name}>
          <button type="button" className="art-pad-row" onClick={() => onOpen(f.name)}>
            <span className="art-pad-ic" aria-hidden="true">
              <FileIcon size={16} />
            </span>
            <span className="art-pad-name">
              {isDesk(f.name) ? f.name.slice(DESK.length) : f.name}
            </span>
            <span className="art-pad-meta">
              {isDesk(f.name) && `${savedBy(f.author, labels)} · `}
              {f.lines} lines · {fmtSize(f.size)} · v{f.version}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** The pad's files, one row each, above the shelf; the desk's under their own heading. */
export function PadShelf({
  files,
  onOpen,
}: {
  files: readonly PadFile[];
  onOpen: (name: string) => void;
}): ReactNode {
  if (files.length === 0) return null;
  const own = files.filter((f) => !isDesk(f.name));
  const desk = files.filter((f) => isDesk(f.name));
  return (
    <>
      {own.length > 0 && (
        <div className="art-pad">
          <div className="art-plan-work-head">Pad · {own.length}</div>
          <PadRows files={own} onOpen={onOpen} />
        </div>
      )}
      {desk.length > 0 && (
        <div className="art-pad">
          <div className="art-plan-work-head">Desk · {desk.length}</div>
          <PadRows files={desk} onOpen={onOpen} />
        </div>
      )}
    </>
  );
}

/** The desk in a sheet, from the crew's desk row: every file the crew passes around, who
 * saved it, its size and version; a tap reads one, with its versions. `initial` opens on
 * one file (the row's newest), **‹ Desk** still returning to the list. */
export function DeskSheet({
  sessionId,
  files,
  labels,
  stamp = 0,
  initial = null,
  onChanged,
  onClose,
}: {
  sessionId: string;
  files: readonly PadFile[];
  labels?: ReadonlyMap<string, string> | undefined;
  stamp?: number;
  initial?: string | null;
  onChanged?: (() => void) | undefined;
  onClose: () => void;
}): ReactNode {
  const [open, setOpen] = useState<string | null>(initial);
  const desk = files.filter((f) => isDesk(f.name));
  const total = desk.reduce((n, f) => n + f.size, 0);
  return (
    <Sheet title={open ? open.slice(DESK.length) : "Desk"} onClose={onClose}>
      {open ? (
        <>
          <button type="button" className="art-find-keep desk-back" onClick={() => setOpen(null)}>
            ‹ Desk
          </button>
          <PadFileView
            sessionId={sessionId}
            name={open}
            stamp={stamp}
            onChanged={onChanged}
            onDeleted={() => {
              setOpen(null);
              onChanged?.();
            }}
          />
        </>
      ) : (
        <div className="desk-sheet">
          <div className="desk-sum">
            {desk.length} of {DESK_FILES} files · {fmtSize(total)}
          </div>
          {desk.length === 0 ? (
            <div className="panel-empty">Nothing on the desk yet.</div>
          ) : (
            <PadRows files={desk} onOpen={setOpen} labels={labels} />
          )}
          <p className="desk-foot">
            One writer per file: the others read it, and ask its owner to change it. jerv can change
            or hand over any file. The desk stays with the chat for later turns.
          </p>
        </div>
      )}
    </Sheet>
  );
}

/** A listing with a line-number gutter, colored as `lang`. */
export function Listing({ code, lang }: { code: string; lang: FenceLang }): ReactNode {
  const body = useHighlighted(code, lang, true);
  const count = code === "" ? 0 : code.replace(/\n$/, "").split("\n").length;
  const numbers = useMemo(
    () => Array.from({ length: count }, (_, i) => String(i + 1)).join("\n"),
    [count],
  );
  return (
    <pre className="md-pre md-pre-numbered art-pad-code">
      <span className="md-gutter" aria-hidden="true">
        {numbers}
      </span>
      <code>{body}</code>
    </pre>
  );
}

/** One pad file: its text (or a version's, or a version's changes) and its versions. */
export function PadFileView({
  sessionId,
  name,
  stamp = 0,
  onChanged,
  onDeleted,
}: {
  sessionId: string;
  name: string;
  /** Changes as the chat moves on, so a file the agent edits while open is read again. */
  stamp?: number;
  /** A restore made a new version: the shelf's rows re-read. */
  onChanged?: (() => void) | undefined;
  /** The file is gone: the panel goes back to the shelf. */
  onDeleted?: (() => void) | undefined;
}): ReactNode {
  const [versions, setVersions] = useState<PadFile[]>([]);
  // null: the file as it stands.
  const [version, setVersion] = useState<number | null>(null);
  const [changes, setChanges] = useState(false);
  const [text, setText] = useState<PadText | null>(null);
  const [error, setError] = useState("");
  const [tick, setTick] = useState(0);
  const [copied, setCopied] = useState(false);
  // Delete takes two taps: the first arms it, so a stray tap never loses a file.
  const [armed, setArmed] = useState(false);

  // biome-ignore lint/correctness/useExhaustiveDependencies: tick and stamp are re-read triggers
  useEffect(() => {
    let live = true;
    api.padVersions(sessionId, name).then(
      (got) => {
        if (live) setVersions(got);
      },
      () => {
        if (live) setVersions([]);
      },
    );
    return () => {
      live = false;
    };
  }, [sessionId, name, tick, stamp]);

  const newest = versions[0]?.version ?? null;
  const shown = version ?? newest;
  // The version before the one shown, among those kept: what "Changes" compares against.
  const before = versions.find((v) => shown !== null && v.version < shown)?.version ?? null;

  // What "Changes" compares against, or none: with no earlier version there is nothing to
  // diff, so the toggle reads as off rather than stuck on.
  const diff = changes && before !== null ? before : undefined;

  // biome-ignore lint/correctness/useExhaustiveDependencies: tick and stamp are re-read triggers
  useEffect(() => {
    let live = true;
    setError("");
    api.readPad(sessionId, name, version ?? undefined, diff).then(
      (got) => {
        if (live) setText(got);
      },
      () => {
        if (live) setError("This file could not be read.");
      },
    );
    return () => {
      live = false;
    };
  }, [sessionId, name, version, diff, tick, stamp]);

  const restore = () => {
    if (version === null) return;
    api.restorePad(sessionId, name, version).then(
      () => {
        setVersion(null);
        setChanges(false);
        setTick((t) => t + 1);
        onChanged?.();
      },
      () => setError("The version could not be restored."),
    );
  };

  const remove = () => {
    if (!armed) {
      setArmed(true);
      return;
    }
    setArmed(false);
    api.deletePad(sessionId, name).then(
      () => onDeleted?.(),
      () => setError("The file could not be deleted."),
    );
  };

  const copy = () => {
    if (!text || text.diff_from) return;
    navigator.clipboard?.writeText(text.content).then(
      () => {
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      },
      () => undefined,
    );
  };

  const showingDiff = Boolean(text?.diff_from);
  return (
    <div className="art-pad-view">
      <div className="art-pad-bar">
        <select
          className="art-pad-version"
          aria-label="Version"
          value={version ?? ""}
          onChange={(e) => {
            setVersion(e.target.value === "" ? null : Number(e.target.value));
          }}
        >
          <option value="">Current{newest !== null ? ` (v${newest})` : ""}</option>
          {versions.slice(1).map((v) => (
            <option key={v.version} value={v.version}>
              v{v.version} · {v.note || `${v.lines} lines`} ·{" "}
              {new Date(v.updated_at).toLocaleString()}
            </option>
          ))}
        </select>
        <button
          type="button"
          className={`art-find-keep${diff !== undefined ? " on" : ""}`}
          aria-pressed={diff !== undefined}
          disabled={before === null}
          onClick={() => setChanges((c) => !c)}
        >
          Changes
        </button>
        {!showingDiff && (
          <button type="button" className="art-find-keep" onClick={copy}>
            {copied ? "Copied" : "Copy"}
          </button>
        )}
        {version !== null && version !== newest && (
          <button type="button" className="art-find-keep" onClick={restore}>
            Restore v{version}
          </button>
        )}
        <button
          type="button"
          className="art-find-keep"
          onClick={remove}
          onBlur={() => setArmed(false)}
        >
          {armed ? "Delete file?" : "Delete"}
        </button>
      </div>
      {error && <div className="panel-empty">{error}</div>}
      {!error && text && showingDiff && text.content === "" && (
        <div className="panel-empty">No changes from v{text.diff_from}.</div>
      )}
      {!error && text && !(showingDiff && text.content === "") && (
        <Listing code={text.content} lang={showingDiff ? "diff" : padLang(name)} />
      )}
    </div>
  );
}
