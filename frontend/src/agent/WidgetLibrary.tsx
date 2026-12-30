// The box-wide widget library (docs/plans/WIDGETS_PLAN.md "Widget library"; the owner's pick in
// docs/mocks/widgets/library.html, 2026-12-27: Library B). A list with search and topic chips; a
// row opens the widget's page (its picture, what it fetches, its files, which chats use it and a
// tap-twice Remove). The picture opens full screen on a tap, says when it was drawn, and has a
// Refresh that runs the widget on its own and keeps what it draws (owner, 2026-12-28: the page
// showed a countdown frozen at its save as if it were live). There is no Add here: Dave adds a
// library widget to a chat when the owner asks him to (owner, 2026-12-27: "Agent should be the
// one to add"), so the page browses and says so. The search is ranked as Dave's library_find ranks it, so it finds what he would.

import { type ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  type LibraryDetail,
  type LibraryItem,
  api,
  libraryPreviewUrl,
} from "../api/client";
import { useBackLayer } from "../backLayers";
import { ChevronLeftIcon, GridIcon, RefreshIcon, SearchIcon } from "../components/icons";
import { ARM_MS } from "./FutureTasks";
import { WidgetShareSheet } from "./WidgetShareSheet";
import { researchLabel } from "./researchLabel";
import { Lightbox } from "./views/Lightbox";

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

/** The library, read with the owner's search and topic. */
export function useLibrary(): {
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
  }, [q, topic, ask]);
  const reload = useCallback(() => setAsk((n) => n + 1), []);
  return { items, topics, error, q, setQ, topic, setTopic, reload };
}

function Thumb({
  item,
}: { item: Pick<LibraryItem, "id" | "has_preview" | "preview_at"> }): ReactNode {
  return (
    <span className="wl-thumb">
      {item.has_preview ? (
        <img src={libraryPreviewUrl(item.id, item.preview_at)} alt="" />
      ) : (
        <GridIcon size={18} />
      )}
    </span>
  );
}

