// The Music launcher's Library tab (owner, 2026-12-14): a search over name, style, tags and
// lyrics, a row of tag filters, and a sort by date (the default), name, tag or star; every row a SwipeRow whose rail stars, tags, shares and deletes, as the Chats list's
// rows do, since a row with that many actions wants a menu rather than buttons. Play stays its
// own button on the row. Tags are the owner's own; a track shares at a JShare link.

import { type ReactNode, useEffect, useState } from "react";
import { type GeneratedMusicOut, type ShareItem, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { type RailAction, SwipeRow } from "../components/SwipeRow";
import { useArm } from "../components/growbotArm";
import {
  CopyIcon,
  PauseIcon,
  PlayIcon,
  SearchIcon,
  SendIcon,
  ShareIcon,
  StarIcon,
  TagIcon,
  TrashIcon,
} from "../components/icons";
import { type TrackPlayer, fmtTime } from "./MusicPlayer";
import { useCoverUrl } from "./musicCover";

export type LibrarySort = "date" | "name" | "tag" | "starred";
const SORTS: Array<{ id: LibrarySort; label: string }> = [
  { id: "date", label: "Date" },
  { id: "name", label: "Name" },
  { id: "tag", label: "Tag" },
  { id: "starred", label: "Starred" },
];
const SORT_KEY = "jbrain.music.librarySort";

// The server's own caps (api/music_render.py TITLE_MAX, TAG_MAX, TAGS_MAX).
export const TITLE_MAX = 120;
const TAG_MAX = 32;
const TAGS_MAX = 12;

/** Lyrics as a reader wants them. A model that puts a blank line after every sung line (no two
 * lines ever touch) double-spaces the whole song (owner's screenshot, 2026-12-14): there one
 * blank line is only a line break, while a longer gap, or the gap before a [Section] tag, stays
 * a section break. Otherwise runs of blank lines fold to one. */
export function tidyLyrics(text: string): string {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const filled = (l: string | undefined) => l !== undefined && l.trim() !== "";
  const touching = lines.some((l, i) => filled(l) && filled(lines[i + 1]));
  const sung = lines.filter((l) => filled(l)).length;
  const kept: string[] = [];
  let gap = 0;
  for (const line of lines) {
    if (!filled(line)) {
      gap += 1;
      continue;
    }
    if (kept.length > 0 && gap > 0) {
      const section = /^\s*\[[^\]]*\]\s*$/.test(line);
      const folding = !touching && sung > 1;
      if (!folding || gap > 1 || section) kept.push("");
    }
    gap = 0;
    kept.push(line);
  }
  return kept.join("\n");
}

/** A track's name as the owner reads it: theirs, else the style's first two tags. */
export function trackName(t: Pick<GeneratedMusicOut, "title" | "prompt">): string {
  if (t.title) return t.title;
  const words = t.prompt
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean)
    .slice(0, 2)
    .join(" · ");
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "Untitled track";
}

/** The library in the order the sort asks for. The list arrives newest first, which is Date
 *  and the tie-break everywhere else. */
export function sortTracks(tracks: GeneratedMusicOut[], sort: LibrarySort): GeneratedMusicOut[] {
  if (sort === "name") {
    return [...tracks].sort((a, b) =>
      trackName(a).localeCompare(trackName(b), undefined, { sensitivity: "base" }),
    );
  }
  if (sort === "starred") {
    return [...tracks].sort((a, b) => Number(b.starred) - Number(a.starred));
  }
  return tracks;
}

/** Tag sort: one group per tag, A to Z, untagged last. A track with two tags is under both,
 *  since the owner looking under either should find it. */
export function groupByTag(tracks: GeneratedMusicOut[]): Array<[string, GeneratedMusicOut[]]> {
  const groups = new Map<string, GeneratedMusicOut[]>();
  const untagged: GeneratedMusicOut[] = [];
  for (const t of tracks) {
    if (t.tags.length === 0) untagged.push(t);
    for (const tag of t.tags) groups.set(tag, [...(groups.get(tag) ?? []), t]);
  }
  const out = [...groups.entries()].sort(([a], [b]) => a.localeCompare(b));
  if (untagged.length > 0) out.push(["", untagged]);
  return out;
}

/** Every word of the query somewhere in the track's name, style, tags or lyrics, so "goth
 *  vocal" finds "Creepy goth female vocals". */
export function matchesQuery(t: GeneratedMusicOut, query: string): boolean {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return true;
  const hay = [trackName(t), t.prompt, t.tags.join(" "), t.lyrics].join(" ").toLowerCase();
  return words.every((w) => hay.includes(w));
}

/** The tracks carrying every picked tag (none picked: all of them). */
export function withTags(tracks: GeneratedMusicOut[], picked: string[]): GeneratedMusicOut[] {
  return picked.length === 0
    ? tracks
    : tracks.filter((t) => picked.every((p) => t.tags.includes(p)));
}

