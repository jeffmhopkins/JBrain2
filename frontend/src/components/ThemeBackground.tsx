// A theme's chat background, opened in place under the theme cards (DESIGN.md "Theming",
// mock docs/mocks/theme-editor/a-gallery.html "Background sheet", unfolded in place by the
// settings rule). The darkness, the idea and the nightly switch are the theme's own settings
// and save like its colors; the pictures are the box's: it makes them, takes a photo, and
// removes one, and the phone reads the set back.

import { type ReactNode, useEffect, useRef, useState } from "react";
import { type ThemeBackgroundJob, api, generatedImageThumbUrl } from "../api/client";
import { phoneSize } from "../chatBackdrop";
import { type Background, COUNT_MAX, DIM_MAX, DIM_MIN, IDEA_MAX, type Theme } from "../themeColors";
import { flushThemes } from "../themeSync";
import { PickOne } from "./PickOne";
import { ConfirmButton, SettingSlider, SettingSwitch } from "./SettingsControls";

const POLL_MS = 4000;
const DEFAULTS: Background = { dim: 55, idea: "", count: 4, nightly: false, images: [] };
const HOW_MANY = ["1", "4", "10"] as const;
const NIGHTLY_COUNTS = ["4", "6", "10"] as const;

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
  const [gen, setGen] = useState<{ idea: string; count: string } | null>(null);
  const [jobs, setJobs] = useState<ThemeBackgroundJob[]>([]);
  const [available, setAvailable] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const photo = useRef<HTMLInputElement>(null);
  const seen = useRef("");

  useEffect(() => setDim(bg?.dim ?? DEFAULTS.dim), [bg?.dim]);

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
    save({ idea }, true);
    await act(async () => {
      const got = await api.generateThemeBackground(theme.id, { idea, count, size: phoneSize() });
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
              <div className="th-bg-grid">
                {images.map((id, i) => (
                  <div
                    key={id}
                    className="th-bg-t"
                    style={{ backgroundImage: `url("${generatedImageThumbUrl(id)}")` }}
                  >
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
                  onClick={() =>
                    setGen(gen ? null : { idea: bg?.idea ?? "", count: String(bg?.count ?? 4) })
                  }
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
                  <PickOne
                    label="How many"
                    value={gen.count as (typeof HOW_MANY)[number]}
                    onPick={(k) => setGen({ ...gen, count: k })}
                    options={HOW_MANY.map((k) => ({ key: k, label: k }))}
                  />
                  <p className="sl-hint">
                    Made at this phone's screen size, {size.w} × {size.h}, each a different take on
                    the idea, with the busy parts kept away from the message box and the chat text.
                    They're made on the box while you keep chatting, and show up here as they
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
                    ? `A fresh set of ${bg.count} from the idea at 2:30 AM. Chats you've opened keep theirs; if a night fails, today's set stays.`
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
