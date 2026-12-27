// Device settings → This phone → Theme, opened in place (DESIGN.md "Theming", binding mock
// docs/mocks/theme-editor/a-gallery.html). Every theme is a card showing a slice of the app
// in its colors; under the cards, the twelve colors of the theme in view, each opening a
// picker in place. A built-in theme is never changed: an edit to one is a draft until it is
// saved as a new theme of the owner's own, which then changes in place and syncs to the box.

import {
  type CSSProperties,
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import {
  type SystemPair,
  getOwnThemes,
  getSystemPair,
  getThemePref,
  previewColors,
  repaint,
  setSystemPair,
  setThemePref,
  themeById,
} from "../theme";
import {
  BUILTIN_THEMES,
  COLOR_INFO,
  type ColorKey,
  type Colors,
  type Theme,
  checks,
  hexToHsv,
  hsvToHex,
  isHex,
  isLightColors,
  themeVars,
} from "../themeColors";
import { flushThemes, hasUnsavedThemes, keepTheme, syncOwnThemes } from "../themeSync";
import { PickOne } from "./PickOne";
import { ConfirmButton } from "./SettingsControls";
import { ThemeBackground } from "./ThemeBackground";

const SAVE_AFTER_MS = 700;
// The box keeps at most this many (api/themes.py MAX_THEMES).
const MAX_OWN = 50;
// Any of these ends a drag; a cancelled one must not leave the square following the mouse.
const ENDS = ["pointerup", "pointercancel", "lostpointercapture"] as const;

/** What Device settings shows beside "Theme" while the line is closed. */
export function themeLabel(pref = getThemePref()): string {
  if (pref === "system") return "Follow phone";
  return themeById(pref)?.name ?? "Dark";
}

function newId(): string {
  return `mine-${Date.now().toString(36)}${Math.floor(Math.random() * 36 ** 3).toString(36)}`;
}

/** Custom properties (and the light/dark switch) that paint a preview in other colors. */
function previewStyle(colors: Colors): CSSProperties {
  return themeVars(colors) as CSSProperties;
}

function ThemeCard({
  theme,
  colors,
  on,
  edited,
  marks,
  onPick,
}: {
  theme: Theme;
  colors: Colors;
  on: boolean;
  edited: boolean;
  marks: string;
  onPick: () => void;
}): ReactNode {
  return (
    <button
      type="button"
      className={`th-card${on ? " on" : ""}`}
      aria-pressed={on}
      aria-label={`${theme.name}${edited ? ", edited" : ""}${marks ? `, ${marks}` : ""}`}
      onClick={onPick}
    >
      <span
        className="th-mini"
        data-theme={isLightColors(colors) ? "light" : "dark"}
        style={previewStyle(colors)}
        aria-hidden="true"
      >
        <span className="th-mini-card">
          <span className="th-mini-head">
            <span className="th-mini-lab">TODAY · 8:07 AM</span>
            <span className="th-mini-chip">jerv</span>
          </span>
          <span className="th-mini-body">Swim bag is packed. Remind me about the slip.</span>
          <span className="th-mini-meta">Kitchen · 2 entities</span>
          <span className="th-mini-dots">
            <i style={{ background: colors.steel }} />
            <i style={{ background: colors.green }} />
            <i style={{ background: colors.amber }} />
            <i style={{ background: colors.rose }} />
          </span>
        </span>
      </span>
      <span className="th-card-name">
        {theme.name}
        {edited && <span className="th-card-ed"> · edited</span>}
        {marks && <span className="th-card-marks">{marks}</span>}
      </span>
    </button>
  );
}

function ColorPicker({
  label,
  value,
  resetTo,
  onChange,
}: {
  label: string;
  value: string;
  resetTo: string | null;
  onChange: (hex: string) => void;
}): ReactNode {
  const [hsv, setHsv] = useState<[number, number, number]>(() => hexToHsv(value));
  const [typed, setTyped] = useState(value);
  // A value set from outside (Reset, another phone's sync) moves the handles too.
  const last = useRef(value);
  useEffect(() => {
    if (value !== last.current) {
      last.current = value;
      setHsv(hexToHsv(value));
      setTyped(value);
    }
  }, [value]);
  const [h, s, v] = hsv;

  function set(next: [number, number, number]) {
    setHsv(next);
    const hex = hsvToHex(...next);
    last.current = hex;
    setTyped(hex);
    onChange(hex);
  }

  function drag(el: HTMLElement, e: React.PointerEvent, fn: (x: number, y: number) => void) {
    const go = (ev: { clientX: number; clientY: number }) => {
      const r = el.getBoundingClientRect();
      const x = Math.max(0, Math.min(1, (ev.clientX - r.left) / (r.width || 1)));
      const y = Math.max(0, Math.min(1, (ev.clientY - r.top) / (r.height || 1)));
      fn(x, y);
    };
    el.setPointerCapture?.(e.pointerId);
    go(e);
    const move = (ev: PointerEvent) => go(ev);
    const end = () => {
      el.removeEventListener("pointermove", move);
      for (const type of ENDS) el.removeEventListener(type, end);
    };
    el.addEventListener("pointermove", move);
    for (const type of ENDS) el.addEventListener(type, end);
  }

  return (
    <div className="th-pick">
      <div
        className="th-sq"
        role="slider"
        tabIndex={0}
        aria-label={`${label} shade`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(v * 100)}
        aria-valuetext={`${value}, ${Math.round(s * 100)}% color, ${Math.round(v * 100)}% bright`}
        style={{
          background: `linear-gradient(to top, #000, transparent), linear-gradient(to right, #fff, hsl(${h} 100% 50%))`,
        }}
        onPointerDown={(e) => drag(e.currentTarget, e, (x, y) => set([h, x, 1 - y]))}
        onKeyDown={(e) => {
          const step = 0.05;
          if (e.key === "ArrowUp") set([h, s, Math.min(1, v + step)]);
          else if (e.key === "ArrowDown") set([h, s, Math.max(0, v - step)]);
          else if (e.key === "ArrowRight") set([h, Math.min(1, s + step), v]);
          else if (e.key === "ArrowLeft") set([h, Math.max(0, s - step), v]);
          else return;
          e.preventDefault();
        }}
      >
        <i style={{ left: `${s * 100}%`, top: `${(1 - v) * 100}%`, background: value }} />
      </div>
      <div
        className="th-hue"
        role="slider"
        tabIndex={0}
        aria-label={`${label} hue`}
        aria-valuemin={0}
        aria-valuemax={360}
        aria-valuenow={Math.round(h)}
        aria-valuetext={`hue ${Math.round(h)} degrees`}
        onPointerDown={(e) => drag(e.currentTarget, e, (x) => set([x * 359.9, s, v]))}
        onKeyDown={(e) => {
          if (e.key === "ArrowRight") set([(h + 5) % 360, s, v]);
          else if (e.key === "ArrowLeft") set([(h + 355) % 360, s, v]);
          else return;
          e.preventDefault();
        }}
      >
        <i style={{ left: `${(h / 360) * 100}%` }} />
      </div>
      <div className="th-hexrow">
        <span className="th-now" style={{ background: value }} />
        <input
          aria-label={`${label} hex`}
          className="th-hex"
          value={typed}
          maxLength={7}
          spellCheck={false}
          autoCapitalize="off"
          onChange={(e) => {
            const next = e.target.value.trim().toLowerCase();
            setTyped(next);
            if (isHex(next)) {
              last.current = next;
              setHsv(hexToHsv(next));
              onChange(next);
            }
          }}
        />
        {resetTo && resetTo !== value && (
          <button type="button" className="sl-btn-sm" onClick={() => onChange(resetTo)}>
            Reset
          </button>
        )}
      </div>
    </div>
  );
}

export function ThemeEditor({ onLabel }: { onLabel: (label: string) => void }): ReactNode {
  const [pref, setPref] = useState(getThemePref);
  const [pair, setPair] = useState<SystemPair>(getSystemPair);
  const [own, setOwn] = useState<Theme[]>(getOwnThemes);
  const [slot, setSlot] = useState<"dark" | "light">(() =>
    window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light",
  );
  const [draft, setDraft] = useState<{ baseId: string; colors: Colors } | null>(null);
  const [openColor, setOpenColor] = useState<ColorKey | null>(null);
  const [naming, setNaming] = useState<{ mode: "save" | "rename"; name: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const labelRef = useRef(onLabel);
  labelRef.current = onLabel;
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const follow = pref === "system";
  const viewId = follow ? pair[slot] : pref;
  const view =
    own.find((t) => t.id === viewId) ?? themeById(viewId) ?? (BUILTIN_THEMES[0] as Theme);
  const colors = draft && draft.baseId === view.id ? draft.colors : view.colors;
  const builtinBase = BUILTIN_THEMES.find((t) => t.id === view.id) ?? null;

  // The box changed a set of pictures (made, added, removed): read its list back.
  const resync = useCallback(async () => {
    setOwn(await syncOwnThemes());
  }, []);

  useEffect(() => {
    let live = true;
    void syncOwnThemes().then((list) => {
      if (!live) return;
      setOwn(list);
      // Another phone may have renamed or deleted what this one wears.
      labelRef.current(themeLabel());
    });
    return () => {
      live = false;
    };
  }, []);

  // Leaving with an unsaved draft puts the saved theme back; a pending save still goes out.
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
      void flushThemes();
      repaint();
    },
    [],
  );

  useEffect(() => {
    if (draft) previewColors(draft.colors);
  }, [draft]);

  // Keep one theme's change on the phone at once; the box hears of it after a pause (a drag
  // across the shade square is one save, not a hundred) or at once for a deliberate act.
  function persist(id: string, theme: Theme | null, now = false) {
    keepTheme(id, theme);
    setOwn(getOwnThemes());
    setError(null);
    if (timer.current) clearTimeout(timer.current);
    const go = () => {
      void flushThemes().then(({ ok, refused }) => {
        if (refused) {
          setError(`The box didn't keep that change: ${refused}`);
          void syncOwnThemes().then(setOwn);
        } else if (!ok && hasUnsavedThemes()) {
          setError(
            "Couldn't reach the box. It's kept on this phone and saves when the box is back.",
          );
        }
      });
    };
    if (now) go();
    else timer.current = setTimeout(go, SAVE_AFTER_MS);
  }

  function pick(id: string) {
    setDraft(null);
    setOpenColor(null);
    setNaming(null);
    if (follow) {
      const next = { ...pair, [slot]: id };
      setPair(next);
      setSystemPair(next);
    } else {
      setPref(id);
      setThemePref(id);
      onLabel(themeLabel(id));
    }
  }

  function setMode(mode: "fixed" | "system") {
    setDraft(null);
    setOpenColor(null);
    const next = mode === "system" ? "system" : viewId;
    setPref(next);
    setThemePref(next);
    onLabel(themeLabel(next));
  }

  function setColor(key: ColorKey, hex: string) {
    if (builtinBase) {
      setDraft({ baseId: view.id, colors: { ...colors, [key]: hex } });
      return;
    }
    persist(view.id, { ...view, colors: { ...view.colors, [key]: hex } });
  }

  function saveAsNew(name: string) {
    // A copy takes the background's settings; its pictures are the original's alone.
    const background = view.background ? { ...view.background, images: [] } : undefined;
    const theme: Theme = { id: newId(), name, colors, ...(background ? { background } : {}) };
    persist(theme.id, theme, true);
    setNaming(null);
    pick(theme.id);
  }

  function rename(name: string) {
    persist(view.id, { ...view, name }, true);
    setNaming(null);
    if (!follow) onLabel(name);
  }

  function remove() {
    persist(view.id, null, true);
    // What this phone wore goes back to the built-in it most likely started from.
    const fallback = isLightColors(view.colors) ? "light" : "dark-bright";
    if (follow) {
      const next = {
        dark: pair.dark === view.id ? "dark-bright" : pair.dark,
        light: pair.light === view.id ? "light" : pair.light,
      };
      setPair(next);
      setSystemPair(next);
    } else {
      setPref(fallback);
      setThemePref(fallback);
      onLabel(themeLabel(fallback));
    }
  }

  const marks = (id: string) =>
    follow
      ? [pair.dark === id ? "when dark" : "", pair.light === id ? "when light" : ""]
          .filter(Boolean)
          .join(", ")
      : "";
  const card = (t: Theme) => (
    <ThemeCard
      key={t.id}
      theme={t}
      colors={draft && draft.baseId === t.id ? draft.colors : t.colors}
      on={t.id === view.id}
      edited={!!draft && draft.baseId === t.id}
      marks={marks(t.id)}
      onPick={() => pick(t.id)}
    />
  );
  const bad = checks(colors).filter((c) => c.ratio < c.min);
  const nameOk = (naming?.name.trim().length ?? 0) > 0;

  return (
    <div className="th">
      <PickOne
        label="Theme mode"
        value={follow ? "system" : "fixed"}
        onPick={setMode}
        options={[
          { key: "fixed", label: "One theme" },
          { key: "system", label: "Follow phone" },
        ]}
      />
      {follow && (
        <PickOne
          label="Choosing for"
          value={slot}
          onPick={(k) => {
            setDraft(null);
            setOpenColor(null);
            setSlot(k);
            repaint();
          }}
          options={[
            { key: "dark", label: `When dark · ${themeById(pair.dark)?.name ?? "Dark"}` },
            { key: "light", label: `When light · ${themeById(pair.light)?.name ?? "Light"}` },
          ]}
        />
      )}
      <p className="th-lab">Built in</p>
      <div className="th-grid">{BUILTIN_THEMES.map(card)}</div>
      <p className="th-lab">Yours</p>
      <div className="th-grid">
        {own.map(card)}
        {own.length < MAX_OWN && (
          <button
            type="button"
            className="th-card th-new"
            onClick={() => setNaming({ mode: "save", name: `${view.name} (mine)` })}
          >
            <span className="sl-plus" aria-hidden="true">
              +
            </span>
            Copy {view.name}
          </button>
        )}
      </div>

      {draft && draft.baseId === view.id && !naming && (
        <output className="th-draft">
          <span>{view.name} is built in. Keep these colors?</span>
          <span className="sl-btns">
            <button
              type="button"
              className="sl-btn-sm ghost"
              onClick={() => {
                setDraft(null);
                repaint();
              }}
            >
              Undo
            </button>
            <button
              type="button"
              className="sl-btn-sm th-primary"
              onClick={() => setNaming({ mode: "save", name: `${view.name} (mine)` })}
            >
              Save as new
            </button>
          </span>
        </output>
      )}

      {naming && (
        <form
          className="sl-body-fields th-name"
          onSubmit={(e) => {
            e.preventDefault();
            const name = naming.name.trim().replace(/\s+/g, " ").slice(0, 40);
            if (!name) return;
            if (naming.mode === "save") saveAsNew(name);
            else rename(name);
          }}
        >
          <label className="settings-field">
            {naming.mode === "save" ? "Name the new theme" : "Rename"}
            <input
              value={naming.name}
              maxLength={40}
              // biome-ignore lint/a11y/noAutofocus: the field is what the tap asked for.
              autoFocus
              onChange={(e) => setNaming({ ...naming, name: e.target.value })}
            />
          </label>
          <span className="sl-btns">
            <button type="button" className="sl-btn-sm ghost" onClick={() => setNaming(null)}>
              Cancel
            </button>
            <span className="sl-btns-gap" />
            <button type="submit" className="sl-btn-sm th-primary" disabled={!nameOk}>
              Save
            </button>
          </span>
        </form>
      )}

      {!builtinBase && !naming && (
        <span className="sl-btns">
          <button
            type="button"
            className="sl-btn-sm"
            onClick={() => setNaming({ mode: "rename", name: view.name })}
          >
            Rename
          </button>
          <span className="sl-btns-gap" />
          <ConfirmButton confirmLabel={`Tap again to delete ${view.name}`} onConfirm={remove}>
            Delete
          </ConfirmButton>
        </span>
      )}
      {error && <p className="sl-warn">{error}</p>}

      <p className="th-lab">Chat background · {view.name}</p>
      <div className="th-colors">
        <ThemeBackground
          // A different theme starts with its own form and progress.
          key={view.id}
          theme={view}
          builtin={!!builtinBase}
          onCopy={() => setNaming({ mode: "save", name: `${view.name} (mine)` })}
          onSynced={resync}
          onSave={(background, now) => {
            const { background: _old, ...rest } = view;
            persist(view.id, background ? { ...rest, background } : rest, now);
          }}
        />
      </div>

      <p className="th-lab">Colors · {view.name}</p>
      {(["Surfaces", "Text", "Accents"] as const).map((group) => (
        <fieldset key={group} className="th-colors" aria-label={group}>
          {COLOR_INFO.filter((c) => c.group === group).map((c) => {
            const open = openColor === c.key;
            const base = builtinBase ?? BUILTIN_THEMES.find((t) => t.id === "dark");
            const changed = !!builtinBase && builtinBase.colors[c.key] !== colors[c.key];
            const related = checks(colors).filter((k) => k.keys.includes(c.key));
            return (
              <div key={c.key} className={`th-crow-wrap${open ? " open" : ""}`}>
                <button
                  type="button"
                  className="th-crow"
                  aria-expanded={open}
                  onClick={() => setOpenColor(open ? null : c.key)}
                >
                  <span className="th-dot" style={{ background: colors[c.key] }} />
                  <span className="th-crow-t">
                    <span className="th-crow-n">{c.label}</span>
                    <span className="th-crow-w">{c.what}</span>
                  </span>
                  {changed && <span className="th-changed" role="img" aria-label="changed" />}
                  <span className="th-crow-x">{colors[c.key]}</span>
                </button>
                {open && (
                  <div className="th-crow-body">
                    <ColorPicker
                      label={c.label}
                      value={colors[c.key]}
                      resetTo={builtinBase ? (base?.colors[c.key] ?? null) : null}
                      onChange={(hex) => setColor(c.key, hex)}
                    />
                    {related.map((k) => (
                      <p key={k.label} className={`th-check${k.ratio < k.min ? " bad" : ""}`}>
                        <span>{k.ratio < k.min ? "!" : "✓"}</span>
                        <span className="th-check-l">{k.label}</span>
                        <span className="th-check-r">{k.ratio.toFixed(1)}:1</span>
                      </p>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </fieldset>
      ))}
      {bad.length > 0 ? (
        <p className="th-warn">{bad.map((b) => b.label).join(", ")} may be hard to read.</p>
      ) : (
        <p className="sl-hint">Every word clears the readability checks.</p>
      )}
      <p className="sl-hint">
        Your own themes show on every phone. Which one this phone wears stays on this phone.
      </p>
    </div>
  );
}
