// Card values (docs/plans/CARD_VALUES_PLAN.md W3, mocks 1–2 in docs/mocks/card-values/): film
// a stack of trading cards sliding past the camera, or take photos, and the box finds each
// card, reads it, prices it and asks only about the ones it isn't sure of. A stack becomes a
// public showcase page (mock 3) at a JShare link the owner can rebuild or turn off.
//
// Record-then-process: the phone's own camera records the clip, so nothing here holds the
// camera open. The scan runs on the box as a background job; the stack view polls until it
// lands.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type CardAnswer,
  type CardCondition,
  type CardMatch,
  type CardStack,
  type CardUpload,
  type StackCard,
  type TraceStep,
  api,
  cardCropUrl,
  stackShareLink,
} from "../api/client";
import { Dialog } from "../components/Dialog";
import { Sheet } from "../components/Sheet";
import {
  CameraIcon,
  ChevronLeftIcon,
  CopyIcon,
  ExternalLinkIcon,
  ImageIcon,
  LayersIcon,
  RefreshIcon,
  TrashIcon,
  UploadIcon,
  VideoIcon,
} from "../components/icons";
import { ScanSteps, foundSoFar, nowLine, stepsFor } from "./CardScanSteps";
import "./cards.css";

// Quick enough that the scan's thinking reads as it is written; the box stores it about once a
// second.
const POLL_MS = 2000;
const COPIED_MS = 2000;
const MAX_PHOTOS = 30;

export interface CardsDeps {
  list: () => Promise<CardStack[]>;
  get: (id: string) => Promise<CardStack>;
  upload: (
    file: File,
    onProgress: (sent: number, total: number) => void,
    signal?: AbortSignal,
  ) => Promise<CardUpload>;
  create: (uploads: { sha256: string; media_type: string }[], title?: string) => Promise<CardStack>;
  rename: (id: string, title: string) => Promise<CardStack>;
  rescan: (id: string) => Promise<CardStack>;
  answer: (stackId: string, cardId: string, answer: CardAnswer) => Promise<StackCard>;
  share: (id: string) => Promise<CardStack>;
  unshare: (id: string) => Promise<CardStack>;
  remove: (id: string) => Promise<void>;
}

const LIVE: CardsDeps = {
  list: api.cardStacks,
  get: api.cardStack,
  upload: api.cardsUpload,
  create: api.cardStackCreate,
  rename: api.cardStackRename,
  rescan: api.cardStackRescan,
  answer: api.cardAnswer,
  share: api.cardStackShare,
  unshare: api.cardStackUnshare,
  remove: api.cardStackDelete,
};

const CONDITIONS: { code: CardCondition; label: string }[] = [
  { code: "NM", label: "Near mint" },
  { code: "LP", label: "Lightly played" },
  { code: "MP", label: "Moderately played" },
  { code: "HP", label: "Heavily played" },
];

export function money(value: number | null, currency: string | null): string {
  if (value === null) return "no price";
  const sign = currency === "EUR" ? "€" : currency === "USD" || currency === null ? "$" : "";
  return `${sign}${value.toFixed(2)}${sign ? "" : ` ${currency}`}`;
}

function fmtDate(iso: string): string {
  const d = new Date(iso);
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    ...(sameYear ? {} : { year: "numeric" }),
  });
}

function errText(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.message && !err.message.startsWith("Request failed")) {
    return err.message;
  }
  return fallback;
}

function cardName(card: StackCard): string {
  return card.match?.name ?? card.name;
}

function setLine(card: StackCard): string {
  const m = card.match;
  if (m) {
    const total = m.set_total ? `/${m.set_total}` : "";
    return [m.set_name, `${m.number}${total}`].filter(Boolean).join(" · ");
  }
  return [card.set_name, card.number].filter(Boolean).join(" · ") || "not matched yet";
}

