// A character (layout D, with F's big portrait, owner 2026-12-08): the portrait and its
// upload, the playbook, every action's dots by attribute, stress, harm, trauma, abilities and
// xp, then the story. Edit changes the name and the story (the build is the engine's once a
// character has grown); Advance spends a full xp track.

import { useCallback, useEffect, useRef, useState } from "react";
import { type RpgCharacter, type RpgSetting, api } from "../api/client";
import { useBackLayer } from "../backLayers";
import { Sheet } from "../components/Sheet";
import { Dots, errorText } from "./bits";
import { STRESS_MAX, title } from "./game";

export const ATTRIBUTES: Record<string, string[]> = {
  insight: ["scan", "hack", "patch", "fix"],
  prowess: ["fly", "sneak", "fight", "wreck"],
  resolve: ["sense", "lead", "bargain", "charm"],
};
export const STORY_FIELDS = ["look", "drive", "flaw", "voice", "history"] as const;
// The SRD's tracks: an attribute's fills at 6, the playbook's at 8.
const TRACK_FULL: Record<string, number> = { insight: 6, prowess: 6, resolve: 6, playbook: 8 };

export function Portrait({
  c,
  size = "md",
}: { c: Pick<RpgCharacter, "name" | "portrait_url">; size?: "sm" | "md" | "lg" }) {
  return c.portrait_url ? (
    <img className={`rpg-portrait ${size}`} src={c.portrait_url} alt={`${c.name}'s portrait`} />
  ) : (
    <span className={`rpg-portrait ${size} rpg-av`} aria-hidden="true">
      {c.name.charAt(0).toUpperCase()}
    </span>
  );
}

export function CharacterView({ id, onClose }: { id: number; onClose: () => void }) {
  useBackLayer(onClose);
  const [c, setC] = useState<RpgCharacter | null>(null);
  const [setting, setSetting] = useState<RpgSetting | null>(null);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(false);
  const [advancing, setAdvancing] = useState(false);
  const [uploading, setUploading] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  const load = useCallback(
    () =>
      api
        .rpgCharacter(id)
        .then(setC)
        .catch((e: unknown) => setError(errorText(e))),
    [id],
  );

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!c?.setting) return;
    api
      .rpgSettings()
      .then((all) => setSetting(all.find((s) => s.id === c.setting) ?? null))
      .catch(() => {});
  }, [c?.setting]);

  async function upload(f: File) {
    setUploading(true);
    setError("");
    try {
      const url = await api.rpgUploadPortrait(id, f);
      setC((prev) => (prev ? { ...prev, portrait_url: url } : prev));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setUploading(false);
    }
  }

  if (!c) {
    return (
      <main className="screen-body rpg-screen">
        {error ? <p className="rpg-msg bad">{error}</p> : <p className="rpg-empty">Loading…</p>}
      </main>
    );
  }
  const s = c.sheet;
  const harm = Object.entries(s.harm).flatMap(([level, list]) =>
    list.map((h) => `${h} (${level})`),
  );
  const ready = Object.entries(TRACK_FULL).filter(([t, full]) => (s.xp[t] ?? 0) >= full);

  return (
    <main className="screen-body rpg-screen">
      <section className="rpg-hero">
        <Portrait c={c} size="lg" />
        <button
          type="button"
          className="rpg-btn sm"
          disabled={uploading}
          onClick={() => file.current?.click()}
        >
          {uploading ? "Uploading…" : c.portrait_url ? "Change portrait" : "Upload a portrait"}
        </button>
        <input
          ref={file}
          type="file"
          accept="image/png,image/jpeg,image/gif,image/webp"
          hidden
          aria-label="Portrait file"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) void upload(f);
            e.target.value = "";
          }}
        />
        <span className="rpg-hero-name">
          {c.name} · {s.playbook}
        </span>
        {c.story.drive && <span className="rpg-f rpg-center">Drive: {c.story.drive}</span>}
      </section>
      {error && <p className="rpg-msg bad">{error}</p>}

      <section className="rpg-card rpg-pad" aria-label="Actions">
        {Object.entries(ATTRIBUTES).map(([attr, acts]) => (
          <div key={attr} className="rpg-attr">
            <span className="rpg-label">{title(attr)}</span>
            <span className="rpg-attr-acts">
              {acts.map((a) => (
                <span key={a} className="rpg-act">
                  {title(a)} <Dots n={s.actions[a] ?? 0} />
                </span>
              ))}
            </span>
          </div>
        ))}
      </section>

      <section className="rpg-card rpg-pad">
        <div className="rpg-kv">
          <span className="rpg-f">Stress</span>
          <b>
            {s.stress}/{STRESS_MAX}
          </b>
        </div>
        <div className="rpg-kv">
          <span className="rpg-f">Harm</span>
          <b>{harm.length ? harm.join(", ") : "None"}</b>
        </div>
        {s.trauma.length > 0 && (
          <div className="rpg-kv">
            <span className="rpg-f">Trauma</span>
            <b>{s.trauma.join(", ")}</b>
          </div>
        )}
        <div className="rpg-kv">
          <span className="rpg-f">Abilities</span>
          <b>{s.abilities.join(", ") || "None"}</b>
        </div>
        <div className="rpg-kv">
          <span className="rpg-f">XP</span>
          <b>
            {Object.keys(TRACK_FULL)
              .map((t) => `${title(t)} ${s.xp[t] ?? 0}/${TRACK_FULL[t]}`)
              .join(" · ")}
          </b>
        </div>
        {s.dead && <p className="rpg-msg bad">Dead.</p>}
      </section>

      {STORY_FIELDS.some((f) => c.story[f]) && (
        <section className="rpg-card rpg-pad" aria-label="Story">
          {STORY_FIELDS.filter((f) => c.story[f]).map((f) => (
            <p key={f} className="rpg-story">
              <span className="rpg-label">{title(f)}</span> {c.story[f]}
            </p>
          ))}
        </section>
      )}

      <div className="rpg-btns">
        <button type="button" className="rpg-btn" onClick={() => setEditing(true)}>
          Edit
        </button>
        <button type="button" className="rpg-btn" onClick={() => setAdvancing(true)}>
          Advance{ready.length ? " ·" : ""} {ready.length ? `${ready.length} ready` : ""}
        </button>
      </div>

      {editing && (
        <EditSheet
          c={c}
          onSaved={(next) => {
            setC(next);
            setEditing(false);
          }}
          onClose={() => setEditing(false)}
        />
      )}
      {advancing && (
        <AdvanceSheet
          c={c}
          setting={setting}
          onDone={() => {
            setAdvancing(false);
            void load();
          }}
          onClose={() => setAdvancing(false)}
        />
      )}
    </main>
  );
}

