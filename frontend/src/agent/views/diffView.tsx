// The `diff` step view: one file a Coder session's agent changed (CODER_SESSIONS_PLAN §7),
// shown inside the "Edited a file" step that made it. Binding mock
// docs/mocks/coder-session/a-own-screen.html (the open diff under *Edited 2 files*).
//
// The payload is sandbox-written text the api has already cut to its changed hunks
// (`acp_translate.diff_payload`): `path`, a unified `diff`, `added`/`removed`, `truncated`,
// or `too_large` with a `note` when it was never diffed. It renders in the code-block frame
// (`md-pre`) as plain text with line marks only: it is never highlighted, because a grammar
// run line by line mis-colors anything spanning lines, and React text is the only path from
// the diff to the DOM.

import { type ReactNode, useMemo, useState } from "react";
import type { ViewProps } from "./registry";

export type DiffLineKind = "add" | "del" | "ctx" | "hunk" | "meta";

export interface DiffLine {
  kind: DiffLineKind;
  /** The line's number on the side it belongs to (new for added and context lines, old for
   * removed ones); absent for hunk headers and meta lines. */
  no?: number;
  text: string;
}

const HUNK = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

/** A unified diff as display lines, numbered from its hunk headers. The `---`/`+++` file
 * header is dropped (the view's own header names the file). */
export function parseUnifiedDiff(diff: string): DiffLine[] {
  const out: DiffLine[] = [];
  let oldNo = 0;
  let newNo = 0;
  let inHunk = false;
  for (const raw of diff.split("\n")) {
    const line = raw.replace(/\r$/, "");
    const hunk = HUNK.exec(line);
    if (hunk) {
      oldNo = Number(hunk[1]);
      newNo = Number(hunk[2]);
      inHunk = true;
      out.push({ kind: "hunk", text: line });
      continue;
    }
    if (!inHunk) continue;
    if (line.startsWith("+")) out.push({ kind: "add", no: newNo++, text: line.slice(1) });
    else if (line.startsWith("-")) out.push({ kind: "del", no: oldNo++, text: line.slice(1) });
    else if (line.startsWith(" ")) {
      out.push({ kind: "ctx", no: newNo, text: line.slice(1) });
      oldNo++;
      newNo++;
    } else if (line.startsWith("\\")) out.push({ kind: "meta", text: line });
  }
  return out;
}

// Past this many lines the rest waits behind a tap: a 256 KiB diff is thousands of rows,
// and the step is read on a phone inside a scrolling transcript.
const SHOWN_LINES = 400;

const SIGN: Record<DiffLineKind, string> = { add: "+", del: "-", ctx: "", hunk: "", meta: "" };

function num(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

export function DiffView({ data }: ViewProps): ReactNode {
  const path = typeof data.path === "string" ? data.path : "";
  const diff = typeof data.diff === "string" ? data.diff : "";
  const tooLarge = data.too_large === true;
  const note = typeof data.note === "string" ? data.note : "too large to show";
  const lines = useMemo(() => parseUnifiedDiff(diff), [diff]);
  const [all, setAll] = useState(false);
  const shown = all ? lines : lines.slice(0, SHOWN_LINES);
  return (
    <div className="cdiff">
      <div className="cdiff-head">
        <span className="cdiff-path" title={path}>
          {path}
        </span>
        {!tooLarge && (
          <span className="cdiff-cnt">
            <span className="cdiff-add">+{num(data.added)}</span>{" "}
            <span className="cdiff-del">−{num(data.removed)}</span>
          </span>
        )}
      </div>
      {tooLarge ? (
        <p className="cdiff-note">{note}</p>
      ) : (
        <pre className="md-pre cdiff-body">
          <code>
            {shown.map((ln, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: a diff's lines never reorder
              <span key={i} className={`cdiff-ln ${ln.kind}`}>
                {ln.no !== undefined && (
                  <>
                    <span className="cdiff-no" aria-hidden="true">
                      {ln.no}
                    </span>
                    <span className="cdiff-sign" aria-hidden="true">
                      {SIGN[ln.kind]}
                    </span>
                  </>
                )}
                <span className="cdiff-tx">{ln.text}</span>
              </span>
            ))}
          </code>
        </pre>
      )}
      {!all && lines.length > SHOWN_LINES && (
        <button type="button" className="cdiff-more" onClick={() => setAll(true)}>
          Show all {lines.length} lines
        </button>
      )}
      {data.truncated === true && <p className="cdiff-note">The rest of this diff was cut.</p>}
    </div>
  );
}
