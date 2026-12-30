// Card values (docs/plans/CARD_VALUES_PLAN.md W3, mocks 1–2 in docs/mocks/card-values/): film
// a stack of trading cards sliding past the camera, or take photos, and the box finds each
// card, reads it, prices it and asks only about the ones it isn't sure of. A stack becomes a
// public showcase page (mock 3) at a JShare link the owner can rebuild or turn off.
//
// Record-then-process: the phone's own camera records the clip, so nothing here holds the
// camera open. The scan runs on the box as a background job; the stack view polls until it
// lands.

import { useCallback, useEffect, useRef, useState } from "react";
import { Lightbox } from "../agent/views/Lightbox";
import {
  ApiError,
  type CardAnswer,
  type CardCondition,
  type CardFinish,
  type CardMatch,
  type CardPricesSettings,
  type CardStack,
  type CardUpload,
  type GeneratedVideoStatus,
  type GradeCompany,
  type StackCard,
  type TraceStep,
  api,
  cardCropUrl,
  cardSourceUrl,
  generatedVideoUrl,
  stackShareLink,
} from "../api/client";
import { Dialog } from "../components/Dialog";
import { Sheet } from "../components/Sheet";
import {
  CameraIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  CopyIcon,
  ExternalLinkIcon,
  ImageIcon,
  LayersIcon,
  PlayIcon,
  PlusIcon,
  RefreshIcon,
  TrashIcon,
  UploadIcon,
  VideoIcon,
} from "../components/icons";
import { ScanSteps, foundSoFar, nowLine, stepsFor } from "./CardScanSteps";
import { shownStep, useScanLive } from "./cardsLive";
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
  reel: (id: string) => Promise<CardStack>;
  reelStatus: (videoId: string) => Promise<GeneratedVideoStatus>;
  remove: (id: string) => Promise<void>;
  add: (id: string, uploads: UploadRef[]) => Promise<CardStack>;
  combine: (id: string, fromStackId: string) => Promise<CardStack>;
  deleteCard: (stackId: string, cardId: string) => Promise<CardStack>;
  reread: (stackId: string, cardId: string, upload?: UploadRef) => Promise<StackCard>;
  pricesKey: {
    get: () => Promise<CardPricesSettings>;
    set: (apiKey: string) => Promise<CardPricesSettings>;
    test: () => Promise<{ ok: boolean; detail: string }>;
  };
}

type UploadRef = { sha256: string; media_type: string };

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
  reel: api.cardStackReel,
  reelStatus: api.getGeneratedVideo,
  remove: api.cardStackDelete,
  add: api.cardStackAdd,
  combine: api.cardStackCombine,
  deleteCard: api.cardDelete,
  reread: api.cardReread,
  pricesKey: {
    get: api.getCardPricesSettings,
    set: api.updateCardPricesSettings,
    test: api.testCardPricesSettings,
  },
};

const COMPANIES: GradeCompany[] = ["PSA", "CGC", "BGS", "SGC"];
const FINISH_WORDS: Record<CardFinish, string> = {
  holo: "Holo",
  reverse_holo: "Reverse holo",
  non_holo: "Plain",
};
const GRADES = ["10", "9.5", "9", "8.5", "8", "7", "6", "5", "4", "3", "2", "1"];

/** "PSA 10", or null for a raw copy. */
export function gradeLabel(card: StackCard): string | null {
  return card.grade_company && card.grade ? `${card.grade_company} ${card.grade}` : null;
}

/** What the card would sell for slabbed at the grades a raw card is sent in hoping for. */
export function gradedHopes(card: StackCard): string | null {
  const graded = card.match?.graded ?? [];
  const parts = ["9", "10"].flatMap((g) => {
    const found = graded.find((p) => p.company === "PSA" && p.grade === g);
    return found ? [`PSA ${g} ${money(found.price, "USD")}`] : [];
  });
  return parts.length ? parts.join(" · ") : null;
}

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

// The box takes a read of one card over once it has gone this long without finishing.
const HUNG_MS = 2 * 60 * 1000;

