// Gufo's starting prompts on the SSD: the Context sheet's Disk cache tab, and the one-line
// summary under Ops → Engine's Chat checkpoints. Mock: project files gufo-disk-cache/mock.png
// (2026-12-30). Gufo's listing names no prompt, so the server names each checkpoint by the
// keeper's prime that wrote it (`llm/gufo_disk.py`).

import { useEffect, useState } from "react";
import { type DiskPrompt, type PromptDisk, api } from "../api/client";

// The Context sheet's own formats, kept here so the sheet can import this file.
function fmtGb(bytes: number): string {
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}

function fmtSpan(minutes: number): string {
  const m = Math.max(0, Math.floor(minutes));
  if (m < 60) return `${Math.max(m, 1)} min`;
  const h = Math.floor(m / 60);
  return h < 24 ? `${h} h` : `${Math.floor(h / 24)} d`;
}

const WHY_NONE: Record<Exclude<PromptDisk["status"], "ok">, string> = {
  no_disk_tier: "This model saves nothing to the SSD.",
  not_loaded: "Gufo lists its SSD only while the model is loaded.",
  unreadable: "Gufo didn't answer with its SSD listing just now.",
};

/** One read of `modelId`'s SSD view, or null while it loads; `failed` when the box didn't
 * answer. Injected `load` in tests. */
export function usePromptDisk(
  modelId: string | null | undefined,
  load: (id: string) => Promise<PromptDisk> = api.promptDisk,
): { disk: PromptDisk | null; failed: boolean } {
  const [disk, setDisk] = useState<PromptDisk | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    // Another model's figures must not stand in for this one's while it reads.
    setDisk(null);
    setFailed(false);
    if (!modelId) return;
    let stale = false;
    load(modelId)
      .then((d) => {
        if (!stale) setDisk(d);
      })
      .catch(() => {
        if (!stale) setFailed(true);
      });
    return () => {
      stale = true;
    };
  }, [modelId, load]);
  return { disk, failed };
}

/** A persona's agent id reads as its name; jerv's own stay lower case. */
function promptName(name: string): string {
  return name.startsWith("jerv") ? name : name.charAt(0).toUpperCase() + name.slice(1);
}

