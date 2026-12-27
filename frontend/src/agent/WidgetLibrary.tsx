// The box-wide widget library (docs/plans/WIDGETS_PLAN.md "Widget library"; the owner's picks in
// docs/mocks/widgets/library.html, 2026-12-27: Library B for the page and the C sheet in a chat).
// Library B is a list with search, topic chips and Add on every row; a row opens the widget's
// page (its picture, what it fetches, its files, which chats use it, Add to a chat… and a
// tap-twice Remove). The C sheet is the same rows inside a chat, opened from its Tasks tab, whose
// Add puts the widget in that chat. Every Add is the owner's approval; the server holds the
// firewall (a chat sees only what its domain may) and the cap.

import { type ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  type LibraryDetail,
  type LibraryItem,
  api,
  libraryPreviewUrl,
} from "../api/client";
import { Sheet } from "../components/Sheet";
import { ChevronLeftIcon, GridIcon, SearchIcon, XIcon } from "../components/icons";
import { ARM_MS } from "./FutureTasks";
import type { AgentSession } from "./types";

const ALL = "All";

function why(err: unknown): string {
  return err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.";
}

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function fileSize(bytes: number): string {
  if (bytes >= 1_000_000) return `${(bytes / 1_000_000).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1000))} kB`;
}

/** The row's small print: what it fetches, what goes with it, and where it is used. */
export function rowLine(item: LibraryItem): string {
  const parts = [item.sources ? plural(item.sources, "address", "addresses") : "no addresses"];
  if (item.files.length === 1) parts.push(item.files[0]?.filename || "1 file");
  else if (item.files.length > 1) parts.push(plural(item.files.length, "file"));
  if (item.inputs) parts.push(plural(item.inputs, "input"));
  parts.push(item.used_in ? `used in ${plural(item.used_in, "chat")}` : "not in a chat now");
  return parts.join(" · ");
}

/** The library, read with the owner's search and topic: the whole of it, or (with `chatId`)
 * only what that chat may hold. */