function readSort(): LibrarySort {
  try {
    const v = localStorage.getItem(SORT_KEY);
    return SORTS.some((s) => s.id === v) ? (v as LibrarySort) : "date";
  } catch {
    return "date";
  }
}

export function MusicLibrary({
  tracks,
  player,
  fresh,
  whenLabel,
  onOpen,
  onFiled,
  onDelete,
}: {
  tracks: GeneratedMusicOut[];
  player: TrackPlayer;
  fresh: string | null;
  whenLabel: (iso: string) => string;
  onOpen: (t: GeneratedMusicOut) => void;
  /** The track as the server now has it, after a star, a rename or a tag. */
  onFiled: (t: GeneratedMusicOut) => void;
  onDelete: (t: GeneratedMusicOut) => void;
}): ReactNode {
  const [sort, setSortState] = useState<LibrarySort>(readSort);
  // Only one rail open at a time; keyed by group too, so a track under two tags opens once.
  const [railId, setRailId] = useState<string | null>(null);
  const [editing, setEditing] = useState<GeneratedMusicOut | null>(null);
  const [sharing, setSharing] = useState<GeneratedMusicOut | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const { isArmed, arm } = useArm();
  const known = [...new Set(tracks.flatMap((t) => t.tags))].sort();
  const [query, setQuery] = useState("");
  const [pickedTags, setPickedTags] = useState<string[]>([]);
  // A tag filter whose last track lost the tag drops out rather than hiding everything.
  const picked = pickedTags.filter((t) => known.includes(t));
  const shown = withTags(tracks, picked).filter((t) => matchesQuery(t, query));

  function toggleTag(tag: string): void {
    setRailId(null);
    setPickedTags(picked.includes(tag) ? picked.filter((t) => t !== tag) : [...picked, tag]);
  }

  function setSort(next: LibrarySort): void {
    setSortState(next);
    setRailId(null);
    try {
      localStorage.setItem(SORT_KEY, next);
    } catch {
      // private mode: the pick lasts this visit
    }
  }

  async function star(t: GeneratedMusicOut): Promise<void> {
    setRailId(null);
    setFailed(null);
    try {
      onFiled(await api.fileGeneratedMusic(t.id, { starred: !t.starred }));
    } catch {
      setFailed(`Couldn't ${t.starred ? "unstar" : "star"} ${trackName(t)}.`);
    }
  }

  function actions(t: GeneratedMusicOut): RailAction[] {
    const del = `del:${t.id}`;
    return [
      {
        key: "star",
        label: t.starred ? "Unstar" : "Star",
        icon: <StarIcon size={18} filled={t.starred} />,
        tone: "star",
        onClick: () => void star(t),
      },
      {
        key: "tags",
        label: "Name & tags",
        icon: <TagIcon size={18} />,
        tone: "edit",
        onClick: () => {
          setRailId(null);
          setEditing(t);
        },
      },
      {
        key: "share",
        label: "Share",
        icon: <ShareIcon size={18} />,
        tone: "share",
        onClick: () => {
          setRailId(null);
          setSharing(t);
        },
      },
      {
        key: "delete",
        label: "Delete",
        icon: <TrashIcon size={18} />,
        tone: "delete",
        armed: isArmed(del),
        onClick: () => {
          if (arm(del)) {
            setRailId(null);
            onDelete(t);
          }
        },
      },
    ];
  }

  function row(t: GeneratedMusicOut, group: string): ReactNode {
    const id = `${group}:${t.id}`;
    const name = trackName(t);
    const playing = player.now.id === t.id && player.now.playing;
    return (
      <SwipeRow
        key={id}
        className={`murowx${t.id === fresh ? " fresh" : ""}${player.now.id === t.id ? " playing" : ""}`}
        label={`Open ${name}`}
        more={`Actions for ${name}`}
        open={railId === id}
        onOpenChange={(o) => setRailId(o ? id : null)}
        onTap={() => onOpen(t)}
        actions={actions(t)}
        lead={
          <PlayButton
            track={t}
            playing={playing}
            label={playing ? `Pause ${name}` : `Play ${name}`}
            onClick={() => player.toggle(t)}
          />
        }
      >
        <span className="murow-open">
          <span className="murn">
            {t.starred && (
              <span className="mustar" role="img" aria-label="starred">
                <StarIcon size={13} filled />
              </span>
            )}
            {name}
          </span>
          <span className="murm">
            {t.tags.map((tag) => (
              <span key={tag} className="mutag muowntag">
                {tag}
              </span>
            ))}
            <span className="mutag">{t.bpm} BPM</span>
            {t.loopBars != null && <span className="mutag">loop</span>}
            <span className="murd">{whenLabel(t.createdAt)}</span>
          </span>
        </span>
        <span className="murd">{fmtTime(t.durationS)}</span>
      </SwipeRow>
    );
  }

  return (
    <>
      <div className="musearch">
        <SearchIcon size={16} />
        <input
          type="search"
          aria-label="Search the library"
          placeholder="Search name, style, tags or lyrics"
          value={query}
          onChange={(e) => {
            setRailId(null);
            setQuery(e.target.value);
          }}
        />
      </div>
      {known.length > 0 && (
        <fieldset className="mutagfilter" aria-label="Show only tracks tagged">
          {known.map((tag) => (
            <button
              key={tag}
              type="button"
              aria-pressed={picked.includes(tag)}
              className={`mutag mutagpick${picked.includes(tag) ? " on" : ""}`}
              onClick={() => toggleTag(tag)}
            >
              <TagIcon size={12} /> {tag}
            </button>
          ))}
        </fieldset>
      )}
      <fieldset className="mumseg musort" aria-label="Sort the library by">
        {SORTS.map((s) => (
          <button
            key={s.id}
            type="button"
            aria-pressed={sort === s.id}
            className={sort === s.id ? "on" : ""}
            onClick={() => setSort(s.id)}
          >
            {s.label}
          </button>
        ))}
      </fieldset>
      {failed && (
        <p className="munote" role="alert">
          {failed}
        </p>
      )}
      {sort === "tag" ? (
        groupByTag(shown).map(([tag, group]) => (
          <section key={tag || "untagged"} className="mutaggroup" aria-label={tag || "untagged"}>
            <div className="musect mutaghead">{tag || "untagged"}</div>
            <div className="murows">{group.map((t) => row(t, tag))}</div>
          </section>
        ))
      ) : (
        <div className="murows">{sortTracks(shown, sort).map((t) => row(t, ""))}</div>
      )}
      {shown.length === 0 && (
        <div className="muempty">
          No tracks match.{" "}
          <button
            type="button"
            className="mulink"
            onClick={() => {
              setQuery("");
              setPickedTags([]);
            }}
          >
            Clear the search and filters
          </button>
        </div>
      )}
      {editing && (
        <TrackFileSheet
          track={editing}
          known={known}
          onClose={() => setEditing(null)}
          onSaved={(t) => {
            onFiled(t);
            setEditing(null);
          }}
        />
      )}
      {sharing && <TrackShareSheet track={sharing} onClose={() => setSharing(null)} />}
    </>
  );
}