function candidateLabel(m: CardMatch): string {
  const total = m.set_total ? `/${m.set_total}` : "";
  return `${m.number}${total} · ${m.set_name}`;
}

/** The stack's one-line summary: how many cards, from what, and how many to check. */
export function stackSummary(stack: CardStack): string {
  if (stack.status === "scanning") return "Reading the cards…";
  if (stack.status === "failed") return "The scan stopped";
  const from = stack.source_kind === "video" ? "a video" : "photos";
  const cards = `${stack.card_count} card${stack.card_count === 1 ? "" : "s"} from ${from}`;
  if (stack.open_questions === 0) return cards;
  return `${cards} · ${stack.open_questions} to check`;
}

function Crop({ stackId, card, big = false }: { stackId: string; card: StackCard; big?: boolean }) {
  return (
    <span className={big ? "cv-crop cv-crop-big" : "cv-crop"}>
      {card.crop_sha256 ? (
        <img src={cardCropUrl(stackId, card.crop_sha256)} alt={cardName(card)} loading="lazy" />
      ) : (
        <LayersIcon size={big ? 32 : 16} />
      )}
    </span>
  );
}

type Upload = { label: string; sent: number; total: number; ctl: AbortController };

interface Props {
  /** Injectable for tests; defaults to the live API client. */
  deps?: CardsDeps;
}

export function CardsScreen({ deps = LIVE }: Props) {
  const [stacks, setStacks] = useState<CardStack[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [upload, setUpload] = useState<Upload | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setStacks(await deps.list());
      setLoadFailed(false);
    } catch {
      setLoadFailed(true);
    }
  }, [deps]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function send(files: File[]) {
    if (files.length === 0) return;
    const videos = files.filter((f) => f.type.startsWith("video/"));
    const photos = files.filter((f) => f.type.startsWith("image/"));
    setProblem(null);
    if (videos.length + photos.length !== files.length) {
      setProblem("Only videos and photos can be scanned.");
      return;
    }
    if (videos.length > 0 && files.length > 1) {
      setProblem("Scan one video on its own, or only photos.");
      return;
    }
    if (photos.length > MAX_PHOTOS) {
      setProblem(`Up to ${MAX_PHOTOS} photos at a time.`);
      return;
    }
    const ctl = new AbortController();
    const total = files.reduce((n, f) => n + f.size, 0);
    const label = videos.length ? "Sending the video" : `Sending ${files.length} photo(s)`;
    setUpload({ label, sent: 0, total, ctl });
    try {
      const sent: { sha256: string; media_type: string }[] = [];
      let before = 0;
      for (const file of files) {
        const done = await deps.upload(
          file,
          (n) => setUpload({ label, sent: before + n, total, ctl }),
          ctl.signal,
        );
        before += file.size;
        sent.push({ sha256: done.sha256, media_type: done.media_type });
      }
      const stack = await deps.create(sent);
      setStacks((old) => [stack, ...(old ?? [])]);
      setOpenId(stack.id);
    } catch (err) {
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        setProblem(errText(err, "That didn't reach the box. Try again."));
      }
    } finally {
      setUpload(null);
    }
  }

  if (openId) {
    return (
      <StackView
        deps={deps}
        stackId={openId}
        onBack={() => {
          setOpenId(null);
          void refresh();
        }}
      />
    );
  }

  return (
    <main className="screen-body cv-screen">
      <NewStack busy={upload !== null} onFiles={(f) => void send(f)} />
      {upload && (
        <div className="cv-panel" aria-live="polite">
          <div className="cv-row-between">
            <span>{upload.label}</span>
            <button type="button" className="cv-link" onClick={() => upload.ctl.abort()}>
              Cancel
            </button>
          </div>
          <div className="cv-bar">
            <span
              className="cv-bar-fill"
              style={{ width: `${upload.total ? (100 * upload.sent) / upload.total : 0}%` }}
            />
          </div>
        </div>
      )}
      {problem && (
        <p className="cv-problem" role="alert">
          {problem}
        </p>
      )}
      <h2 className="cv-h">Stacks</h2>
      {loadFailed && <p className="cv-muted">Couldn't load your stacks. Pull back in to retry.</p>}
      {stacks === null && !loadFailed && <p className="cv-muted">Loading…</p>}
      {stacks?.length === 0 && (
        <p className="cv-muted">
          No stacks yet. Record one above: the box finds every card in the clip and prices it.
        </p>
      )}
      {stacks?.map((s) => (
        <button key={s.id} type="button" className="cv-stack" onClick={() => setOpenId(s.id)}>
          <span className="cv-stack-txt">
            <span className="cv-stack-title">{s.title}</span>
            <span className="cv-muted">
              {fmtDate(s.created_at)} · {stackSummary(s)}
            </span>
          </span>
          <span className="cv-stack-side">
            {s.status === "ready" && (
              <span className="cv-price">{money(s.total_value, "USD")}</span>
            )}
            {s.share_url && <span className="cv-chip cv-chip-live">Shared</span>}
          </span>
        </button>
      ))}
    </main>
  );
}