/** One saved widget, Library B's row: tapping it opens the widget's page. */
export function LibraryRow({
  item,
  onOpen,
}: {
  item: LibraryItem;
  onOpen: (item: LibraryItem) => void;
}): ReactNode {
  return (
    <div className="wl-row">
      <button
        type="button"
        className="wl-open"
        aria-label={`Open ${item.title}`}
        onClick={() => onOpen(item)}
      >
        <Thumb item={item} />
        <span className="wl-main">
          <span className="wl-t">
            <b>{item.title}</b>
            {item.topic && <span className="wl-tag">{item.topic}</span>}
          </span>
          {item.description && <span className="wl-c">{item.description}</span>}
          <span className="wl-l">{rowLine(item)}</span>
        </span>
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

function day(at: string): string {
  return new Date(at).toLocaleDateString([], { month: "short", day: "numeric" });
}

function stamp(at: string): string {
  return new Date(at).toLocaleString([], {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

/** How old the picture is, so a saved countdown never reads as live. An item saved before the
 * time was kept has a picture as old as its save. */
export function pictureAge(item: Pick<LibraryItem, "preview_at" | "created_at">): string {
  return item.preview_at
    ? `Picture from ${stamp(item.preview_at)}`
    : `Picture from when it was saved, ${day(item.created_at)}`;
}

/** A Refresh that drew nothing: the old picture stays, and the run's own error is behind
 * Details, as on a chat's card. */
function RefreshFailed({ error }: { error: string }): ReactNode {
  const [open, setOpen] = useState(false);
  return (
    <div className="wg-err" role="alert">
      <p className="wg-err-line">
        It didn’t refresh, so this is still the last picture.{" "}
        <button
          type="button"
          className="wg-err-more"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? "Hide details" : "Details"}
        </button>
      </p>
      {open && <pre className="wg-err-text">{error}</pre>}
    </div>
  );
}

/** A widget's page: its picture, what it fetches, its files, which chats use it. */
export function LibraryDetailView({
  id,
  onBack,
  onRemoved,
  onRefreshed,
}: {
  id: string;
  onBack: () => void;
  onRemoved: () => void;
  /** A Refresh drew a new picture, so the list's thumbnail is old (even after Back). */
  onRefreshed?: () => void;
}): ReactNode {
  const [item, setItem] = useState<LibraryDetail | null>(null);
  const [error, setError] = useState("");
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [failed, setFailed] = useState("");
  const [zoom, setZoom] = useState(false);
  const [sharing, setSharing] = useState(false);
  // The library is a launcher card of its own, so back from a widget's page goes to the list,
  // not out of the card.
  useBackLayer(onBack);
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

  async function refresh(): Promise<void> {
    setRefreshing(true);
    setFailed("");
    setError("");
    try {
      const got = await api.refreshLibraryItem(id);
      setItem(got.item);
      if (got.error) setFailed(got.error);
      else onRefreshed?.();
    } catch (err) {
      setError(why(err));
    } finally {
      setRefreshing(false);
    }
  }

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
            <div className="wl-card wl-pic">
              {item.has_preview ? (
                <button
                  type="button"
                  className="wl-zoom"
                  aria-label={`Open ${item.title} full screen`}
                  onClick={() => setZoom(true)}
                >
                  <img
                    src={libraryPreviewUrl(item.id, item.preview_at)}
                    alt={`${item.title}, ${pictureAge(item).toLowerCase()}`}
                  />
                </button>
              ) : (
                <div className="wg-none">No picture yet</div>
              )}
            </div>
            <div className="wl-picbar">
              <span className="wl-age">{item.has_preview ? pictureAge(item) : ""}</span>
              <button
                type="button"
                className={`wg-chip${refreshing ? " wg-busy" : ""}`}
                disabled={refreshing}
                aria-busy={refreshing}
                aria-label={refreshing ? `Refreshing ${item.title}` : `Refresh ${item.title}`}
                onClick={() => void refresh()}
              >
                <RefreshIcon size={15} /> {refreshing ? "Refreshing…" : "Refresh"}
              </button>
            </div>
            {failed && <RefreshFailed error={failed} />}
            {zoom && item.has_preview && (
              <Lightbox
                src={libraryPreviewUrl(item.id, item.preview_at)}
                alt={`${item.title}, ${pictureAge(item).toLowerCase()}`}
                onClose={() => setZoom(false)}
              />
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
              {item.has_research && (
                <div>
                  <span>Research</span>
                  <b>
                    {item.research
                      ? researchLabel(item.research)
                      : "from its widget’s helper, none yet"}
                  </b>
                </div>
              )}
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
            <p className="wl-ask">
              Ask Dave to add it to a chat: “put the {item.title} widget here”.
            </p>
            <div className="wl-acts">
              {item.domain === "general" && (
                <button
                  type="button"
                  className="wl-btn"
                  aria-label={`Share ${item.title}`}
                  onClick={() => setSharing(true)}
                >
                  Share
                </button>
              )}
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
              {item.domain === "general"
                ? "Removing it from the library leaves the copies already in chats, and turns off its share links."
                : `Removing it from the library leaves the copies already in chats. It was saved from a ${item.domain} chat, so it can't be shared outside the box.`}
            </p>
            {sharing && <WidgetShareSheet item={item} onClose={() => setSharing(false)} />}
          </>
        )}
      </div>
    </section>
  );
}

/** Library B: the box's saved widgets as a list, with search and topic chips. */
export function WidgetLibraryPage({ onClose }: { onClose: () => void }): ReactNode {
  const lib = useLibrary();
  const [open, setOpen] = useState<string | null>(null);
  const chips = useMemo(() => [ALL, ...lib.topics], [lib.topics]);

  if (open !== null)
    return (
      <LibraryDetailView
        id={open}
        onBack={() => setOpen(null)}
        onRefreshed={lib.reload}
        onRemoved={() => {
          setOpen(null);
          lib.reload();
        }}
      />
    );

  const count = lib.items?.length ?? 0;
  return (
    <section className="runs-screen wl-page" aria-label="Widget library">
      <header className="runs-bar">
        <button type="button" className="icon-btn" onClick={onClose} aria-label="Back">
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
          <>
            <div className="wl-card">
              {lib.items.map((item) => (
                <LibraryRow key={item.id} item={item} onOpen={(i) => setOpen(i.id)} />
              ))}
            </div>
            <p className="wl-ask">
              Ask Dave to add one to a chat, in your own words: “put the space station map here”.
            </p>
          </>
        )}
      </div>
    </section>
  );
}