/** A row's play button, wearing the track's cover when it has one. */
function PlayButton({
  track,
  playing,
  label,
  onClick,
}: {
  track: GeneratedMusicOut;
  playing: boolean;
  label: string;
  onClick: () => void;
}): ReactNode {
  const cover = useCoverUrl(track);
  return (
    <button
      type="button"
      className={`mupp sm${cover ? " mucovered" : ""}`}
      style={cover ? { backgroundImage: `url(${cover})` } : undefined}
      onClick={onClick}
      aria-label={label}
    >
      {playing ? <PauseIcon size={16} /> : <PlayIcon size={16} />}
    </button>
  );
}

function cleanTag(raw: string): string {
  return raw.split(/\s+/).filter(Boolean).join(" ").toLowerCase().slice(0, TAG_MAX);
}

/** Name and tags for one track. The name may be left blank, which names it from its style. */
function TrackFileSheet({
  track,
  known,
  onClose,
  onSaved,
}: {
  track: GeneratedMusicOut;
  known: string[];
  onClose: () => void;
  onSaved: (t: GeneratedMusicOut) => void;
}): ReactNode {
  const [title, setTitle] = useState(track.title);
  const [tags, setTags] = useState<string[]>(track.tags);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const full = tags.length >= TAGS_MAX;
  const offered = known.filter((k) => !tags.includes(k));

  function add(raw: string): void {
    const tag = cleanTag(raw);
    if (tag && !tags.includes(tag) && !full) setTags([...tags, tag]);
    setDraft("");
  }

  async function save(): Promise<void> {
    // A tag typed but not yet added is meant, so it is kept.
    const pending = cleanTag(draft);
    const all = pending && !tags.includes(pending) && !full ? [...tags, pending] : tags;
    setBusy(true);
    setError(null);
    try {
      onSaved(await api.fileGeneratedMusic(track.id, { title: title.trim(), tags: all }));
    } catch {
      setError("Couldn't save. Try again.");
      setBusy(false);
    }
  }

  return (
    <Sheet title="Name & tags" onClose={onClose}>
      <div className="mufile">
        <label className="musheet-label" htmlFor="mufile-name">
          name
        </label>
        <input
          id="mufile-name"
          className="movetask-input"
          value={title}
          maxLength={TITLE_MAX}
          placeholder={trackName({ title: "", prompt: track.prompt })}
          onChange={(e) => setTitle(e.target.value)}
        />
        <div className="musheet-label">tags</div>
        <div className="mutagedit">
          {tags.map((tag) => (
            <button
              key={tag}
              type="button"
              className="mutag muowntag mutagx"
              aria-label={`Remove tag ${tag}`}
              onClick={() => setTags(tags.filter((x) => x !== tag))}
            >
              {tag} ×
            </button>
          ))}
          {tags.length === 0 && <span className="munote">No tags yet.</span>}
        </div>
        <div className="movetask-new">
          <input
            className="movetask-input"
            value={draft}
            maxLength={TAG_MAX}
            disabled={full}
            placeholder={full ? `Up to ${TAGS_MAX} tags` : "Add a tag, like boss fight"}
            aria-label="New tag"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === ",") {
                e.preventDefault();
                add(draft);
              }
            }}
          />
          <button
            type="button"
            className="movetask-create"
            disabled={!cleanTag(draft) || full}
            onClick={() => add(draft)}
          >
            Add
          </button>
        </div>
        {offered.length > 0 && !full && (
          <div className="mutagedit" aria-label="Your other tags">
            {offered.map((tag) => (
              <button
                key={tag}
                type="button"
                className="mutag mutagadd"
                aria-label={`Add tag ${tag}`}
                onClick={() => add(tag)}
              >
                + {tag}
              </button>
            ))}
          </div>
        )}
        {error && (
          <p className="munote" role="alert">
            {error}
          </p>
        )}
        <button
          type="button"
          className="movetask-create mufile-save"
          disabled={busy}
          onClick={() => void save()}
        >
          {busy ? "Saving…" : "Save"}
        </button>
      </div>
      <button type="button" className="movetask-cancel" onClick={onClose}>
        Cancel
      </button>
    </Sheet>
  );
}

