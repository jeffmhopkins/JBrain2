// A theme's chat background, opened in place under the theme cards (DESIGN.md "Theming",
// mock docs/mocks/theme-editor/a-gallery.html "Background sheet", unfolded in place by the
// settings rule). The darkness, the idea and the nightly switch are the theme's own settings
// and save like its colors; the pictures are the box's: it makes them, takes a photo, and
// removes one, and the phone reads the set back.

import { type ReactNode, useEffect, useRef, useState } from "react";
import {
  type ThemeBackgroundJob,
  type ThemeSeriesTake,
  api,
  generatedImageThumbUrl,
} from "../api/client";
import { phoneSize } from "../chatBackdrop";
import {
  type Background,
  COUNT_MAX,
  DIM_MAX,
  DIM_MIN,
  IDEA_MAX,
  type Palette,
  type Theme,
  type Vary,
} from "../themeColors";
import { flushThemes } from "../themeSync";
import { PickOne } from "./PickOne";
import { ConfirmButton, SettingSlider, SettingSwitch } from "./SettingsControls";

const POLL_MS = 4000;
const DEFAULTS: Background = { dim: 55, idea: "", count: 4, nightly: false, images: [] };
const HOW_MANY = ["1", "4", "10"] as const;
const NIGHTLY_COUNTS = ["4", "6", "10"] as const;
// What changes from picture to picture in a set (mock "3A. Pick what changes", owner pick
// 2026-12-29), so ten from one idea are a series you can tell apart.
const VARY_LABELS: { key: Vary; label: string; what: string }[] = [
  { key: "color", label: "Main color", what: "a different main color" },
  { key: "time", label: "Time of day", what: "a different time of day" },
  { key: "season", label: "Season", what: "a different season" },
  { key: "look", label: "Look", what: "a different look" },
  { key: "none", label: "Nothing", what: "a different light" },
];

type Gen = { idea: string; count: string; vary: Vary; palette: Palette };
// A picture's idea, read from the box: undefined while it's read, null for a photo.
type Peek = { id: string; idea: string | null | undefined };

function swatch(t: ThemeSeriesTake): string {
  return t.hue === null
    ? "var(--surface-2)"
    : `linear-gradient(160deg, hsl(${t.hue} 45% 38%), hsl(${t.hue} 35% 12%))`;
}

function summary(bg: Background | undefined): string {
  const n = bg?.images.length ?? 0;
  if (!bg || n === 0) return "None · plain background color";
  return `${n} picture${n > 1 ? "s, a new one each conversation" : ""} · ${bg.dim}% dark`;
}

function why(e: unknown): string {
  return e instanceof Error && e.message ? e.message : "Couldn't reach the box.";
}

