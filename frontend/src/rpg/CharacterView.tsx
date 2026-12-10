// A character (layout D, with F's big portrait, owner 2026-12-08): the portrait and its
// upload, the playbook, every action's dots by attribute, stress, harm, trauma, abilities and
// xp, then the story. Edit changes the name and the story (the build is the engine's once a
// character has grown); Advance spends a full xp track.

import { useCallback, useEffect, useRef, useState } from "react";
import { type RpgCharacter, type RpgSetting, api } from "../api/client";
import { useBackLayer } from "../backLayers";
import { Sheet } from "../components/Sheet";
import { useArm } from "../components/growbotArm";
import { CharacterExport } from "./CharacterExport";
import { RulesInfo } from "./RulesInfo";
import { Dots, Meter, errorText } from "./bits";
import { STRESS_MAX, title } from "./game";
import { type RuleTopic, attributeTopic } from "./rules";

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

/** A sheet line's name with its ⓘ. */
function Term({ topic, children }: { topic: RuleTopic; children: string }) {
  return (
    <span className="rpg-f rpg-with-info">
      {children}
      <RulesInfo topic={topic} />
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
        <span className="rpg-hero-name rpg-with-info">
          {c.name} · {s.playbook}
          <RulesInfo
            topic="playbook"
            lead={setting?.playbooks.find((p) => p.name === s.playbook)?.blurb}
          />
        </span>
        {c.story.drive && <span className="rpg-f rpg-center">Drive: {c.story.drive}</span>}
      </section>
      {error && <p className="rpg-msg bad">{error}</p>}

      <section className="rpg-card rpg-pad" aria-label="Actions">
        {Object.entries(ATTRIBUTES).map(([attr, acts]) => (
          <div key={attr} className="rpg-attr">
            <span className="rpg-label rpg-with-info">
              {title(attr)}
              <RulesInfo topic={attributeTopic(attr)} />
            </span>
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
          <Term topic="stress">Stress</Term>
          <b>
            {s.stress}/{STRESS_MAX}
          </b>
        </div>
        <div className="rpg-kv">
          <Term topic="harm">Harm</Term>
          <b>{harm.length ? harm.join(", ") : "None"}</b>
        </div>
        {s.trauma.length > 0 && (
          <div className="rpg-kv">
            <Term topic="trauma">Trauma</Term>
            <b>{s.trauma.join(", ")}</b>
          </div>
        )}
        <div className="rpg-kv">
          <Term topic="ability">Abilities</Term>
          <b>{s.abilities.join(", ") || "None"}</b>
        </div>
        <Term topic="xp">XP</Term>
        <div className="rpg-xp">
          {Object.entries(TRACK_FULL).map(([t, full]) => (
            <div key={t} className="rpg-xp-row">
              <span className="rpg-f">{title(t)}</span>
              <Meter value={s.xp[t] ?? 0} max={full} ready={(s.xp[t] ?? 0) >= full} />
              <span className="rpg-xp-n">
                {s.xp[t] ?? 0}/{full}
              </span>
            </div>
          ))}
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
        <button
          type="button"
          className={`rpg-btn${ready.length ? " pri" : ""}`}
          onClick={() => setAdvancing(true)}
        >
          {ready.length ? `Advance · ${ready.length} ready` : "Advance"}
        </button>
      </div>
      <CharacterExport id={c.id} name={c.name} />

      {editing && (
        <EditSheet
          c={c}
          onDeleted={onClose}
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
  onDeleted,
  onClose,
}: {
  c: RpgCharacter;
  onSaved: (c: RpgCharacter) => void;
  onDeleted: () => void;
  onClose: () => void;
}) {
  const { isArmed, arm } = useArm();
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
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy || !name.trim()}
          onClick={() => void save()}
        >
          Save
        </button>
        <button
          type="button"
          className="rpg-btn danger"
          disabled={busy}
          onClick={() => {
            if (!arm("delete")) return;
            setBusy(true);
            api
              .rpgDeleteCharacter(c.id)
              .then(onDeleted)
              .catch((e: unknown) => {
                setError(errorText(e));
                setBusy(false);
              });
          }}
        >
          {isArmed("delete") ? "Sure? Tap again" : `Delete ${c.name}`}
        </button>
        {error && <p className="rpg-msg bad">{error}</p>}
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
        special ability. <RulesInfo topic="xp" />
      </p>
      {error && <p className="rpg-msg bad">{error}</p>}
      {!Object.keys(TRACK_FULL).some(full) && (
        <p className="rpg-msg">
          Nothing is ready yet. Tracks fill from training in downtime and from desperate rolls.
        </p>
      )}
      {[...Object.entries(ATTRIBUTES), ["playbook", abilities] as const].map(([track, opts]) => {
        const isBook = track === "playbook";
        const at = s.xp[track] ?? 0;
        const max = TRACK_FULL[track] ?? 0;
        return (
          <div key={track} className="rpg-adv">
            <div className="rpg-adv-hd">
              <span className="rpg-t rpg-grow">{title(track)}</span>
              {full(track) ? (
                <span className="rpg-badge amber">Ready</span>
              ) : (
                <span className="rpg-xp-n">
                  {at}/{max} xp
                </span>
              )}
            </div>
            <Meter value={at} max={max} ready={full(track)} />
            <div className="rpg-opts">
              {opts.map((o) =>
                isBook ? (
                  <button
                    key={o}
                    type="button"
                    className="rpg-chip"
                    disabled={busy || !full("playbook")}
                    onClick={() => void spend({ ability: o })}
                  >
                    {o}
                  </button>
                ) : (
                  <button
                    key={o}
                    type="button"
                    className="rpg-chip"
                    disabled={busy || !full(track) || (s.actions[o] ?? 0) >= 3}
                    onClick={() => void spend({ action: o })}
                  >
                    {title(o)} <Dots n={s.actions[o] ?? 0} /> +1
                  </button>
                ),
              )}
              {isBook && opts.length === 0 && (
                <span className="rpg-f">Every ability of the playbook is taken.</span>
              )}
            </div>
          </div>
        );
      })}
    </Sheet>
  );
}