async function copyText(value: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(value);
    return true;
  } catch {
    return false;
  }
}

type ShareState =
  | { phase: "making" }
  | { phase: "ready"; item: ShareItem }
  | { phase: "failed"; message: string };

/** A track's JShare link: made (or the one already out found) as the sheet opens, then copied
 *  or handed to the phone's share sheet. It lives in JShare, where it is unpublished. */
export function TrackShareSheet({
  track,
  onClose,
}: {
  track: GeneratedMusicOut;
  onClose: () => void;
}): ReactNode {
  const [state, setState] = useState<ShareState>({ phase: "making" });
  const [status, setStatus] = useState("");

  // The server makes one link per track even for two shares at once, so a second run of this
  // (StrictMode) hands back the same link.
  useEffect(() => {
    let stale = false;
    api.shareGeneratedMusic(track.id).then(
      (item) => !stale && setState({ phase: "ready", item }),
      () => !stale && setState({ phase: "failed", message: "Couldn't make the link." }),
    );
    return () => {
      stale = true;
    };
  }, [track.id]);

  async function send(url: string): Promise<void> {
    if (typeof navigator.share === "function") {
      try {
        await navigator.share({ title: trackName(track), url });
        return;
      } catch {
        // A canceled share sheet is not an error; fall back to the clipboard.
      }
    }
    setStatus((await copyText(url)) ? "Link copied" : "Couldn't copy. Select the link instead.");
  }

  return (
    <Sheet title="Share track" onClose={onClose}>
      <div className="mufile">
        <div className="mures-title">{trackName(track)}</div>
        {state.phase === "making" && <p className="munote">Making the link…</p>}
        {state.phase === "failed" && (
          <p className="munote" role="alert">
            {state.message}
          </p>
        )}
        {state.phase === "ready" &&
          (state.item.url ? (
            <>
              <input
                className="movetask-input mushareurl"
                readOnly
                value={state.item.url}
                aria-label="Share link"
                onFocus={(e) => e.currentTarget.select()}
              />
              <div className="muacts">
                <button
                  type="button"
                  className="muact"
                  onClick={() =>
                    void copyText(state.item.url).then((ok) =>
                      setStatus(ok ? "Link copied" : "Couldn't copy. Select the link instead."),
                    )
                  }
                >
                  <CopyIcon size={15} /> Copy link
                </button>
                <button type="button" className="muact" onClick={() => void send(state.item.url)}>
                  <SendIcon size={15} /> Send
                </button>
              </div>
              <p className="munote">
                Anyone with the link can play and download it. Unpublish it from JShare.
              </p>
            </>
          ) : (
            <p className="munote">
              It's in JShare, but this box has no public address yet, so there's no link to send.
            </p>
          ))}
        {status && (
          <p className="munote" aria-live="polite">
            {status}
          </p>
        )}
      </div>
      <button type="button" className="movetask-cancel" onClick={onClose}>
        Done
      </button>
    </Sheet>
  );
}