/** Being read right now: a read past two minutes is one a restart cut short, and can be
 *  started again. */
export function readingNow(card: StackCard, now = Date.now()): boolean {
  if (!card.rereading) return false;
  const at = card.reread_at ? Date.parse(card.reread_at) : Number.NaN;
  return Number.isNaN(at) || now - at < HUNG_MS;
}

export function combineWords(from: CardStack, into: CardStack): string {
  const n = from.card_count;
  const cards = n === 1 ? "Its 1 card moves" : `Its ${n} cards move`;
  const parts = [
    n === 0
      ? `It has no cards, so “${from.title}” is just deleted.`
      : `${cards} here with your answers on them, and “${from.title}” is deleted.`,
  ];
  if (from.share_url) parts.push("Its share page is turned off.");
  if (into.share_url) parts.push("This stack's page shows the old cards until you update it.");
  return parts.join(" ");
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
type UploadMode = "stack" | "photo";

/** Files sent to the box one after another with one progress bar, for a new stack, cards
 *  added to one, or a new picture of one card. `run` resolves to what was stored, or null
 *  when the files were refused, the send failed (`problem` says why) or was canceled. */
function useUploads(deps: CardsDeps) {
  const [upload, setUpload] = useState<Upload | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function run(files: File[], mode: UploadMode): Promise<UploadRef[] | null> {
    if (files.length === 0) return null;
    const videos = files.filter((f) => f.type.startsWith("video/"));
    const photos = files.filter((f) => f.type.startsWith("image/"));
    setProblem(null);
    if (videos.length + photos.length !== files.length) {
      setProblem("Only videos and photos can be scanned.");
      return null;
    }
    if (mode === "photo" && (videos.length > 0 || files.length !== 1)) {
      setProblem("Take or pick one photo of the card.");
      return null;
    }
    if (videos.length > 0 && files.length > 1) {
      setProblem("Scan one video on its own, or only photos.");
      return null;
    }
    if (photos.length > MAX_PHOTOS) {
      setProblem(`Up to ${MAX_PHOTOS} photos at a time.`);
      return null;
    }
    const ctl = new AbortController();
    const total = files.reduce((n, f) => n + f.size, 0);
    const label = videos.length
      ? "Sending the video"
      : files.length === 1
        ? "Sending the photo"
        : `Sending ${files.length} photos`;
    setUpload({ label, sent: 0, total, ctl });
    try {
      const sent: UploadRef[] = [];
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
      return sent;
    } catch (err) {
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        setProblem(errText(err, "That didn't reach the box. Try again."));
      }
      return null;
    } finally {
      setUpload(null);
    }
  }

  return { upload, problem, setProblem, run };
}

function UploadBar({ upload }: { upload: Upload }) {
  return (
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
  );
}

interface Props {
  /** Injectable for tests; defaults to the live API client. */
  deps?: CardsDeps;
}