function fmtTokensK(n: number): string {
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 100_000 ? 0 : 1)}k` : String(n);
}

function fmtWhen(at: number, now: number): string {
  const minutes = (now - at) / 60;
  if (minutes < 1) return "just now";
  if (minutes < 60 * 24) return `${fmtSpan(minutes)} ago`;
  return new Date(at * 1000).toLocaleDateString(undefined, {
    weekday: "short",
    hour: "numeric",
    minute: "2-digit",
  });
}

function PromptRow({ p, now }: { p: DiskPrompt; now: number }) {
  const meta = [
    `${fmtTokensK(p.tokens)} tokens`,
    p.saved_at != null && `saved ${fmtWhen(p.saved_at, now)}`,
    p.used_at != null ? `used ${fmtWhen(p.used_at, now)}` : !p.current && "not used since",
  ].filter(Boolean);
  return (
    <li className="ctxs-row">
      <div className="ctxs-line">
        <span className={`ctxs-name ctxs-title${p.current ? "" : " ctxs-dim"}`}>
          {p.current ? promptName(p.name) : `${promptName(p.name)}, an earlier prompt`}
        </span>
        <span className="ctxs-figure">{fmtGb(p.bytes)}</span>
      </div>
      <div className="ctxs-sub">{meta.join(" · ")}</div>
    </li>
  );
}

function WritesChart({ writes }: { writes: PromptDisk["writes"] }) {
  const most = Math.max(...writes.map((w) => w.bytes), 1);
  const today = writes.at(-1)?.bytes ?? 0;
  const week = writes.reduce((a, w) => a + w.bytes, 0) / Math.max(writes.length, 1);
  const label = (iso: string, i: number) =>
    i === writes.length - 1
      ? "Today"
      : new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { weekday: "short" });
  return (
    <>
      <h3 className="ctxs-head">Written to the SSD</h3>
      <div className="ctxs-total">
        <span className="ctxs-total-value ctxs-total-small">{fmtGb(today)}</span>
        <span className="ctxs-sub">today · {fmtGb(week)} a day over the last week</span>
      </div>
      <div
        className="pdisk-week"
        role="img"
        aria-label={writes.map((w, i) => `${label(w.day, i)} ${fmtGb(w.bytes)}`).join(", ")}
      >
        {writes.map((w) => (
          <i key={w.day} style={{ height: `${Math.max(3, (w.bytes / most) * 100)}%` }} />
        ))}
      </div>
      <div className="pdisk-days" aria-hidden="true">
        {writes.map((w, i) => (
          <span key={w.day}>{label(w.day, i)}</span>
        ))}
      </div>
    </>
  );
}

/** The Context sheet's Disk cache tab. */
export function PromptDiskTab({
  disk,
  failed,
  now = Date.now() / 1000,
}: {
  disk: PromptDisk | null;
  failed: boolean;
  now?: number;
}) {
  if (!disk) {
    return <p className="ctxs-empty">{failed ? "The box didn't answer." : "Reading the SSD…"}</p>;
  }
  const budget = Math.max(disk.budget_bytes, disk.held_bytes, 1);
  const current = disk.prompts.reduce((a, p) => a + p.bytes, 0);
  const older = disk.held_bytes - current;
  const count = disk.prompts.length + disk.older.length + disk.other_count;
  return (
    <>
      {disk.status === "ok" ? (
        <>
          <div className="ctxs-total">
            <span className="ctxs-total-value">
              {fmtGb(Math.min(disk.held_bytes, disk.budget_bytes || disk.held_bytes))}
            </span>
            <span className="ctxs-sub">
              of the {fmtGb(disk.budget_bytes).replace(".0 ", " ")} SSD budget · {count} saved
            </span>
          </div>
          <div className="ctxs-poolbar" aria-hidden="true">
            <span className="ctxs-seg-mine" style={{ width: `${(current / budget) * 100}%` }} />
            <span
              className="ctxs-seg-other"
              style={{ width: `${(Math.max(older, 0) / budget) * 100}%` }}
            />
          </div>
          <div className="ctxs-legend">
            <span>
              <i className="ctxs-key ctxs-key-mine" /> Current prompts {fmtGb(current)}
            </span>
            <span>
              <i className="ctxs-key ctxs-key-other" /> Older versions {fmtGb(Math.max(older, 0))}
            </span>
          </div>
        </>
      ) : (
        <p className="ctxs-sub">{WHY_NONE[disk.status]}</p>
      )}
      <p className="ctxs-sub pdisk-about">
        Only the prompts that start a chat, a sub-agent or a task are saved here: the system prompt
        with its tools, never the turns after it, and only once two conversations have started with
        it. Each is written once. RAM is checked first, then the SSD, and every file is checksummed
        before it is used. When it is full, the least recently used goes first. A part two versions
        share counts in both, so the sizes can add up past what is on the SSD.
      </p>
      {disk.writes.length > 0 && <WritesChart writes={disk.writes} />}
      {disk.status === "ok" && (
        <>
          <h3 className="ctxs-head">Current prompts · {disk.prompts.length}</h3>
          {disk.prompts.length === 0 ? (
            <p className="ctxs-sub">None named yet. They are named as the box warms them up.</p>
          ) : (
            <ul className="ctxs-list" aria-label="Current prompts">
              {disk.prompts.map((p) => (
                <PromptRow key={`${p.name}-${p.tokens}`} p={p} now={now} />
              ))}
            </ul>
          )}
          {disk.older.length + disk.other_count > 0 && (
            <>
              <h3 className="ctxs-head">Older versions · {disk.older.length + disk.other_count}</h3>
              <ul className="ctxs-list" aria-label="Older versions">
                {disk.older.map((p) => (
                  <PromptRow key={`${p.name}-${p.tokens}`} p={p} now={now} />
                ))}
                {disk.other_count > 0 && (
                  <li className="ctxs-row">
                    <div className="ctxs-line">
                      <span className="ctxs-name ctxs-dim">
                        {disk.older.length
                          ? `${disk.other_count} more`
                          : `${disk.other_count} unnamed`}
                      </span>
                      <span className="ctxs-figure">{fmtGb(disk.other_bytes)}</span>
                    </div>
                  </li>
                )}
              </ul>
            </>
          )}
        </>
      )}
    </>
  );
}

/** Ops → Engine's line under Chat checkpoints: the SSD budget and today's writes. */
export function PromptDiskLine({ disk }: { disk: PromptDisk | null }) {
  if (!disk || disk.status === "no_disk_tier") return null;
  const today = disk.writes.at(-1)?.bytes ?? 0;
  const week = disk.writes.reduce((a, w) => a + w.bytes, 0) / Math.max(disk.writes.length, 1);
  const budget = Math.max(disk.budget_bytes, 1);
  return (
    <div className="eng-ssd">
      <div className="eng-ssd-line">
        <span className="fmodel-pl">Starting prompts on the SSD</span>
        <span>
          {disk.status === "ok"
            ? `${fmtGb(disk.held_bytes)} of ${fmtGb(disk.budget_bytes).replace(".0 ", " ")}`
            : `${fmtGb(disk.budget_bytes).replace(".0 ", " ")} budget`}
        </span>
      </div>
      {disk.status === "ok" && (
        <div className="eng-mbar" aria-hidden="true">
          <i style={{ width: `${Math.min(100, (disk.held_bytes / budget) * 100)}%` }} />
        </div>
      )}
      <small>
        jerv's and each persona's prompt and tools, saved so a new chat starts in about 2 s instead
        of re-reading them. Never your chat turns. {fmtGb(today)} written today, {fmtGb(week)} a day
        this week. Details in a chat's Context sheet.
      </small>
    </div>
  );
}