export function ThemeBackground({
  theme,
  builtin,
  onSave,
  onCopy,
  onSynced,
}: {
  theme: Theme;
  /** A built-in theme has no background; it takes a copy first. */
  builtin: boolean;
  /** Keep the theme's background settings (or none), like a color change. */
  onSave: (background: Background | undefined, now?: boolean) => void;
  onCopy: () => void;
  /** Read the box's list again: the set changed there. */
  onSynced: () => Promise<void>;
}): ReactNode {
  const bg = theme.background;
  const [open, setOpen] = useState(false);
  const [dim, setDim] = useState(bg?.dim ?? DEFAULTS.dim);
  const [gen, setGen] = useState<Gen | null>(null);
  const [peek, setPeek] = useState<Peek | null>(null);
  const [ideas, setIdeas] = useState<string[] | null>(null);
  const [thinking, setThinking] = useState(false);
  const [plan, setPlan] = useState<ThemeSeriesTake[]>([]);
  const [jobs, setJobs] = useState<ThemeBackgroundJob[]>([]);
  const [available, setAvailable] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const photo = useRef<HTMLInputElement>(null);
  const seen = useRef("");

  useEffect(() => setDim(bg?.dim ?? DEFAULTS.dim), [bg?.dim]);
  // A picture removed (here or on another phone) takes its idea panel with it.
  const peekGone = peek !== null && !(bg?.images ?? []).includes(peek.id);
  useEffect(() => {
    if (peekGone) setPeek(null);
  }, [peekGone]);

  const mine = jobs.filter((j) => j.theme_id === theme.id);
  const making = mine.find((j) => j.state === "waiting" || j.state === "making") ?? null;
  const last = mine.at(-1) ?? null;
  const following = making !== null;

  // Follow a set being made: read the jobs while one is open, and the box's list each time a
  // picture lands so the grid fills in as they finish.
  useEffect(() => {
    if (!open) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const tick = async () => {
      try {
        const got = await api.themeBackgroundJobs();
        if (!live) return;
        setJobs(got.jobs);
        setAvailable(got.available);
        const ours = got.jobs.filter((j) => j.theme_id === theme.id);
        // A picture landing, or a set ending (a nightly set swaps in only at its end).
        const mark = ours.map((j) => `${j.id}:${j.made}:${j.state}`).join(",");
        if (mark !== seen.current) {
          seen.current = mark;
          await onSynced();
        }
        if (ours.some((j) => j.state === "waiting" || j.state === "making"))
          timer = setTimeout(() => void tick(), POLL_MS);
      } catch {
        // Offline: what's shown stands until the line is opened again.
      }
    };
    // A set just started is followed from its first picture, which takes a while.
    timer = setTimeout(() => void tick(), following ? POLL_MS : 0);
    return () => {
      live = false;
      if (timer) clearTimeout(timer);
    };
  }, [open, theme.id, onSynced, following]);

  const planKey = gen ? `${gen.count}:${gen.vary}:${gen.palette}` : "";
  // The series shown before it's made: the box's own plan, so the labels are what it draws.
  useEffect(() => {
    if (!planKey) return;
    const [count = "1", vary = "none", palette = "wheel"] = planKey.split(":");
    // The last plan's swatches never stand in for this one while it's read.
    setPlan([]);
    if (count === "1") return;
    let live = true;
    api
      .themeBackgroundSeries(theme.id, { count: Number(count), vary, palette })
      .then((got) => live && setPlan(got))
      .catch(() => live && setPlan([]));
    return () => {
      live = false;
    };
  }, [planKey, theme.id]);

  async function think(draft: string) {
    setThinking(true);
    try {
      await flushThemes();
      setIdeas(await api.suggestThemeIdeas(theme.id, draft));
    } catch {
      setIdeas([]);
    } finally {
      setThinking(false);
    }
  }

  function openGen(idea: string) {
    setPeek(null);
    // An open form keeps what was picked in it; only the idea changes.
    if (gen) {
      setGen({ ...gen, idea });
      return;
    }
    setGen({
      idea,
      count: String(bg?.count ?? 4),
      vary: bg?.vary ?? "color",
      palette: bg?.palette ?? "wheel",
    });
    if (ideas === null) void think(idea);
  }

  async function look(id: string) {
    if (peek?.id === id) {
      setPeek(null);
      return;
    }
    setPeek({ id, idea: undefined });
    try {
      const idea = await api.themePictureIdea(theme.id, id);
      setPeek((p) => (p?.id === id ? { id, idea } : p));
    } catch (e) {
      setPeek(null);
      setError(why(e));
    }
  }

  function save(patch: Partial<Background>, now = false) {
    onSave({ ...DEFAULTS, ...bg, ...patch, size: phoneSize() }, now);
  }

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      // A theme copied a moment ago may not be on the box yet.
      await flushThemes();
      await fn();
      await onSynced();
    } catch (e) {
      setError(why(e));
    } finally {
      setBusy(false);
    }
  }

  async function generate() {
    if (!gen) return;
    const idea = gen.idea.trim().replace(/\s+/g, " ").slice(0, IDEA_MAX);
    const count = Number(gen.count);
    if (!idea) return;
    // Kept on the theme, so the nightly set varies the same way.
    save({ idea, vary: gen.vary, palette: gen.palette }, true);
    await act(async () => {
      const got = await api.generateThemeBackground(theme.id, {
        idea,
        count,
        size: phoneSize(),
        vary: count > 1 ? gen.vary : "none",
        palette: gen.palette,
      });
      setJobs(got.jobs);
      setGen(null);
    });
  }

  const size = phoneSize();
  const images = bg?.images ?? [];

  return (
    <div className={`th-crow-wrap th-bg${open ? " open" : ""}`}>
      <button type="button" className="th-crow" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="th-bg-thumbs" aria-hidden="true">
          {images.length ? (
            images
              .slice(0, 3)
              .map((id) => (
                <i key={id} style={{ backgroundImage: `url("${generatedImageThumbUrl(id)}")` }} />
              ))
          ) : (
            <span className="th-bg-none" />
          )}
        </span>
        <span className="th-crow-t">
          <span className="th-crow-n">Background picture</span>
          <span className="th-crow-w">
            {making ? `Making ${making.made + 1} of ${making.count}` : summary(bg)}
          </span>
        </span>
      </button>
      {open && (
        <div className="th-crow-body th-bg-body">
          {builtin ? (
            <>
              <p className="sl-hint">
                {theme.name} is built in, so it keeps a plain background. Copy it to give it
                pictures.
              </p>
              <span className="sl-btns">
                <button type="button" className="sl-btn-sm th-primary" onClick={onCopy}>
                  Make a copy
                </button>
              </span>
            </>
          ) : (
            <>
              <SettingSlider
                label="Darkness"
                display={`${dim}%`}
                value={dim}
                min={DIM_MIN}
                max={DIM_MAX}
                step={5}
                onInput={setDim}
                onCommit={(n) => {
                  if (n !== bg?.dim) save({ dim: n });
                }}
              />
              <p className="th-bg-ends" aria-hidden="true">
                <span>More picture</span>
                <span>More readable</span>
              </p>

              <p className="th-lab">
                Pictures · {images.length}
                {images.length > 1 && <span> · a new one for each conversation</span>}
              </p>
              {images.length > 0 && <p className="sl-hint">Tap a picture to see its idea.</p>}
              <div className="th-bg-grid">
                {images.map((id, i) => (
                  <div
                    key={id}
                    className={`th-bg-t${peek?.id === id ? " on" : ""}`}
                    style={{ backgroundImage: `url("${generatedImageThumbUrl(id)}")` }}
                  >
                    <button
                      type="button"
                      className="th-bg-look"
                      aria-label={`Picture ${i + 1}: see its idea`}
                      aria-pressed={peek?.id === id}
                      onClick={() => void look(id)}
                    />
                    <button
                      type="button"
                      className="th-bg-x"
                      aria-label={`Remove picture ${i + 1}`}
                      disabled={busy}
                      onClick={() => void act(() => api.removeThemePicture(theme.id, id))}
                    >
                      <span aria-hidden="true">×</span>
                    </button>
                  </div>
                ))}
                {making &&
                  Array.from({ length: making.count - making.made - making.failed }, (_, i) => (
                    // biome-ignore lint/suspicious/noArrayIndexKey: placeholders, all alike.
                    <div key={`wait-${i}`} className="th-bg-t th-bg-wait" aria-hidden="true" />
                  ))}
                <button
                  type="button"
                  className="th-bg-add"
                  disabled={busy}
                  onClick={() => photo.current?.click()}
                >
                  <span aria-hidden="true">+</span>
                  Photo
                </button>
                <button
                  type="button"
                  className="th-bg-add"
                  disabled={busy || !!making || available === false}
                  aria-expanded={!!gen}
                  onClick={() => (gen ? setGen(null) : openGen(bg?.idea ?? ""))}
                >
                  <span aria-hidden="true">✦</span>
                  Generate
                </button>
              </div>
              <input
                ref={photo}
                type="file"
                accept="image/*"
                hidden
                aria-label="Add a photo"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (file) void act(() => api.addThemePhoto(theme.id, file, phoneSize()));
                }}
              />
              {peek && (
                <div className="th-bg-peek" aria-live="polite">
                  {peek.idea === undefined ? (
                    <p className="sl-hint">Reading its idea…</p>
                  ) : peek.idea === null ? (
                    <p className="sl-hint">This one is a photo, so it wasn't made from an idea.</p>
                  ) : (
                    <>
                      <p className="th-bg-peek-l">Made from this idea</p>
                      <p className="th-bg-peek-idea">{peek.idea}</p>
                    </>
                  )}
                  <span className="sl-btns">
                    <button type="button" className="sl-btn-sm ghost" onClick={() => setPeek(null)}>
                      Close
                    </button>
                    <span className="sl-btns-gap" />
                    {typeof peek.idea === "string" && (
                      <button
                        type="button"
                        className="sl-btn-sm th-primary"
                        disabled={!!making || available === false}
                        onClick={() => openGen(peek.idea as string)}
                      >
                        Use this idea
                      </button>
                    )}
                  </span>
                </div>
              )}
              {available === false && (
                <p className="sl-hint">
                  This box has no image model, so pictures can't be made here. Photos still work.
                </p>
              )}
              {last?.state === "failed" && !making && (
                <p className="sl-warn">
                  {last.nightly ? "Last night's set" : "The last set"} didn't finish
                  {last.error ? `: ${last.error}` : "."}
                </p>
              )}

              {gen && (
                <form
                  className="sl-body-fields th-bg-gen"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void generate();
                  }}
                >
                  <label className="settings-field">
                    Idea
                    <textarea
                      rows={2}
                      value={gen.idea}
                      maxLength={IDEA_MAX}
                      placeholder="Northern lights over a dark ridge, wide sky"
                      onChange={(e) => setGen({ ...gen, idea: e.target.value })}
                    />
                  </label>
                  <div className="th-bg-ideas">
                    <span className="th-bg-ideas-h">
                      <span>Suggestions for this theme</span>
                      <button
                        type="button"
                        className="sl-btn-sm ghost"
                        disabled={thinking}
                        onClick={() => void think(gen.idea)}
                      >
                        {thinking ? "Thinking…" : "More ideas"}
                      </button>
                    </span>
                    {ideas?.map((idea) => (
                      <button
                        key={idea}
                        type="button"
                        className="th-bg-idea"
                        onClick={() => setGen({ ...gen, idea })}
                      >
                        {idea}
                      </button>
                    ))}
                    {ideas?.length === 0 && !thinking && (
                      <p className="sl-hint">No suggestions right now. Try More ideas again.</p>
                    )}
                  </div>
                  <PickOne
                    label="How many"
                    value={gen.count as (typeof HOW_MANY)[number]}
                    onPick={(k) => setGen({ ...gen, count: k })}
                    options={HOW_MANY.map((k) => ({ key: k, label: k }))}
                  />
                  {gen.count !== "1" && (
                    <>
                      <PickOne
                        label="Each picture differs by"
                        value={gen.vary}
                        onPick={(k) => setGen({ ...gen, vary: k })}
                        options={VARY_LABELS.map((v) => ({ key: v.key, label: v.label }))}
                      />
                      {gen.vary === "color" && (
                        <span className="th-bg-ideas-h">
                          <span>
                            {gen.palette === "theme"
                              ? "Colors from this theme"
                              : "Colors spread around the wheel"}
                          </span>
                          <button
                            type="button"
                            className="sl-btn-sm ghost"
                            onClick={() =>
                              setGen({
                                ...gen,
                                palette: gen.palette === "theme" ? "wheel" : "theme",
                              })
                            }
                          >
                            {gen.palette === "theme"
                              ? "Use the full wheel"
                              : "Use the theme's colors"}
                          </button>
                        </span>
                      )}
                      {plan.length > 0 && gen.vary !== "none" && (
                        <ul className="th-bg-series" aria-label="How each picture differs">
                          {plan.map((t, i) => (
                            // biome-ignore lint/suspicious/noArrayIndexKey: one per picture, in order.
                            <li key={i}>
                              <span className="th-bg-sw" style={{ background: swatch(t) }} />
                              <span>{t.label}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </>
                  )}
                  <p className="sl-hint">
                    Made at this phone's screen size, {size.w} × {size.h}
                    {gen.count === "1"
                      ? ""
                      : `, each with ${VARY_LABELS.find((v) => v.key === gen.vary)?.what ?? "its own take"}`}
                    . They're made on the box while you keep chatting, and show up here as they
                    finish.
                  </p>
                  <span className="sl-btns">
                    <button type="button" className="sl-btn-sm ghost" onClick={() => setGen(null)}>
                      Cancel
                    </button>
                    <span className="sl-btns-gap" />
                    <button
                      type="submit"
                      className="sl-btn-sm th-primary"
                      disabled={busy || !gen.idea.trim()}
                    >
                      Generate
                    </button>
                  </span>
                </form>
              )}

              <SettingSwitch
                title="New pictures every night"
                sub={
                  bg?.nightly
                    ? `A fresh set of ${bg.count} from the idea at 2:30 AM, each with ${VARY_LABELS.find((v) => v.key === (bg.vary ?? "color"))?.what}, shifted a little each night. Chats you've opened keep theirs; if a night fails, today's set stays.`
                    : "A fresh set from the idea, made at 2:30 AM"
                }
                checked={bg?.nightly ?? false}
                warn={bg?.nightly && !bg.idea ? "Add an idea with Generate first." : null}
                onChange={(on) =>
                  save({ nightly: on, count: Math.min(COUNT_MAX, bg?.count ?? 4) }, true)
                }
              >
                {bg?.nightly && (
                  <PickOne
                    label="Pictures each night"
                    value={
                      (NIGHTLY_COUNTS as readonly string[]).includes(String(bg.count))
                        ? (String(bg.count) as (typeof NIGHTLY_COUNTS)[number])
                        : null
                    }
                    onPick={(k) => save({ count: Number(k) }, true)}
                    options={NIGHTLY_COUNTS.map((k) => ({ key: k, label: `${k} each night` }))}
                  />
                )}
              </SettingSwitch>

              {(images.length > 0 || bg) && (
                <span className="sl-btns">
                  <ConfirmButton
                    confirmLabel="Tap again to remove every picture"
                    onConfirm={() =>
                      void act(async () => {
                        await api.removeThemeBackground(theme.id);
                        onSave(undefined, true);
                      })
                    }
                  >
                    Remove the background
                  </ConfirmButton>
                </span>
              )}
              {error && <p className="sl-warn">{error}</p>}
            </>
          )}
        </div>
      )}
    </div>
  );
}