function NewStack({ busy, onFiles }: { busy: boolean; onFiles: (files: File[]) => void }) {
  const video = useRef<HTMLInputElement>(null);
  const photo = useRef<HTMLInputElement>(null);
  const library = useRef<HTMLInputElement>(null);
  const take = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = "";
    onFiles(files);
  };
  return (
    <div className="cv-panel cv-new">
      <p className="cv-new-tip">
        Hold the phone over the table and slide the cards through one at a time, front side up. Slow
        is fine: the box keeps the sharpest moment of each.
      </p>
      <div className="cv-new-btns">
        <button
          type="button"
          className="cv-btn cv-btn-main"
          disabled={busy}
          onClick={() => video.current?.click()}
        >
          <VideoIcon size={20} /> Record a video
        </button>
        <button
          type="button"
          className="cv-btn"
          disabled={busy}
          onClick={() => photo.current?.click()}
        >
          <CameraIcon size={20} /> Photo
        </button>
        <button
          type="button"
          className="cv-btn"
          disabled={busy}
          onClick={() => library.current?.click()}
        >
          <UploadIcon size={20} /> Pick files
        </button>
      </div>
      <input
        ref={video}
        hidden
        type="file"
        accept="video/*"
        capture="environment"
        aria-label="Record a video"
        onChange={take}
      />
      <input
        ref={photo}
        hidden
        type="file"
        accept="image/*"
        capture="environment"
        aria-label="Take a photo"
        onChange={take}
      />
      <input
        ref={library}
        hidden
        type="file"
        accept="video/*,image/*"
        multiple
        aria-label="Pick a video or photos"
        onChange={take}
      />
    </div>
  );
}

