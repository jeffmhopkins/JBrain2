/**
 * A standing task's Attachments (docs/plans/TASK_ATTACHMENTS_PLAN.md, binding mock
 * docs/mocks/task-attachments/): the files every run gets, read only. One flow behind the Edit
 * task page's *Attachments* row: the list (mock B), the picker (mock C) and one attachment's
 * sheet (mock D), shown one Sheet at a time.
 *
 * Each file is a copy, fixed when it is added: the box copies it out of the chat it came from,
 * so the owner changes one by replacing it. A run sees each by name only unless the owner
 * marks a text file *Read at start*.
 */

import { useEffect, useRef, useState } from "react";
import type { AgentSession } from "../agent/types";
import {
  type AttachableGroup,
  type AttachableItem,
  type TaskAttachment,
  api,
  taskAttachmentFileUrl,
} from "../api/client";
import { Sheet } from "../components/Sheet";
import {
  CheckIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ExternalLinkIcon,
  FileIcon,
  ImageIcon,
  MusicIcon,
  NoteIcon,
  UploadIcon,
  VideoIcon,
} from "../components/icons";

/** The server's limits, said before a request would be refused. */
export const MAX_ATTACHMENTS = 10;
export const MAX_READ_AT_START = 2;

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/** What the Edit task row reads: how many, and how many are read at the start. */
export function attachmentsSummary(items: readonly TaskAttachment[] | null): string {
  if (items === null) return "…";
  if (items.length === 0) return "None";
  const start = items.filter((a) => a.read_at_start).length;
  return start > 0 ? `${items.length} · ${start} read at start` : String(items.length);
}

function kindWord(mediaType: string): string {
  if (mediaType.startsWith("image/")) return "Picture";
  if (mediaType.startsWith("audio/")) return "Track";
  if (mediaType.startsWith("video/")) return "Video";
  if (mediaType === "text/markdown") return "Document";
  if (mediaType === "text/html") return "Page";
  if (mediaType.startsWith("text/")) return "Text";
  if (mediaType === "application/pdf") return "PDF";
  return "File";
}

function sizeWord(n: number): string {
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}

function Glyph({ kind }: { kind: string }) {
  const k = kind.toLowerCase();
  if (k.startsWith("image") || k === "picture")
    return (
      <span className="tat-glyph img" aria-hidden="true">
        <ImageIcon size={18} />
      </span>
    );
  if (k.startsWith("audio") || k === "track")
    return (
      <span className="tat-glyph audio" aria-hidden="true">
        <MusicIcon size={18} />
      </span>
    );
  if (k.startsWith("video"))
    return (
      <span className="tat-glyph video" aria-hidden="true">
        <VideoIcon size={18} />
      </span>
    );
  if (k.includes("markdown") || k === "document" || k === "report")
    return (
      <span className="tat-glyph doc" aria-hidden="true">
        <NoteIcon size={18} />
      </span>
    );
  return (
    <span className="tat-glyph page" aria-hidden="true">
      <FileIcon size={18} />
    </span>
  );
}

function sourceLine(a: TaskAttachment): string {
  const when = new Date(a.updated_at).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
  const from =
    a.source.from === "chat"
      ? `copied from ${a.source.chat_title ? `“${a.source.chat_title}”` : "a chat"}`
      : a.source.from === "kept"
        ? "copied from the Kept shelf"
        : "uploaded from your phone";
  return `${when}, ${from}. A fixed copy: deleting the chat it came from never touches it.`;
}

type View = { at: "list" } | { at: "one"; id: string } | { at: "pick" };

/** A change to the list, applied to whatever it holds when the answer lands: an upload can
 *  finish after the picker or a save has changed it. */
type ItemsChange = (change: (prev: TaskAttachment[]) => TaskAttachment[]) => void;

interface FlowProps {
  taskId: string;
  items: TaskAttachment[];
  onItems: ItemsChange;
  onClose: () => void;
}