function EditSheet({
  c,
  onSaved,
  onClose,
}: {
  c: RpgCharacter;
  onSaved: (c: RpgCharacter) => void;
  onClose: () => void;
}) {
  const [name, setName] = useState(c.name);
  const [story, setStory] = useState<Record<string, string>>(() => ({ ...c.story }));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    setError("");
    try {
      const fields = Object.fromEntries(STORY_FIELDS.map((f) => [f, (story[f] ?? "").trim()]));
      const next = await api.rpgEditCharacter(c.id, {
        ...(name.trim() !== c.name ? { sheet: { name: name.trim() } } : {}),
        story: fields,
      });
      onSaved(next);
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }

  return (
    <Sheet title={`Edit ${c.name}`} onClose={onClose}>
      <div className="rpg-form">
        <label className="rpg-field">
          <span className="rpg-label">Name</span>
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        {STORY_FIELDS.map((f) => (
          <label key={f} className="rpg-field">
            <span className="rpg-label">{title(f)}</span>
            <textarea
              rows={f === "history" ? 3 : 1}
              value={story[f] ?? ""}
              onChange={(e) => setStory((prev) => ({ ...prev, [f]: e.target.value }))}
            />
          </label>
        ))}
        {error && <p className="rpg-msg bad">{error}</p>}
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy || !name.trim()}
          onClick={() => void save()}
        >
          Save
        </button>
      </div>
    </Sheet>
  );
}

function AdvanceSheet({
  c,
  setting,
  onDone,
  onClose,
}: {
  c: RpgCharacter;
  setting: RpgSetting | null;
  onDone: () => void;
  onClose: () => void;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const s = c.sheet;
  const book = setting?.playbooks.find((p) => p.name === s.playbook);
  const abilities = (book?.abilities ?? []).filter((a) => !s.abilities.includes(a));

  async function spend(pick: { action: string } | { ability: string }) {
    setBusy(true);
    setError("");
    try {
      await api.rpgAdvance(c.id, pick);
      onDone();
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }

  const full = (t: string) => (s.xp[t] ?? 0) >= (TRACK_FULL[t] ?? 99);
  return (
    <Sheet title={`Advance ${c.name}`} onClose={onClose}>
      <p className="rpg-f rpg-sheet-note">
        A full attribute track buys a dot in one of its actions; a full playbook track buys a
        special ability.
      </p>
      {error && <p className="rpg-msg bad">{error}</p>}
      {Object.entries(ATTRIBUTES).map(([attr, acts]) => (
        <div key={attr} className="rpg-adv">
          <span className="rpg-label">
            {title(attr)} · {s.xp[attr] ?? 0}/{TRACK_FULL[attr]}
          </span>
          <div className="rpg-opts">
            {acts.map((a) => (
              <button
                key={a}
                type="button"
                className="rpg-chip"
                disabled={busy || !full(attr) || (s.actions[a] ?? 0) >= 3}
                onClick={() => void spend({ action: a })}
              >
                {title(a)} +1
              </button>
            ))}
          </div>
        </div>
      ))}
      <div className="rpg-adv">
        <span className="rpg-label">
          Playbook · {s.xp.playbook ?? 0}/{TRACK_FULL.playbook}
        </span>
        <div className="rpg-opts">
          {abilities.map((a) => (
            <button
              key={a}
              type="button"
              className="rpg-chip"
              disabled={busy || !full("playbook")}
              onClick={() => void spend({ ability: a })}
            >
              {a}
            </button>
          ))}
        </div>
      </div>
    </Sheet>
  );
}