export function CardsScreen({ deps = LIVE }: Props) {
  const [stacks, setStacks] = useState<CardStack[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const uploads = useUploads(deps);
  const upload = uploads.upload;
  const [problem, setProblem] = useState<string | null>(null);
  const [keyOpen, setKeyOpen] = useState(false);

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
    setProblem(null);
    const refs = await uploads.run(files, "stack");
    if (!refs) return;
    try {
      const stack = await deps.create(refs);
      setStacks((old) => [stack, ...(old ?? [])]);
      setOpenId(stack.id);
    } catch (err) {
      setProblem(errText(err, "That didn't reach the box. Try again."));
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
      {upload && <UploadBar upload={upload} />}
      {(problem ?? uploads.problem) && (
        <p className="cv-problem" role="alert">
          {problem ?? uploads.problem}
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
      <button type="button" className="cv-link" onClick={() => setKeyOpen(true)}>
        Graded prices
      </button>
      {keyOpen && <PricesKeySheet deps={deps} onClose={() => setKeyOpen(false)} />}
    </main>
  );
}

/** The owner's PokemonPriceTracker key, which graded prices are asked for with. It is kept on
 *  the box and never comes back; Save & test spends two of the day's free credits. */
function PricesKeySheet({ deps, onClose }: { deps: CardsDeps; onClose: () => void }) {
  const [status, setStatus] = useState<CardPricesSettings | null>(null);
  const [key, setKey] = useState("");
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; detail: string } | null>(null);
  useEffect(() => {
    let stale = false;
    deps.pricesKey
      .get()
      .then((s) => {
        if (!stale) setStatus(s);
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, [deps]);

  function saveAndTest() {
    setTesting(true);
    setResult(null);
    const typed = key.trim();
    const saved = typed
      ? deps.pricesKey.set(typed).then((s) => {
          setStatus(s);
          setKey("");
        })
      : Promise.resolve();
    void saved
      .then(() => deps.pricesKey.test())
      .then(setResult)
      .catch(() => setResult({ ok: false, detail: "That didn't reach the box. Try again." }))
      .finally(() => setTesting(false));
  }

  function clear() {
    setResult(null);
    void deps.pricesKey
      .set("")
      .then(setStatus)
      .catch(() => setResult({ ok: false, detail: "That didn't reach the box. Try again." }));
  }

  return (
    <Sheet title="Graded prices" onClose={onClose}>
      <div className="cv-sheet">
        <p className="cv-muted">
          What a PSA, CGC, BGS or SGC slab of a card sells for comes from PokemonPriceTracker's
          record of sold slabs. Only the card's catalog number is sent. Its free plan covers about
          50 cards a day.
        </p>
        <p className="cv-muted">
          {status === null ? "…" : status.key_present ? "A key is saved." : "No key yet."}
        </p>
        <label className="cv-grade">
          API key
          <input
            className="cv-input"
            type="password"
            autoComplete="off"
            placeholder={status?.key_present ? "•••••• (saved)" : "From your account page"}
            value={key}
            onChange={(e) => setKey(e.target.value)}
          />
        </label>
        <div className="cv-new-btns">
          <button
            type="button"
            className="cv-btn"
            disabled={testing || (!key.trim() && !status?.key_present)}
            onClick={saveAndTest}
          >
            {testing ? "Testing…" : "Save & test"}
          </button>
          <button
            type="button"
            className="cv-link cv-link-danger"
            disabled={!status?.key_present}
            onClick={clear}
          >
            Clear
          </button>
        </div>
        <p className="cv-muted">
          Get a free key at{" "}
          <a href="https://www.pokemonpricetracker.com/api" target="_blank" rel="noreferrer">
            pokemonpricetracker.com
          </a>
          .
        </p>
        {result && (
          <output className={result.ok ? "cv-muted" : "cv-problem"}>{result.detail}</output>
        )}
      </div>
    </Sheet>
  );
}

function NewStack({
  busy,
  onFiles,
  tip = "Hold the phone over the table and slide the cards through one at a time, front side up. Slow is fine: the box keeps the sharpest moment of each.",
}: {
  busy: boolean;
  onFiles: (files: File[]) => void;
  tip?: string;
}) {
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
      <p className="cv-new-tip">{tip}</p>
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
  // The card a new picture is being sent for: its progress and error show on that card's
  // sheet alone, not on whichever card the sheet has been swiped to.
  const [photoFor, setPhotoFor] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<"delete" | "unshare" | "rescan" | "deleteCard" | null>(
    null,
  );
  const [copied, setCopied] = useState(false);
  const [sheet, setSheet] = useState<"add" | "combine" | null>(null);
  const [others, setOthers] = useState<CardStack[] | null>(null);
  const [combining, setCombining] = useState<CardStack | null>(null);
  const uploads = useUploads(deps);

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

  // Polled while the box is working on it: the whole stack, or one card read again.
  const scanning = stack?.status === "scanning" || !!stack?.cards.some((c) => readingNow(c));
  const scanLive = useScanLive(stackId, stack?.status === "scanning", stack?.scan_id);
  useEffect(() => {
    if (!scanning) return;
    const t = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(t);
  }, [scanning, load]);

  async function addCards(files: File[]) {
    const refs = await uploads.run(files, "stack");
    if (!refs) return;
    setSheet(null);
    await act(() => deps.add(stackId, refs), "Couldn't add those cards.");
  }

  async function openCombine() {
    setSheet("combine");
    setOthers(null);
    try {
      const all = await deps.list();
      setOthers(all.filter((s) => s.id !== stackId && s.status !== "scanning"));
    } catch {
      setOthers([]);
      setProblem("Couldn't load your other stacks.");
    }
  }

  async function reread(card: StackCard, file?: File) {
    let ref: UploadRef | undefined;
    if (file) {
      setPhotoFor(card.id);
      const refs = await uploads.run([file], "photo");
      if (!refs) return;
      ref = refs[0];
    }
    setBusy(true);
    setProblem(null);
    try {
      const saved = await deps.reread(stackId, card.id, ref);
      setStack((s) =>
        s ? { ...s, cards: s.cards.map((c) => (c.id === saved.id ? saved : c)) } : s,
      );
    } catch (err) {
      setProblem(errText(err, "Couldn't start reading it again."));
    } finally {
      setBusy(false);
    }
  }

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
            <ScanSteps steps={trace} live thinking={(i) => shownStep(scanLive.steps.get(i))} />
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
                    {gradeLabel(card) ? (
                      <span className="cv-chip cv-chip-slab">{gradeLabel(card)}</span>
                    ) : (
                      card.condition !== "unknown" && (
                        <span className="cv-chip">{card.condition}</span>
                      )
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

          <ReelPanel
            videoId={stack.reel_video_id ?? null}
            offPage={!!link && stack.shared_reel_video_id !== stack.reel_video_id}
            busy={busy}
            status={deps.reelStatus}
            onMake={() => void act(() => deps.reel(stackId), "Couldn't start the reel.")}
          />

          <SharePanel
            link={link}
            stale={!!stack.share_stale}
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

      {stack.status !== "scanning" && (
        <div className="cv-foot">
          <button
            type="button"
            className="cv-link"
            disabled={busy}
            onClick={() => {
              uploads.setProblem(null);
              setSheet("add");
            }}
          >
            <PlusIcon size={16} /> Add cards
          </button>
          <button
            type="button"
            className="cv-link"
            disabled={busy}
            onClick={() => void openCombine()}
          >
            <LayersIcon size={16} /> Combine with another stack
          </button>
        </div>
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
          neighbors={neighbors(kept, open)}
          onGo={(id) => setDetail(id)}
          steps={stepsFor(trace, open)}
          onReread={(file) => void reread(open, file)}
          uploading={photoFor === open.id ? uploads.upload : null}
          uploadProblem={photoFor === open.id ? uploads.problem : null}
          onDelete={() => setConfirm("deleteCard")}
          busy={busy}
          onClose={() => setDetail(null)}
          onAnswer={(body) => {
            void answer(open, body);
            if (body.catalog_id || body.removed !== undefined || body.none_of_these)
              setDetail(null);
          }}
        />
      )}

      {sheet === "add" && (
        <Sheet title="Add cards" onClose={() => setSheet(null)}>
          <div className="cv-sheet">
            <NewStack
              busy={uploads.upload !== null}
              onFiles={(f) => void addCards(f)}
              tip="Only the new cards are read. The ones already here, and your answers on them, stay as they are."
            />
            {uploads.upload && <UploadBar upload={uploads.upload} />}
            {uploads.problem && (
              <p className="cv-problem" role="alert">
                {uploads.problem}
              </p>
            )}
          </div>
        </Sheet>
      )}
      {sheet === "combine" && (
        <Sheet title="Combine with another stack" onClose={() => setSheet(null)}>
          <div className="cv-sheet">
            <p className="cv-muted">
              Pick a stack to move into this one. Its cards come with your answers on them, and then
              it's deleted.
            </p>
            {others === null && <p className="cv-muted">Loading…</p>}
            {others?.length === 0 && <p className="cv-muted">There's no other stack to combine.</p>}
            {others?.map((s) => (
              <button
                key={s.id}
                type="button"
                className="cv-stack"
                onClick={() => {
                  setSheet(null);
                  setCombining(s);
                }}
              >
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
          </div>
        </Sheet>
      )}
      {combining && (
        <Dialog
          title={`Combine “${combining.title}” into this stack?`}
          tone="primary"
          confirmLabel="Combine"
          onCancel={() => setCombining(null)}
          onConfirm={() => {
            const from = combining;
            setCombining(null);
            void act(() => deps.combine(stackId, from.id), "Couldn't combine them.");
          }}
        >
          {combineWords(combining, stack)}
        </Dialog>
      )}
      {confirm === "deleteCard" && open && (
        <Dialog
          title={`Delete ${cardName(open)}?`}
          confirmLabel="Delete card"
          onCancel={() => setConfirm(null)}
          onConfirm={() => {
            setConfirm(null);
            setDetail(null);
            void act(() => deps.deleteCard(stackId, open.id), "Couldn't delete that card.");
          }}
        >
          For a card you no longer have, like one you sold or gave away. It leaves the stack and its
          total, and won't come back if you scan the stack again.
        </Dialog>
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
          The box reads every clip and photo from the start. Cards you answered about keep your
          answers, and cards you deleted stay out.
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

const REEL_POLL_MS = 3000;

/** The stack's narrated reel: made on the box's video renderer, followed while it renders,
 *  then played here. The share page carries the newest one once it is rebuilt. */
function ReelPanel({
  videoId,
  offPage,
  busy,
  status,
  onMake,
}: {
  videoId: string | null;
  /** The stack is shared and its page doesn't carry this reel. */
  offPage: boolean;
  busy: boolean;
  status: (videoId: string) => Promise<GeneratedVideoStatus>;
  onMake: () => void;
}) {
  const [video, setVideo] = useState<GeneratedVideoStatus | null>(null);
  const [gone, setGone] = useState(false);
  useEffect(() => {
    setVideo(null);
    setGone(false);
    if (!videoId) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const got = await status(videoId);
        if (!live) return;
        setVideo(got);
        if (got.status === "rendering") timer = setTimeout(() => void poll(), REEL_POLL_MS);
      } catch (err) {
        if (!live) return;
        // The video was deleted (from its chat): there is no reel to wait on.
        if (err instanceof ApiError && err.status === 404) setGone(true);
        // A missed poll (the phone asleep, the box restarting) is tried again, not shown.
        else timer = setTimeout(() => void poll(), REEL_POLL_MS);
      }
    };
    void poll();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [videoId, status]);

  const rendering = !!videoId && !gone && (video === null || video.status === "rendering");
  if (!videoId || gone || video?.status === "failed") {
    return (
      <div className="cv-panel cv-reel">
        {video?.status === "failed" ? (
          <p className="cv-stale">The reel didn't finish{video.error ? `: ${video.error}` : "."}</p>
        ) : (
          <p className="cv-muted">
            A short narrated video counting down to the most valuable card, to show someone or put
            on the share page.
          </p>
        )}
        <button type="button" className="cv-btn cv-btn-main" disabled={busy} onClick={onMake}>
          <PlayIcon size={18} /> {video?.status === "failed" ? "Try again" : "Make reel"}
        </button>
      </div>
    );
  }
  if (rendering) {
    const pct = Math.round((video?.progress ?? 0) * 100);
    return (
      <div className="cv-panel cv-reel">
        <output className="cv-muted">Rendering the reel… {pct}%</output>
        {/* biome-ignore lint/a11y/useFocusableInteractive: a progressbar announces progress; it isn't operated. */}
        <div
          className="cv-bar"
          role="progressbar"
          aria-label="Reel"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={pct}
        >
          <div className="cv-bar-fill" style={{ width: `${pct}%` }} />
        </div>
      </div>
    );
  }
  return (
    <div className="cv-panel cv-reel">
      {/* biome-ignore lint/a11y/useMediaCaption: the narration is shown as captions in the frame */}
      <video
        className="cv-reel-video"
        src={generatedVideoUrl(videoId)}
        controls
        playsInline
        preload="metadata"
        aria-label="The stack's reel"
      />
      {offPage && (
        <p className="cv-stale">
          The share page doesn't have this reel yet. Update page below adds it.
        </p>
      )}
      <button type="button" className="cv-link" disabled={busy} onClick={onMake}>
        <RefreshIcon size={16} /> Make it again
      </button>
    </div>
  );
}

function SharePanel({
  link,
  stale,
  busy,
  copied,
  onShare,
  onCopy,
  onUnshare,
}: {
  link: string | null;
  stale: boolean;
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
      {stale && (
        <p className="cv-stale">
          You've changed this stack since the page was made. Update page to show the changes at the
          same link.
        </p>
      )}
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

/** Raw, or the slab it is in: a company, then its grade. A graded copy is valued at what that
 *  grade has sold for, and has no price at all when none has, never its raw one. */
function GradePicker({
  card,
  busy,
  onAnswer,
}: {
  card: StackCard;
  busy: boolean;
  onAnswer: (body: CardAnswer) => void;
}) {
  const [company, setCompany] = useState<GradeCompany | null>(card.grade_company ?? null);
  // Back in step with what the box saved whenever the card comes back, a refused answer too.
  // biome-ignore lint/correctness/useExhaustiveDependencies: card.grade is the resync cue
  useEffect(() => setCompany(card.grade_company ?? null), [card.grade_company, card.grade, card]);
  const label = gradeLabel(card);
  const sold = card.match?.graded?.find(
    (p) => p.company === card.grade_company && p.grade === card.grade,
  );
  const hopes = label === null ? gradedHopes(card) : null;
  const asked = card.match?.graded_at != null;
  return (
    <>
      <h3 className="cv-h">Graded</h3>
      <fieldset className="cv-seg" aria-label="Grading company">
        <button
          type="button"
          aria-pressed={company === null}
          className={company === null ? "cv-seg-on" : ""}
          disabled={busy}
          onClick={() => {
            setCompany(null);
            if (label !== null) onAnswer({ raw: true });
          }}
        >
          Raw
        </button>
        {COMPANIES.map((c) => (
          <button
            key={c}
            type="button"
            aria-pressed={company === c}
            className={company === c ? "cv-seg-on" : ""}
            disabled={busy}
            onClick={() => {
              setCompany(c);
              // Moving a graded card to another company keeps its grade.
              if (card.grade) onAnswer({ grade_company: c, grade: card.grade });
            }}
          >
            {c}
          </button>
        ))}
      </fieldset>
      {company !== null && (
        <label className="cv-grade">
          Grade on the label
          <select
            aria-label="Grade"
            value={card.grade_company === company ? (card.grade ?? "") : ""}
            disabled={busy}
            onChange={(e) => {
              if (e.target.value) onAnswer({ grade_company: company, grade: e.target.value });
            }}
          >
            <option value="">Pick the grade</option>
            {GRADES.map((g) => (
              <option key={g} value={g}>
                {company} {g}
              </option>
            ))}
          </select>
        </label>
      )}
      {label !== null && sold && (
        <p className="cv-muted">
          {label} sells for {money(sold.price, "USD")}, from {sold.sales} sold{" "}
          {sold.sales === 1 ? "slab" : "slabs"}.
        </p>
      )}
      {label !== null && !sold && (
        <p className="cv-muted">
          {asked
            ? `No ${label} sales on record, so it has no price rather than a guess.`
            : "Graded prices need your PokemonPriceTracker key: add it under Graded prices on the Card values screen."}
        </p>
      )}
      {hopes && <p className="cv-muted">Graded copies sell for {hopes}.</p>}
    </>
  );
}

/** The cards before and after `card` in the list as shown (most valuable first), for the
 *  sheet's swipe; a set-aside card is in no list, so it has neither. */
function neighbors(
  list: StackCard[],
  card: StackCard,
): { prev: StackCard | null; next: StackCard | null; at: number; of: number } | null {
  const i = list.findIndex((c) => c.id === card.id);
  if (i < 0 || list.length < 2) return null;
  return { prev: list[i - 1] ?? null, next: list[i + 1] ?? null, at: i + 1, of: list.length };
}

// A sideways drag this far, and clearly more sideways than down, pages the sheet: shorter is
// a wobble on the way to a tap, and a steep one is the sheet's own scroll.
const SWIPE_PX = 60;

function CardSheet({
  stackId,
  card,
  neighbors: near,
  onGo,
  steps,
  busy,
  onClose,
  onAnswer,
  onReread,
  onDelete,
  uploading,
  uploadProblem,
}: {
  stackId: string;
  card: StackCard;
  neighbors: ReturnType<typeof neighbors>;
  onGo: (cardId: string) => void;
  steps: TraceStep[];
  busy: boolean;
  onReread: (file?: File) => void;
  onDelete: () => void;
  uploading: Upload | null;
  uploadProblem: string | null;
  onClose: () => void;
  onAnswer: (body: CardAnswer) => void;
}) {
  const others = card.candidates;
  const picture = useRef<HTMLInputElement>(null);
  // Which of the sheet's pictures is open full screen.
  const [zoom, setZoom] = useState<"crop" | "source" | null>(null);
  const touch = useRef<{ x: number; y: number } | null>(null);
  const body = useRef<HTMLDivElement>(null);
  const prevBtn = useRef<HTMLButtonElement>(null);
  const nextBtn = useRef<HTMLButtonElement>(null);
  // A paged-to card opens unzoomed and at its top, not partway down where the last one was.
  // biome-ignore lint/correctness/useExhaustiveDependencies: card.id is the cue
  useEffect(() => {
    setZoom(null);
    body.current?.closest(".sheet")?.scrollTo?.(0, 0);
  }, [card.id]);
  // A chevron that just went disabled at the end of the list would drop focus to the page.
  // biome-ignore lint/correctness/useExhaustiveDependencies: card.id is the cue
  useEffect(() => {
    const focused = document.activeElement;
    if (focused === nextBtn.current && !near?.next) prevBtn.current?.focus();
    if (focused === prevBtn.current && !near?.prev) nextBtn.current?.focus();
  }, [card.id]);
  const go = (to: StackCard | null | undefined) => {
    if (to) onGo(to.id);
  };
  return (
    <Sheet title={cardName(card)} onClose={onClose}>
      <div
        ref={body}
        className="cv-sheet"
        onTouchStart={(e) => {
          const t = e.touches[0];
          const target = e.target as Element | null;
          // A drag in a form control, or one selecting text, is not a page turn.
          if (
            target?.closest?.("input, select, textarea") ||
            (window.getSelection?.()?.toString() ?? "") !== ""
          ) {
            touch.current = null;
            return;
          }
          // The zoomed picture pans with one finger; its touches are not the sheet's.
          touch.current =
            !zoom && t && e.touches.length === 1 ? { x: t.clientX, y: t.clientY } : null;
        }}
        onTouchEnd={(e) => {
          const from = touch.current;
          const t = e.changedTouches[0];
          touch.current = null;
          if (!from || !t || !near) return;
          const dx = t.clientX - from.x;
          const dy = t.clientY - from.y;
          if (Math.abs(dx) < SWIPE_PX || Math.abs(dx) < 1.5 * Math.abs(dy)) return;
          go(dx < 0 ? near.next : near.prev);
        }}
      >
        {near && (
          <div className="cv-pager">
            <button
              ref={prevBtn}
              type="button"
              className="cv-link"
              disabled={!near.prev}
              onClick={() => go(near.prev)}
              aria-label="Previous card"
            >
              <ChevronLeftIcon size={18} />
            </button>
            <span className="cv-muted">
              {near.at} of {near.of}
            </span>
            <button
              ref={nextBtn}
              type="button"
              className="cv-link"
              disabled={!near.next}
              onClick={() => go(near.next)}
              aria-label="Next card"
            >
              <ChevronRightIcon size={18} />
            </button>
          </div>
        )}
        {card.crop_sha256 ? (
          <button
            type="button"
            className="cv-crop-btn"
            onClick={() => setZoom("crop")}
            aria-label={`Zoom in on ${cardName(card)}`}
          >
            <Crop stackId={stackId} card={card} big />
          </button>
        ) : (
          <Crop stackId={stackId} card={card} big />
        )}
        {zoom && (zoom === "crop" ? card.crop_sha256 : card.source_sha256) && (
          <Lightbox
            src={
              zoom === "crop"
                ? cardCropUrl(stackId, card.crop_sha256 ?? "")
                : cardSourceUrl(stackId, card.source_sha256 ?? "")
            }
            alt={zoom === "crop" ? cardName(card) : `What the box saw when it read ${card.name}`}
            onClose={() => setZoom(null)}
          />
        )}
        <p className="cv-muted">{setLine(card)}</p>
        {card.match && (
          <p className="cv-sheet-value">
            {money(card.value, card.currency)}
            {card.match.price && (gradeLabel(card) !== null || card.condition !== "NM") && (
              <span className="cv-muted">
                {" "}
                · raw near mint {money(card.match.price.market, card.match.price.currency)}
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

        {(card.match?.price?.finishes?.length ?? 0) > 1 && (
          <>
            <h3 className="cv-h">Finish</h3>
            <fieldset className="cv-seg" aria-label="Finish">
              {card.match?.price?.finishes?.map((f) => (
                <button
                  key={f}
                  type="button"
                  aria-pressed={card.finish === f}
                  className={card.finish === f ? "cv-seg-on" : ""}
                  disabled={busy}
                  onClick={() => onAnswer({ finish: f })}
                >
                  {FINISH_WORDS[f]}
                </button>
              ))}
            </fieldset>
            {card.finish === "unknown" && (
              <p className="cv-muted">
                Priced as the{" "}
                {FINISH_WORDS[card.match?.price?.finishes?.[0] ?? "holo"].toLowerCase()} until you
                say which it is.
              </p>
            )}
          </>
        )}

        <GradePicker key={card.id} card={card} busy={busy} onAnswer={onAnswer} />

        {gradeLabel(card) === null && <h3 className="cv-h">Condition</h3>}
        {gradeLabel(card) === null && (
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
        )}
        {card.condition_notes && <p className="cv-muted">{card.condition_notes}</p>}

        {readingNow(card) && (
          <p className="cv-reread" aria-live="polite">
            <span className="cv-pulse" /> Reading this card again…
          </p>
        )}
        {!card.rereading && card.reread_error && (
          <p className="cv-problem">Couldn't read it again: {card.reread_error}.</p>
        )}
        {card.source_sha256 && (
          <details key={`source-${card.id}`} className="cv-source">
            <summary className="cv-trace-sum">The picture it was read from</summary>
            <button
              type="button"
              className="cv-crop-btn"
              onClick={() => setZoom("source")}
              aria-label="Zoom in on the picture it was read from"
            >
              <img
                className="cv-source-img"
                src={cardSourceUrl(stackId, card.source_sha256)}
                alt={`What the box saw when it read ${card.name}`}
              />
            </button>
          </details>
        )}
        <div className="cv-new-btns">
          <button
            type="button"
            className="cv-link"
            disabled={busy || !!uploading || readingNow(card) || !card.source_sha256}
            onClick={() => onReread()}
          >
            <RefreshIcon size={16} /> Read it again
          </button>
          <button
            type="button"
            className="cv-link"
            disabled={busy || !!uploading || readingNow(card)}
            onClick={() => picture.current?.click()}
          >
            <CameraIcon size={16} /> New picture of it
          </button>
          <input
            ref={picture}
            hidden
            type="file"
            accept="image/*"
            capture="environment"
            aria-label="A new picture of this card"
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (file) onReread(file);
            }}
          />
        </div>
        {uploading && <UploadBar upload={uploading} />}
        {uploadProblem && !uploading && (
          <p className="cv-problem" role="alert">
            {uploadProblem}
          </p>
        )}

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
          <button
            type="button"
            className="cv-link cv-link-danger"
            disabled={busy}
            onClick={onDelete}
          >
            <TrashIcon size={16} /> Delete card
          </button>
        </div>
      </div>
    </Sheet>
  );
}