/** The whole Attachments flow for one saved task. `items` is the Edit task page's copy, kept
 *  current here so its row's value follows every change. */
export function TaskAttachmentsFlow({ taskId, items, onItems, onClose }: FlowProps) {
  const [view, setView] = useState<View>({ at: "list" });
  const back = () => setView({ at: "list" });
  if (view.at === "pick")
    return (
      <AttachPicker
        taskId={taskId}
        room={MAX_ATTACHMENTS - items.length}
        onClose={back}
        onAdded={(added) => {
          onItems((prev) => [...prev, ...added]);
        }}
      />
    );
  if (view.at === "one") {
    const one = items.find((a) => a.id === view.id);
    if (one)
      return (
        <AttachmentSheet
          taskId={taskId}
          att={one}
          othersMarked={items.filter((a) => a.read_at_start && a.id !== one.id).length}
          onClose={back}
          onSaved={(saved) => onItems((prev) => prev.map((a) => (a.id === saved.id ? saved : a)))}
          onRemoved={() => {
            onItems((prev) => prev.filter((a) => a.id !== one.id));
            back();
          }}
        />
      );
  }
  return (
    <AttachmentsSheet
      taskId={taskId}
      items={items}
      onItems={onItems}
      onOpen={(id) => setView({ at: "one", id })}
      onPick={() => setView({ at: "pick" })}
      onClose={onClose}
    />
  );
}

function AttachmentsSheet({
  taskId,
  items,
  onItems,
  onOpen,
  onPick,
  onClose,
}: {
  taskId: string;
  items: TaskAttachment[];
  onItems: ItemsChange;
  onOpen: (id: string) => void;
  onPick: () => void;
  onClose: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [sending, setSending] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const full = items.length >= MAX_ATTACHMENTS;

  async function upload(file: File): Promise<void> {
    setError(null);
    setSending(`Sending ${file.name}…`);
    try {
      const made = await api.uploadTaskAttachment(taskId, file, (sent, total) => {
        setSending(`Sending ${file.name} · ${Math.round((100 * sent) / Math.max(total, 1))}%`);
      });
      onItems((prev) => [...prev, made]);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSending(null);
    }
  }

  return (
    <Sheet title="Attachments" onClose={onClose}>
      <div className="ted-sheet tat">
        <p className="ted-hint">
          Every run gets these, read only · {items.length} of {MAX_ATTACHMENTS}
        </p>
        {items.length > 0 && (
          <div className="tat-list">
            {items.map((a) => (
              <button type="button" key={a.id} className="tat-row" onClick={() => onOpen(a.id)}>
                <Glyph kind={a.media_type} />
                <span className="tat-main">
                  <span className="tat-name">{a.name || a.filename}</span>
                  <span className="tat-kind">
                    {kindWord(a.media_type)} · {sizeWord(a.size_bytes)}
                  </span>
                  {a.note && <span className="tat-note">{a.note}</span>}
                  <span className={`tat-when${a.read_at_start ? " start" : ""}`}>
                    {a.read_at_start ? "Read at start" : "When it needs it"}
                  </span>
                </span>
                <ChevronRightIcon size={15} />
              </button>
            ))}
          </div>
        )}
        <div className="tat-add">
          <button
            type="button"
            className="tat-addbtn"
            disabled={full || sending !== null}
            onClick={() => input.current?.click()}
          >
            <UploadIcon size={16} /> Upload a file
          </button>
          <button type="button" className="tat-addbtn" disabled={full} onClick={onPick}>
            <FileIcon size={16} /> From Artifacts
          </button>
        </div>
        <input
          ref={input}
          type="file"
          hidden
          aria-label="Choose a file to attach"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) void upload(file);
          }}
        />
        {sending && <p className="ted-hint">{sending}</p>}
        {error && <p className="ted-warn">{error}</p>}
        <p className="ted-hint">
          Each one is a copy, fixed when you add it. Replace one to change it. Notes that change
          from week to week belong in the task pad.
        </p>
      </div>
    </Sheet>
  );
}