export function useLibrary(chatId?: string): {
  items: LibraryItem[] | null;
  topics: string[];
  error: string;
  q: string;
  setQ: (q: string) => void;
  topic: string;
  setTopic: (t: string) => void;
  reload: () => void;
} {
  const [items, setItems] = useState<LibraryItem[] | null>(null);
  const [topics, setTopics] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [topic, setTopic] = useState(ALL);
  const [ask, setAsk] = useState(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: ask is the re-read trigger
  useEffect(() => {
    let live = true;
    const t = window.setTimeout(
      () => {
        api
          .widgetLibrary({
            ...(chatId ? { sessionId: chatId } : {}),
            q: q.trim(),
            ...(topic !== ALL ? { topic } : {}),
          })
          .then(
            (got) => {
              if (!live) return;
              setItems(got.items);
              setTopics(got.topics);
              setError("");
            },
            (err) => {
              if (live) setError(why(err));
            },
          );
      },
      q ? 250 : 0,
    );
    return () => {
      live = false;
      window.clearTimeout(t);
    };
  }, [chatId, q, topic, ask]);
  const reload = useCallback(() => setAsk((n) => n + 1), []);
  return { items, topics, error, q, setQ, topic, setTopic, reload };
}

function Thumb({ item }: { item: Pick<LibraryItem, "id" | "has_preview"> }): ReactNode {
  return (
    <span className="wl-thumb">
      {item.has_preview ? <img src={libraryPreviewUrl(item.id)} alt="" /> : <GridIcon size={18} />}
    </span>
  );
}

/** One saved widget (Library B's row, the C sheet's without the topic and small print). */
export function LibraryRow({
  item,
  onOpen,
  onAdd,
  busy,
  compact,
}: {
  item: LibraryItem;
  onOpen?: ((item: LibraryItem) => void) | undefined;
  onAdd: (item: LibraryItem) => void;
  busy?: boolean;
  compact?: boolean;
}): ReactNode {
  const body = (
    <>
      <Thumb item={item} />
      <span className="wl-main">
        <span className="wl-t">
          <b>{item.title}</b>
          {!compact && item.topic && <span className="wl-tag">{item.topic}</span>}
        </span>
        {item.description && <span className="wl-c">{item.description}</span>}
        {!compact && <span className="wl-l">{rowLine(item)}</span>}
      </span>
    </>
  );
  return (
    <div className="wl-row">
      {onOpen ? (
        <button
          type="button"
          className="wl-open"
          aria-label={`Open ${item.title}`}
          onClick={() => onOpen(item)}
        >
          {body}
        </button>
      ) : (
        <div className="wl-open">{body}</div>
      )}
      <button
        type="button"
        className="wl-btn sm go wl-add"
        aria-label={`Add ${item.title}`}
        disabled={busy}
        onClick={() => onAdd(item)}
      >
        Add
      </button>
    </div>
  );
}

function SearchBox({
  value,
  onChange,
  placeholder,
}: {
  value: string;
  onChange: (q: string) => void;
  placeholder: string;
}): ReactNode {
  return (
    <label className="wl-srch">
      <SearchIcon size={16} />
      <input
        type="search"
        value={value}
        placeholder={placeholder}
        aria-label={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}

/** The chats a widget can go in: the owner's own Dave chats, newest first. */
function useDaveChats(): AgentSession[] | null {
  const [chats, setChats] = useState<AgentSession[] | null>(null);
  useEffect(() => {
    let live = true;
    api.listSessions().then(
      (rows) => {
        if (!live) return;
        setChats(
          rows
            .filter((s) => s.agent === "jerv" && !s.parent_session_id && s.status !== "archived")
            .sort((a, b) => b.last_active_at.localeCompare(a.last_active_at)),
        );
      },
      () => {
        if (live) setChats([]);
      },
    );
    return () => {
      live = false;
    };
  }, []);
  return chats;
}

/** "Add to a chat…": which chat the widget goes in. */
export function ChatPickerSheet({
  item,
  onClose,
  onAdded,
}: {
  item: LibraryItem;
  onClose: () => void;
  onAdded: (chat: AgentSession) => void;
}): ReactNode {
  const chats = useDaveChats();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  async function add(chat: AgentSession): Promise<void> {
    if (busy) return;
    setBusy(chat.id);
    setError("");
    try {
      await api.addFromLibrary(item.id, chat.id);
      onAdded(chat);
    } catch (err) {
      setError(why(err));
    }
    setBusy(null);
  }
  return (
    <Sheet title={`Add “${item.title}” to a chat`} onClose={onClose}>
      <div className="wl-sheet">
        <p className="wl-sh-h">It goes in as its own copy, allowed by this tap.</p>
        {chats === null ? (
          <p className="wl-fn">Loading chats…</p>
        ) : chats.length === 0 ? (
          <p className="wl-fn">No Dave chats yet. Start one, then add it there.</p>
        ) : (
          <div className="wl-card flat">
            {chats.map((c) => (
              <button
                type="button"
                key={c.id}
                className="wl-chat"
                disabled={busy !== null}
                aria-busy={busy === c.id}
                onClick={() => void add(c)}
              >
                <span>{c.title || "Untitled chat"}</span>
                <small>{busy === c.id ? "Adding…" : "Add here"}</small>
              </button>
            ))}
          </div>
        )}
        {error && (
          <p className="pc-error" role="alert">
            {error}
          </p>
        )}
        <button type="button" className="wl-btn wl-close" onClick={onClose}>
          Cancel
        </button>
      </div>
    </Sheet>
  );
}

function day(at: string): string {
  return new Date(at).toLocaleDateString([], { month: "short", day: "numeric" });
}

/** A widget's page: its picture, what it fetches, its files, which chats use it. */
export function LibraryDetailView({
  id,
  onBack,
  onAdd,
  onRemoved,
}: {
  id: string;
  onBack: () => void;
  onAdd: (item: LibraryItem) => void;
  onRemoved: () => void;
}): ReactNode {
  const [item, setItem] = useState<LibraryDetail | null>(null);
  const [error, setError] = useState("");
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    api.widgetLibraryItem(id).then(
      (got) => {
        if (live) setItem(got);
      },
      (err) => {
        if (live) setError(why(err));
      },
    );
    return () => {
      live = false;
    };
  }, [id]);
  useEffect(() => {
    if (!armed) return;
    const t = window.setTimeout(() => setArmed(false), ARM_MS);
    return () => window.clearTimeout(t);
  }, [armed]);

  async function remove(): Promise<void> {
    if (!armed) {
      setArmed(true);
      return;
    }
    setArmed(false);
    setBusy(true);
    try {
      await api.removeFromLibrary(id);
      onRemoved();
    } catch (err) {
      setError(why(err));
      setBusy(false);
    }
  }

  return (
    <section className="runs-screen wl-page" aria-label={item?.title ?? "Library widget"}>
      <header className="runs-bar">
        <button type="button" className="icon-btn" onClick={onBack} aria-label="Back to library">
          <ChevronLeftIcon size={22} />
        </button>
        <h2 className="runs-bar-title">{item?.title ?? "Widget"}</h2>
        <span className="wl-sub">Library</span>
      </header>
      <div className="runs-body">
        {error && (
          <p className="pc-error" role="alert">
            {error}
          </p>
        )}
        {item === null ? (
          !error && <p className="muted">Loading…</p>
        ) : (
          <>
            {item.has_preview && (
              <div className="wl-card wl-pic">
                <img src={libraryPreviewUrl(item.id)} alt={`${item.title}, as it last ran`} />
              </div>
            )}
            {item.description && <p className="wl-dsc">{item.description}</p>}
            <div className="wl-card wl-kv">
              <div>
                <span>Saved</span>
                <b>
                  {day(item.created_at)}
                  {item.saved_from ? ` from “${item.saved_from.title || "Untitled chat"}”` : ""}
                </b>
              </div>
              <div>
                <span>Fetches</span>
                <b>{item.hosts.length ? item.hosts.join(", ") : "nothing; it only computes"}</b>
              </div>
              <div>
                <span>Files</span>
                <b>
                  {item.files.length
                    ? item.files
                        .map((f) => `${f.filename || f.name} (${fileSize(f.size)})`)
                        .join(", ")
                    : "none"}
                </b>
              </div>
              <div>
                <span>Inputs</span>
                <b>{item.input_labels.length ? item.input_labels.join(", ") : "none"}</b>
              </div>
              <div>
                <span>In chats</span>
                <b>
                  {item.chats.length
                    ? item.chats.map((c) => c.title || "Untitled chat").join(" · ")
                    : "none now"}
                </b>
              </div>
            </div>
            <div className="wl-acts">
              <button type="button" className="wl-btn go" onClick={() => onAdd(item)}>
                Add to a chat…
              </button>
              <button
                type="button"
                className={`wl-btn danger${armed ? " armed" : ""}`}
                disabled={busy}
                aria-label={armed ? `Tap again to remove ${item.title}` : `Remove ${item.title}`}
                onClick={() => void remove()}
              >
                {armed ? "Tap again" : "Remove"}
              </button>
            </div>
            <p className="wl-fn">
              Removing it from the library leaves the copies already in chats.
            </p>
          </>
        )}
      </div>
    </section>
  );
}

/** Library B: the box's saved widgets as a list, with search, topic chips and Add per row. */
export function WidgetLibraryPage({
  onClose,
  onOpenChat,
}: {
  onClose: () => void;
  /** Open a chat a widget was just added to. */
  onOpenChat?: ((sessionId: string) => void) | undefined;
}): ReactNode {
  const lib = useLibrary();
  const [open, setOpen] = useState<string | null>(null);
  const [picking, setPicking] = useState<LibraryItem | null>(null);
  const [toast, setToast] = useState<{ text: string; chat: string } | null>(null);
  const chips = useMemo(() => [ALL, ...lib.topics], [lib.topics]);
  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 6000);
    return () => window.clearTimeout(t);
  }, [toast]);

  const picker = picking && (
    <ChatPickerSheet
      item={picking}
      onClose={() => setPicking(null)}
      onAdded={(chat) => {
        setPicking(null);
        setToast({ text: `Added to “${chat.title || "Untitled chat"}”`, chat: chat.id });
        lib.reload();
      }}
    />
  );
  const toastLine = toast && (
    <output className="runs-toast">
      {toast.text}
      {onOpenChat && (
        <button type="button" className="wl-toast-go" onClick={() => onOpenChat(toast.chat)}>
          Open chat
        </button>
      )}
      <button
        type="button"
        className="runs-toast-x"
        onClick={() => setToast(null)}
        aria-label="Dismiss"
      >
        <XIcon size={14} />
      </button>
    </output>
  );

  if (open !== null)
    return (
      <>
        <LibraryDetailView
          id={open}
          onBack={() => setOpen(null)}
          onAdd={setPicking}
          onRemoved={() => {
            setOpen(null);
            lib.reload();
          }}
        />
        {picker}
        {toastLine}
      </>
    );

  const count = lib.items?.length ?? 0;
  return (
    <section className="runs-screen wl-page" aria-label="Widget library">
      <header className="runs-bar">
        <button type="button" className="icon-btn" onClick={onClose} aria-label="Back to Tasks">
          <ChevronLeftIcon size={22} />
        </button>
        <h2 className="runs-bar-title">Widget library</h2>
        <span className="wl-sub">{lib.items ? `${count} saved` : ""}</span>
      </header>
      <div className="runs-body">
        <SearchBox value={lib.q} onChange={lib.setQ} placeholder="Search widgets" />
        {chips.length > 1 && (
          <div className="wl-chips" role="tablist" aria-label="Topics">
            {chips.map((c) => (
              <button
                type="button"
                key={c}
                role="tab"
                aria-selected={lib.topic === c}
                className={`task-chip${lib.topic === c ? " on" : ""}`}
                onClick={() => lib.setTopic(c)}
              >
                {c}
              </button>
            ))}
          </div>
        )}
        {lib.error && (
          <p className="pc-error" role="alert">
            {lib.error}
          </p>
        )}
        {lib.items === null ? (
          !lib.error && <p className="muted">Loading the library…</p>
        ) : lib.items.length === 0 ? (
          <p className="muted runs-empty">
            {lib.q || lib.topic !== ALL
              ? "No saved widget matches."
              : "Nothing saved yet. Ask Dave to save a widget that works, and it lands here for every chat."}
          </p>
        ) : (
          <div className="wl-card">
            {lib.items.map((item) => (
              <LibraryRow
                key={item.id}
                item={item}
                onOpen={(i) => setOpen(i.id)}
                onAdd={setPicking}
              />
            ))}
          </div>
        )}
      </div>
      {picker}
      {toastLine}
    </section>
  );
}