function StackView({
  deps,
  stackId,
  onBack,
}: {
  deps: CardsDeps;
  stackId: string;
  onBack: () => void;
}) {
  const [stack, setStack] = useState<CardStack | null>(null);
  const [failed, setFailed] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [detail, setDetail] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<"delete" | "unshare" | "rescan" | null>(null);
  const [copied, setCopied] = useState(false);

  const load = useCallback(async () => {
    try {
      setStack(await deps.get(stackId));
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, [deps, stackId]);

  useEffect(() => {
    void load();
  }, [load]);

  const scanning = stack?.status === "scanning";
  useEffect(() => {
    if (!scanning) return;
    const t = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(t);
  }, [scanning, load]);

  async function act(run: () => Promise<CardStack | null>, fallback: string) {
    setBusy(true);
    setProblem(null);
    try {
      const next = await run();
      if (next) setStack(next);
    } catch (err) {
      setProblem(errText(err, fallback));
    } finally {
      setBusy(false);
    }
  }

  async function answer(card: StackCard, body: CardAnswer) {
    setBusy(true);
    setProblem(null);
    try {
      const saved = await deps.answer(stackId, card.id, body);
      // The card as saved at once; the totals and order follow from the reload.
      setStack((s) =>
        s ? { ...s, cards: s.cards.map((c) => (c.id === saved.id ? saved : c)) } : s,
      );
    } catch (err) {
      setProblem(errText(err, "That answer didn't save. Try again."));
      setBusy(false);
      return;
    }
    try {
      setStack(await deps.get(stackId));
    } catch {
      setProblem("Saved, but the totals didn't refresh. Pull back in to see them.");
    } finally {
      setBusy(false);
    }
  }

  if (failed && !stack) {
    return (
      <main className="screen-body cv-screen">
        <BackRow onBack={onBack} />
        <p className="cv-muted">Couldn't load this stack.</p>
      </main>
    );
  }
  if (!stack) {
    return (
      <main className="screen-body cv-screen">
        <BackRow onBack={onBack} />
        <p className="cv-muted">Loading…</p>
      </main>
    );
  }

  const kept = stack.cards.filter((c) => !c.removed);
  const setAside = stack.cards.filter((c) => c.removed);
  const questions = kept.filter((c) => c.match === null && c.question && !c.rejected);
  const sure = kept.filter((c) => c.match !== null).length;
  const open = detail ? stack.cards.find((c) => c.id === detail) : undefined;
  const link = stack.share_url ? stackShareLink(stack.share_url) : null;
  const trace = stack.trace ?? [];
  const found = foundSoFar(trace);

  return (
    <main className="screen-body cv-screen">
      <BackRow onBack={onBack}>
        <button type="button" className="cv-title" onClick={() => setRenaming(stack.title)}>
          {stack.title}
        </button>
      </BackRow>

      {stack.status === "scanning" && (
        <div className="cv-panel cv-live">
          <div className="cv-scanning" aria-live="polite">
            <span className="cv-pulse" />
            <span>{nowLine(trace)}</span>
          </div>
          {found.length > 0 && (
            <p className="cv-muted">
              Found so far: <span className="cv-found">{found.join(" · ")}</span>
            </p>
          )}
          {trace.length > 0 ? (
            <ScanSteps steps={trace} live />
          ) : (
            <p className="cv-muted">
              A short clip takes a minute or two. Each step shows here as the box takes it.
            </p>
          )}
        </div>
      )}
      {stack.status === "scanning" && (
        <p className="cv-muted">
          Stuck for more than a few minutes?{" "}
          <button
            type="button"
            className="cv-link"
            disabled={busy}
            onClick={() => void act(() => deps.rescan(stackId), "Couldn't start it again.")}
          >
            Start it again
          </button>
        </p>
      )}
      {stack.status === "failed" && (
        <div className="cv-panel">
          <p className="cv-problem">The scan stopped: {stack.error ?? "no reason given"}.</p>
          <button
            type="button"
            className="cv-btn"
            disabled={busy}
            onClick={() => void act(() => deps.rescan(stackId), "Couldn't start the scan.")}
          >
            <RefreshIcon size={18} /> Scan again
          </button>
        </div>
      )}

      {stack.status === "ready" && (
        <>
          <div className="cv-panel cv-total">
            <span className="cv-total-n">{money(stack.total_value, "USD")}</span>
            <span className="cv-muted">
              {stackSummary(stack)}
              {sure === kept.length && kept.length > 0 ? " · all sure" : ""}
            </span>
            {kept.length > 0 && (
              <div className="cv-bar" aria-hidden="true">
                <span className="cv-bar-fill" style={{ width: `${(100 * sure) / kept.length}%` }} />
                <span
                  className="cv-bar-check"
                  style={{ width: `${(100 * questions.length) / kept.length}%` }}
                />
              </div>
            )}
          </div>

          {kept.length === 0 && (
            <p className="cv-muted">
              The box didn't find a card in this one. Try again a little slower, with the cards flat
              and the light on them.
            </p>
          )}

          {questions.map((card) => (
            <div key={card.id} className="cv-panel cv-ask">
              <Crop stackId={stackId} card={card} />
              <div className="cv-ask-body">
                <p className="cv-ask-q">
                  <strong>Which {card.name} is this?</strong>{" "}
                  {card.number ? `The number reads ${card.number}; ` : ""}
                  {card.question}.
                </p>
                <div className="cv-chips">
                  {card.candidates.slice(0, 4).map((m) => (
                    <button
                      key={m.catalog_id}
                      type="button"
                      className="cv-choice"
                      disabled={busy}
                      onClick={() => void answer(card, { catalog_id: m.catalog_id })}
                    >
                      {candidateLabel(m)}
                      {m.price ? ` · ${money(m.price.market, m.price.currency)}` : ""}
                    </button>
                  ))}
                  {card.candidates.length > 0 && (
                    <button
                      type="button"
                      className="cv-choice cv-choice-quiet"
                      disabled={busy}
                      onClick={() => void answer(card, { none_of_these: true })}
                    >
                      None of these
                    </button>
                  )}
                  <button
                    type="button"
                    className="cv-choice cv-choice-quiet"
                    onClick={() => setDetail(card.id)}
                  >
                    Look closer
                  </button>
                </div>
              </div>
            </div>
          ))}

          {kept.length > 0 && <h2 className="cv-h">Most valuable first</h2>}
          <div className="cv-list">
            {kept.map((card) => (
              <button
                key={card.id}
                type="button"
                className="cv-card"
                onClick={() => setDetail(card.id)}
              >
                <Crop stackId={stackId} card={card} />
                <span className="cv-card-txt">
                  <span className="cv-card-name">
                    {cardName(card)}
                    {card.condition !== "unknown" && (
                      <span className="cv-chip">{card.condition}</span>
                    )}
                  </span>
                  <span className="cv-muted">{setLine(card)}</span>
                </span>
                <span className={card.match ? "cv-price" : "cv-price cv-price-ask"}>
                  {card.match
                    ? money(card.value, card.currency)
                    : card.rejected
                      ? "no price"
                      : "check"}
                </span>
              </button>
            ))}
          </div>
          {setAside.length > 0 && (
            <p className="cv-muted">
              {setAside.length} set aside as not a card:{" "}
              {setAside.map((c, i) => (
                <span key={c.id}>
                  {i > 0 && ", "}
                  <button type="button" className="cv-link" onClick={() => setDetail(c.id)}>
                    {c.name}
                  </button>
                </span>
              ))}
            </p>
          )}

          <SharePanel
            link={link}
            busy={busy}
            copied={copied}
            onShare={() => void act(() => deps.share(stackId), "Couldn't make the page.")}
            onCopy={() => {
              if (!link) return;
              void (async () => {
                try {
                  await navigator.clipboard.writeText(link);
                  setCopied(true);
                  setTimeout(() => setCopied(false), COPIED_MS);
                } catch {
                  setProblem(
                    "Couldn't reach the clipboard — open the link and copy it from there.",
                  );
                }
              })();
            }}
            onUnshare={() => setConfirm("unshare")}
          />
        </>
      )}

      {stack.status !== "scanning" && trace.length > 0 && (
        <details className="cv-panel cv-trace" open={stack.status === "failed"}>
          <summary className="cv-trace-sum">How the box read them · {trace.length} steps</summary>
          <ScanSteps steps={trace} live={false} />
        </details>
      )}

      {problem && (
        <p className="cv-problem" role="alert">
          {problem}
        </p>
      )}

      <div className="cv-foot">
        {stack.status === "ready" ? (
          <button
            type="button"
            className="cv-link"
            disabled={busy}
            onClick={() => setConfirm("rescan")}
          >
            <RefreshIcon size={16} /> Scan again
          </button>
        ) : (
          <span />
        )}
        <button
          type="button"
          className="cv-link cv-link-danger"
          onClick={() => setConfirm("delete")}
        >
          <TrashIcon size={16} /> Delete stack
        </button>
      </div>

      {open && (
        <CardSheet
          stackId={stackId}
          card={open}
          steps={stepsFor(trace, open)}
          busy={busy}
          onClose={() => setDetail(null)}
          onAnswer={(body) => {
            void answer(open, body);
            if (body.catalog_id || body.removed !== undefined || body.none_of_these)
              setDetail(null);
          }}
        />
      )}

      {renaming !== null && (
        <Dialog
          title="Name this stack"
          tone="primary"
          confirmLabel="Save"
          confirmDisabled={!renaming.trim()}
          onCancel={() => setRenaming(null)}
          onConfirm={() => {
            const title = renaming.trim();
            setRenaming(null);
            void act(() => deps.rename(stackId, title), "Couldn't rename it.");
          }}
        >
          <input
            className="cv-input"
            value={renaming}
            maxLength={120}
            aria-label="Stack name"
            onChange={(e) => setRenaming(e.target.value)}
          />
        </Dialog>
      )}
      {confirm === "rescan" && (
        <Dialog
          title="Scan this stack again?"
          tone="primary"
          confirmLabel="Scan again"
          onCancel={() => setConfirm(null)}
          onConfirm={() => {
            setConfirm(null);
            void act(() => deps.rescan(stackId), "Couldn't start the scan.");
          }}
        >
          The box reads the clip from the start, and your answers about these cards start over.
        </Dialog>
      )}
      {confirm === "unshare" && (
        <Dialog
          title="Turn off the link?"
          confirmLabel="Turn off"
          onCancel={() => setConfirm(null)}
          onConfirm={() => {
            setConfirm(null);
            void act(() => deps.unshare(stackId), "Couldn't turn the link off.");
          }}
        >
          Anyone you sent it to sees nothing from now on. Making the page again gives a new link.
        </Dialog>
      )}
      {confirm === "delete" && (
        <Dialog
          title="Delete this stack?"
          confirmLabel="Delete"
          onCancel={() => setConfirm(null)}
          onConfirm={() => {
            setConfirm(null);
            void (async () => {
              try {
                await deps.remove(stackId);
                onBack();
              } catch (err) {
                setProblem(errText(err, "Couldn't delete it."));
              }
            })();
          }}
        >
          The cards, their pictures, the video or photos and the shared page all go.
        </Dialog>
      )}
    </main>
  );
}

function BackRow({ onBack, children }: { onBack: () => void; children?: React.ReactNode }) {
  return (
    <div className="cv-back">
      <button type="button" className="cv-link" onClick={onBack} aria-label="All stacks">
        <ChevronLeftIcon size={18} /> Stacks
      </button>
      {children}
    </div>
  );
}

function SharePanel({
  link,
  busy,
  copied,
  onShare,
  onCopy,
  onUnshare,
}: {
  link: string | null;
  busy: boolean;
  copied: boolean;
  onShare: () => void;
  onCopy: () => void;
  onUnshare: () => void;
}) {
  if (!link) {
    return (
      <div className="cv-panel cv-share">
        <p className="cv-muted">
          A page of these cards, most valuable first, at a link anyone can open. It shows the card
          pictures, names and prices, nothing else, and you can turn it off.
        </p>
        <button type="button" className="cv-btn cv-btn-main" disabled={busy} onClick={onShare}>
          <ImageIcon size={18} /> Make share page
        </button>
      </div>
    );
  }
  return (
    <div className="cv-panel cv-share">
      <span className="cv-chip cv-chip-live">Live</span>
      <span className="cv-share-url">{link}</span>
      <div className="cv-new-btns">
        <button type="button" className="cv-btn cv-btn-main" onClick={onCopy}>
          <CopyIcon size={18} /> {copied ? "Copied" : "Copy link"}
        </button>
        <a className="cv-btn" href={link} target="_blank" rel="noreferrer noopener">
          <ExternalLinkIcon size={18} /> Open
        </a>
      </div>
      <div className="cv-new-btns">
        <button type="button" className="cv-link" disabled={busy} onClick={onShare}>
          <RefreshIcon size={16} /> Update page
        </button>
        <button
          type="button"
          className="cv-link cv-link-danger"
          disabled={busy}
          onClick={onUnshare}
        >
          Turn off link
        </button>
      </div>
    </div>
  );
}

function CardSheet({
  stackId,
  card,
  steps,
  busy,
  onClose,
  onAnswer,
}: {
  stackId: string;
  card: StackCard;
  steps: TraceStep[];
  busy: boolean;
  onClose: () => void;
  onAnswer: (body: CardAnswer) => void;
}) {
  const others = card.candidates;
  return (
    <Sheet title={cardName(card)} onClose={onClose}>
      <div className="cv-sheet">
        <Crop stackId={stackId} card={card} big />
        <p className="cv-muted">{setLine(card)}</p>
        {card.match && (
          <p className="cv-sheet-value">
            {money(card.value, card.currency)}
            {card.match.price && card.condition !== "NM" && (
              <span className="cv-muted">
                {" "}
                · near mint {money(card.match.price.market, card.match.price.currency)}
              </span>
            )}
          </p>
        )}
        {!card.match && card.question && <p className="cv-ask-q">{card.question}.</p>}
        <p className="cv-muted">
          Read as “{card.name}”{card.number ? ` ${card.number}` : ""}
          {card.illustrator ? ` · illus. ${card.illustrator}` : ""}
          {card.hp ? ` · HP ${card.hp}` : ""}
          {card.first_edition ? " · 1st Edition" : ""}
        </p>

        <h3 className="cv-h">Condition</h3>
        <fieldset className="cv-seg" aria-label="Condition">
          {CONDITIONS.map((c) => (
            <button
              key={c.code}
              type="button"
              aria-pressed={card.condition === c.code}
              title={c.label}
              className={card.condition === c.code ? "cv-seg-on" : ""}
              disabled={busy}
              onClick={() => onAnswer({ condition: c.code })}
            >
              {c.code}
            </button>
          ))}
        </fieldset>
        {card.condition_notes && <p className="cv-muted">{card.condition_notes}</p>}

        {steps.length > 0 && (
          <>
            <h3 className="cv-h">How it read this card</h3>
            <ScanSteps steps={steps} live={false} />
          </>
        )}

        {others.length > 0 && (
          <>
            <h3 className="cv-h">{card.match ? "Or is it" : "Which printing?"}</h3>
            <div className="cv-chips">
              {others.map((m) => (
                <button
                  key={m.catalog_id}
                  type="button"
                  className="cv-choice"
                  disabled={busy}
                  onClick={() => onAnswer({ catalog_id: m.catalog_id })}
                >
                  {candidateLabel(m)}
                  {m.price ? ` · ${money(m.price.market, m.price.currency)}` : ""}
                </button>
              ))}
            </div>
          </>
        )}

        <div className="cv-new-btns">
          {card.match && (
            <button
              type="button"
              className="cv-link"
              disabled={busy}
              onClick={() => onAnswer({ none_of_these: true })}
            >
              Wrong card
            </button>
          )}
          {!card.match && card.candidates.length > 0 && (
            <button
              type="button"
              className="cv-link"
              disabled={busy}
              onClick={() => onAnswer({ none_of_these: true })}
            >
              None of these
            </button>
          )}
          <button
            type="button"
            className="cv-link cv-link-danger"
            disabled={busy}
            onClick={() => onAnswer({ removed: !card.removed })}
          >
            {card.removed ? "Put it back" : "Not a card"}
          </button>
        </div>
      </div>
    </Sheet>
  );
}