function AttachmentSheet({
  taskId,
  att,
  othersMarked,
  onClose,
  onSaved,
  onRemoved,
}: {
  taskId: string;
  att: TaskAttachment;
  othersMarked: number;
  onClose: () => void;
  onSaved: (a: TaskAttachment) => void;
  onRemoved: () => void;
}) {
  const [name, setName] = useState(att.name);
  const [note, setNote] = useState(att.note);
  const [start, setStart] = useState(att.read_at_start);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [armed, setArmed] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  // A file with no text has nothing to read at the start, and two are the most a run reads.
  const startBlocked = !att.is_text
    ? "Only a text file can be read at the start."
    : !att.read_at_start && othersMarked >= MAX_READ_AT_START
      ? `${MAX_READ_AT_START} are read at the start already.`
      : null;

  async function save(): Promise<void> {
    setBusy("Saving…");
    setError(null);
    try {
      onSaved(await api.updateTaskAttachment(taskId, att.id, { name, note, read_at_start: start }));
      onClose();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  async function remove(): Promise<void> {
    if (!armed) {
      setArmed(true);
      return;
    }
    setBusy("Removing…");
    try {
      await api.removeTaskAttachment(taskId, att.id);
      onRemoved();
    } catch (err) {
      setError(errorText(err));
      setBusy(null);
    }
  }

  async function replace(file: File): Promise<void> {
    setError(null);
    setBusy(`Sending ${file.name}…`);
    try {
      const next = await api.replaceTaskAttachmentFile(taskId, att.id, file, (sent, total) => {
        setBusy(`Sending ${file.name} · ${Math.round((100 * sent) / Math.max(total, 1))}%`);
      });
      setStart(next.read_at_start);
      onSaved(next);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <Sheet title={att.name || att.filename} onClose={onClose}>
      <div className="ted-sheet tat">
        <div className="tat-hero">
          <Glyph kind={att.media_type} />
          <span className="tat-main">
            <span className="tat-kind">
              {kindWord(att.media_type)} · {sizeWord(att.size_bytes)} · {att.filename}
            </span>
            <a
              className="tat-open"
              href={taskAttachmentFileUrl(taskId, att.id)}
              target="_blank"
              rel="noreferrer"
            >
              Open <ExternalLinkIcon size={13} />
            </a>
          </span>
        </div>
        <span className="ted-lab">Name</span>
        <input
          className="ted-input"
          aria-label="Attachment name"
          value={name}
          maxLength={200}
          onChange={(e) => setName(e.target.value)}
        />
        <span className="ted-lab">Note for Jerv</span>
        <textarea
          className="ted-input ted-area tat-notearea"
          aria-label="Note for Jerv"
          value={note}
          maxLength={1000}
          placeholder="How a run should use it, e.g. Follow these steps in order."
          onChange={(e) => setNote(e.target.value)}
        />
        <span className="ted-lab">When Jerv reads it</span>
        {/* biome-ignore lint/a11y/useSemanticElements: a pair of toggles, not a form field set */}
        <div className="ted-seg" role="group" aria-label="When Jerv reads it">
          <button
            type="button"
            aria-pressed={start}
            disabled={startBlocked !== null && !start}
            className={`ted-segbtn${start ? " on" : ""}`}
            onClick={() => setStart(true)}
          >
            Read at start
          </button>
          <button
            type="button"
            aria-pressed={!start}
            className={`ted-segbtn${!start ? " on" : ""}`}
            onClick={() => setStart(false)}
          >
            When it needs it
          </button>
        </div>
        <p className="ted-hint">
          {startBlocked && !start
            ? startBlocked
            : "Read at start puts its first 2,000 tokens in the run's opening. Anything else is named only, and Jerv opens it by name when a step needs it."}
        </p>
        <p className="tat-source">{sourceLine(att)}</p>
        <input
          ref={input}
          type="file"
          hidden
          aria-label="Choose a replacement file"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = "";
            if (file) void replace(file);
          }}
        />
        {busy && <p className="ted-hint">{busy}</p>}
        {error && <p className="ted-warn">{error}</p>}
        <div className="tat-foot">
          <button
            type="button"
            className={`tat-btn del${armed ? " armed" : ""}`}
            disabled={busy !== null}
            onClick={() => void remove()}
          >
            {armed ? "Remove it" : "Remove"}
          </button>
          <button
            type="button"
            className="tat-btn"
            disabled={busy !== null}
            onClick={() => input.current?.click()}
          >
            Replace…
          </button>
          <button
            type="button"
            className="tat-btn save"
            disabled={busy !== null}
            onClick={() => void save()}
          >
            Save
          </button>
        </div>
      </div>
    </Sheet>
  );
}

type Source = "runs" | "kept" | "chat";

function pickKey(item: AttachableItem, chatId: string | null): string {
  return item.kept_id ? `kept:${item.kept_id}` : `${chatId ?? ""}|${item.key}`;
}

function AttachPicker({
  taskId,
  room,
  onClose,
  onAdded,
}: {
  taskId: string;
  room: number;
  onClose: () => void;
  onAdded: (added: TaskAttachment[]) => void;
}) {
  const [source, setSource] = useState<Source>("runs");
  const [chat, setChat] = useState<string | null>(null);
  const [chats, setChats] = useState<AgentSession[] | null>(null);
  const [groups, setGroups] = useState<AttachableGroup[] | null>(null);
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState<
    Map<string, { chat_id?: string; key?: string; kept_id?: string }>
  >(() => new Map());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setGroups(null);
    setError(null);
    if (source === "chat" && !chat) {
      api
        .listSessions()
        .then((list) => {
          if (live) setChats(list.slice(0, 40));
        })
        .catch((err) => live && setError(errorText(err)));
      return () => {
        live = false;
      };
    }
    api
      .taskAttachable(taskId, source, chat ?? undefined)
      .then((g) => {
        if (live) setGroups(g);
      })
      .catch((err) => live && setError(errorText(err)));
    return () => {
      live = false;
    };
  }, [taskId, source, chat]);

  function toggle(item: AttachableItem, chatId: string | null): void {
    const k = pickKey(item, chatId);
    setPicked((prev) => {
      const next = new Map(prev);
      if (next.has(k)) next.delete(k);
      else if (next.size < room)
        next.set(
          k,
          item.kept_id ? { kept_id: item.kept_id } : { chat_id: chatId ?? "", key: item.key },
        );
      return next;
    });
  }

  async function add(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      const got = await api.attachFromArtifacts(taskId, [...picked.values()]);
      onAdded(got.added);
      if (got.refused.length > 0) {
        setError(got.refused.map((r) => r.why).join(" · "));
        setPicked(new Map());
      } else onClose();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const match = (t: string) => words.every((w) => t.toLowerCase().includes(w));

  return (
    <Sheet title="Add from Artifacts" onClose={onClose}>
      <div className="ted-sheet tat">
        {/* biome-ignore lint/a11y/useSemanticElements: a row of toggles, not a form field set */}
        <div className="ted-seg" role="group" aria-label="Where to look">
          {(
            [
              ["runs", "This task's runs"],
              ["kept", "Kept"],
              ["chat", "All chats"],
            ] as [Source, string][]
          ).map(([s, label]) => (
            <button
              type="button"
              key={s}
              aria-pressed={source === s}
              className={`ted-segbtn${source === s ? " on" : ""}`}
              onClick={() => {
                setSource(s);
                setChat(null);
                setQuery("");
              }}
            >
              {label}
            </button>
          ))}
        </div>
        <input
          className="ted-input tat-search"
          aria-label="Search names"
          placeholder="Search names"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        {source === "chat" && !chat && (
          <div className="tat-list">
            {chats === null && !error && <p className="ted-hint">Loading chats…</p>}
            {(chats ?? [])
              .filter((c) => match(c.title || "Untitled chat"))
              .map((c) => (
                <button
                  type="button"
                  key={c.id}
                  className="tat-row"
                  onClick={() => {
                    setChat(c.id);
                    setQuery("");
                  }}
                >
                  <span className="tat-main">
                    <span className="tat-name">{c.title || "Untitled chat"}</span>
                    <span className="tat-kind">
                      {new Date(c.last_active_at).toLocaleDateString(undefined, {
                        month: "short",
                        day: "numeric",
                      })}
                    </span>
                  </span>
                  <ChevronRightIcon size={15} />
                </button>
              ))}
          </div>
        )}
        {source === "chat" && chat && (
          <button
            type="button"
            className="tat-back"
            onClick={() => {
              setChat(null);
              setQuery("");
            }}
          >
            <ChevronLeftIcon size={15} /> All chats
          </button>
        )}
        {groups === null && !(source === "chat" && !chat) && !error && (
          <p className="ted-hint">Looking…</p>
        )}
        {groups?.every((g) => g.items.length === 0) && (
          <p className="ted-hint">
            {source === "runs"
              ? "This task's runs haven't made anything that can be attached yet."
              : "Nothing here can be attached."}
          </p>
        )}
        {groups !== null &&
          words.length > 0 &&
          groups.some((g) => g.items.length > 0) &&
          groups.every((g) => !g.items.some((i) => match(i.title))) && (
            <p className="ted-hint">Nothing here matches “{query.trim()}”.</p>
          )}
        {(groups ?? []).map((g) => {
          const shown = g.items.filter((i) => match(i.title));
          if (shown.length === 0) return null;
          return (
            <div key={g.chat_id ?? g.title} className="tat-group">
              <p className="tat-grouphead">
                <b>
                  {g.at
                    ? new Date(g.at).toLocaleDateString(undefined, {
                        month: "short",
                        day: "numeric",
                      })
                    : g.title}
                </b>
                {g.at ? ` · ${g.title}` : ""}
              </p>
              <div className="tat-tiles">
                {shown.map((item) => {
                  const k = pickKey(item, g.chat_id);
                  const on = picked.has(k);
                  return (
                    <button
                      type="button"
                      key={k}
                      className={`tat-tile${on ? " sel" : ""}${item.allowed ? "" : " off"}`}
                      disabled={!item.allowed}
                      aria-pressed={on}
                      aria-label={`${item.title} · ${item.kind}${item.allowed ? "" : " · this task's runs can't read it"}`}
                      onClick={() => toggle(item, g.chat_id)}
                    >
                      <Glyph kind={item.kind} />
                      <span className="tat-ck" aria-hidden="true">
                        {on && <CheckIcon size={13} />}
                      </span>
                      <span className="tat-tn">{item.title}</span>
                      <span className="tat-tk">{item.kind}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
        {source !== "runs" && (
          <p className="ted-hint">
            A file from a health, finance or location chat shows dimmed: a Jerv task can't read it.
          </p>
        )}
        {error && <p className="ted-warn">{error}</p>}
        <div className="tat-selbar">
          <span>
            {picked.size === 0
              ? room > 0
                ? `Room for ${room} more`
                : "This task holds 10 already"
              : `${picked.size} picked · copied when you add them`}
          </span>
          <button
            type="button"
            className="tat-btn save"
            disabled={picked.size === 0 || busy}
            onClick={() => void add()}
          >
            {busy ? "Adding…" : `Add ${picked.size || ""}`.trim()}
          </button>
        </div>
      </div>
    </Sheet>
  );
}