/** The C sheet: "Add a widget to this chat", from the box library, opened from the chat's
 * Tasks tab. Add puts it in this chat at once. */
export function LibrarySheet({
  chatId,
  onClose,
  onAdded,
}: {
  chatId: string;
  onClose: () => void;
  onAdded: (title: string) => void;
}): ReactNode {
  const lib = useLibrary(chatId);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");
  async function add(item: LibraryItem): Promise<void> {
    if (busy) return;
    setBusy(item.id);
    setError("");
    try {
      const got = await api.addFromLibrary(item.id, chatId);
      onAdded(got.title);
    } catch (err) {
      setError(why(err));
    }
    setBusy(null);
  }
  return (
    <Sheet title="Add a widget to this chat" onClose={onClose}>
      <div className="wl-sheet">
        <p className="wl-sh-h">from the box library</p>
        <SearchBox value={lib.q} onChange={lib.setQ} placeholder="Find one" />
        {lib.items === null ? (
          !lib.error && <p className="wl-fn">Loading…</p>
        ) : lib.items.length === 0 ? (
          <p className="wl-fn">
            {lib.q ? "No saved widget matches." : "The library has nothing this chat can use yet."}
          </p>
        ) : (
          <div className="wl-card flat">
            {lib.items.map((item) => (
              <LibraryRow
                key={item.id}
                item={item}
                compact
                busy={busy !== null}
                onAdd={(i) => void add(i)}
              />
            ))}
          </div>
        )}
        {(error || lib.error) && (
          <p className="pc-error" role="alert">
            {error || lib.error}
          </p>
        )}
        <p className="wl-fn">Dave can also find one: “use the ISS widget here”.</p>
      </div>
    </Sheet>
  );
}
