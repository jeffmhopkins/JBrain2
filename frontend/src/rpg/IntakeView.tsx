// Making a character (docs/mocks/rpg/hub-d-campaign.html, "Making a character"): the owner
// tells the GM (Vesper) who they are in the main chat's composer, the GM asks a question or two, then
// proposes a build as a card the owner saves or changes. "Edit by hand" types a build instead. The
// engine checks either against the creation rules, and a refusal is shown in its own words.

import { useEffect, useId, useState } from "react";
import { type RpgBuild, type RpgCharacter, type RpgSetting, api } from "../api/client";
import { useBackLayer } from "../backLayers";
import { Sheet } from "../components/Sheet";
import { ATTRIBUTES, STORY_FIELDS } from "./CharacterView";
import { RpgComposer } from "./RpgComposer";
import { RulesInfo } from "./RulesInfo";
import { Dots, Face, errorText } from "./bits";
import { title } from "./game";
import { attributeTopic } from "./rules";

type Mode = "describe" | "hand";
const MODES = [
  { id: "describe" as const, label: "Describe", placeholder: "Tell the GM who they are…" },
  { id: "hand" as const, label: "Edit by hand", placeholder: "" },
];
const START_DOTS = 7;

interface Line {
  who: "you" | "jerv";
  text: string;
}

export function IntakeView({
  onSaved,
  onClose,
}: {
  onSaved: (c: RpgCharacter) => void;
  onClose: () => void;
}) {
  useBackLayer(onClose);
  const [settings, setSettings] = useState<RpgSetting[]>([]);
  const [setting, setSetting] = useState("");
  const [mode, setMode] = useState<Mode>("describe");
  const [lines, setLines] = useState<Line[]>([]);
  const [intake, setIntake] = useState<number | null>(null);
  const [proposal, setProposal] = useState<RpgBuild | null>(null);
  const [changing, setChanging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    api
      .rpgSettings()
      .then((all) => {
        if (!live) return;
        setSettings(all);
        setSetting((s) => s || all[0]?.id || "");
      })
      .catch((e: unknown) => live && setError(errorText(e)));
    return () => {
      live = false;
    };
  }, []);

  async function say(_mode: Mode, text: string): Promise<boolean> {
    setBusy(true);
    setError("");
    setLines((prev) => [...prev, { who: "you", text }]);
    try {
      const turn =
        intake === null
          ? await api.rpgIntakeStart(setting, text)
          : await api.rpgIntakeSay(intake, text);
      setIntake(turn.intake_id);
      setLines((prev) => [...prev, { who: "jerv", text: turn.reply }]);
      setProposal(turn.proposal);
      return true;
    } catch (e) {
      setLines((prev) => prev.slice(0, -1));
      setError(errorText(e));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function accept(edits?: Partial<RpgBuild>) {
    if (intake === null) return;
    setBusy(true);
    setError("");
    try {
      onSaved(await api.rpgIntakeAccept(intake, edits));
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }

  const book = settings.find((s) => s.id === setting);

  return (
    <main className="screen-body rpg-screen rpg-game">
      <header className="rpg-head">
        <span className="rpg-head-t">New character</span>
        {settings.length > 1 && intake === null && (
          <select aria-label="Setting" value={setting} onChange={(e) => setSetting(e.target.value)}>
            {settings.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        )}
      </header>
      {mode === "hand" ? (
        <div className="rpg-stream">
          <HandBuild key={book?.id ?? ""} setting={book ?? null} onSaved={onSaved} />
        </div>
      ) : (
        <div className="rpg-stream">
          {lines.length === 0 && (
            <p className="rpg-note">
              Say who they are in your own words: where they come from, what they want, what gets
              them in trouble. The GM asks a question or two, then proposes a character.
            </p>
          )}
          <div className="rpg-lines" role="log">
            {lines.map((l, i) =>
              l.who === "you" ? (
                // biome-ignore lint/suspicious/noArrayIndexKey: the conversation only grows
                <div key={i} className="rpg-pc me">
                  <span className="rpg-who">You</span>
                  <span className="rpg-tx">{l.text}</span>
                </div>
              ) : (
                // biome-ignore lint/suspicious/noArrayIndexKey: the conversation only grows
                <div key={i} className="rpg-gm">
                  <span className="rpg-who">GM</span>
                  <span className="rpg-tx">{l.text}</span>
                </div>
              ),
            )}
          </div>
          {busy && !proposal && <p className="rpg-f">The GM is thinking…</p>}
          {proposal && (
            <ProposalCard
              build={proposal}
              busy={busy}
              onSave={() => void accept()}
              onChange={() => setChanging(true)}
            />
          )}
          {error && <p className="rpg-msg bad">{error}</p>}
        </div>
      )}
      <RpgComposer<Mode>
        modes={MODES}
        onModeChange={setMode}
        inputLabel="Describe your character"
        enabled={mode === "describe" && !!setting && !busy}
        busy={busy}
        waiting="The GM is thinking…"
        collapsed={mode === "hand"}
        onSend={say}
      />
      {changing && proposal && (
        <ChangeSheet
          build={proposal}
          setting={book ?? null}
          busy={busy}
          onSave={(edits) => {
            setChanging(false);
            void accept(edits);
          }}
          onClose={() => setChanging(false)}
        />
      )}
    </main>
  );
}

function ProposalCard({
  build,
  busy,
  onSave,
  onChange,
}: {
  build: RpgBuild;
  busy: boolean;
  onSave: () => void;
  onChange: () => void;
}) {
  const dots = Object.entries(build.actions).filter(([, v]) => v > 0);
  const story = STORY_FIELDS.filter((f) => build[f]).map((f) => `${title(f)}: ${build[f]}`);
  return (
    <div className="rpg-yours">
      <span className="rpg-yours-t">The GM proposes</span>
      <div className="rpg-proposal-hd">
        <Face name={build.name} />
        <span className="rpg-grow">
          <span className="rpg-t rpg-with-info">
            {build.name} · {build.playbook}
            <RulesInfo topic="playbook" />
          </span>
          <span className="rpg-f rpg-with-info">
            Ability: {build.ability}
            <RulesInfo topic="ability" />
          </span>
        </span>
      </div>
      <span className="rpg-label rpg-with-info">
        Action dots
        <RulesInfo topic="actions" />
      </span>
      <div className="rpg-dotgrid">
        {dots.map(([a, v]) => (
          <span key={a} className="rpg-act">
            <span className="rpg-grow">{title(a)}</span> <Dots n={v} />
          </span>
        ))}
      </div>
      {story.length > 0 && <p className="rpg-f">{story.join(" · ")}</p>}
      <div className="rpg-btns">
        <button type="button" className="rpg-btn" disabled={busy} onClick={onChange}>
          Change something
        </button>
        <button type="button" className="rpg-btn pri" disabled={busy} onClick={onSave}>
          Save {build.name}
        </button>
      </div>
    </div>
  );
}

/** The build's fields as a form: name, playbook, ability, the seven dots and the story. */
function BuildForm({
  build,
  setting,
  onChange,
}: {
  build: RpgBuild;
  setting: RpgSetting | null;
  onChange: (b: RpgBuild) => void;
}) {
  const book = setting?.playbooks.find((p) => p.name === build.playbook);
  const spent = Object.values(build.actions).reduce((a, d) => a + d, 0);
  const ids = useId();
  return (
    <div className="rpg-form">
      <label className="rpg-field">
        <span className="rpg-label">Name</span>
        <input value={build.name} onChange={(e) => onChange({ ...build, name: e.target.value })} />
      </label>
      {/* A div, not a label: a label wrapping the ⓘ would name the ⓘ, not the select. */}
      <div className="rpg-field">
        <span className="rpg-label rpg-with-info">
          <label htmlFor={`${ids}-playbook`}>Playbook</label>
          <RulesInfo topic="playbook" lead={book?.blurb} />
        </span>
        <select
          id={`${ids}-playbook`}
          value={build.playbook}
          onChange={(e) => {
            const next = setting?.playbooks.find((p) => p.name === e.target.value);
            onChange({ ...build, playbook: e.target.value, ability: next?.abilities[0] ?? "" });
          }}
        >
          {(setting?.playbooks ?? []).map((p) => (
            <option key={p.name} value={p.name}>
              {p.name}
            </option>
          ))}
        </select>
      </div>
      <div className="rpg-field">
        <span className="rpg-label rpg-with-info">
          <label htmlFor={`${ids}-ability`}>Special ability</label>
          <RulesInfo topic="ability" />
        </span>
        <select
          id={`${ids}-ability`}
          value={build.ability}
          onChange={(e) => onChange({ ...build, ability: e.target.value })}
        >
          {(book?.abilities ?? []).map((a) => (
            <option key={a} value={a}>
              {a}
            </option>
          ))}
        </select>
      </div>
      <span className="rpg-label rpg-with-info">
        Action dots · {spent} of {START_DOTS}, none above 2
        <RulesInfo topic="actions" />
      </span>
      {Object.entries(ATTRIBUTES).map(([attr, acts]) => (
        <div key={attr} className="rpg-attr">
          <span className="rpg-f rpg-with-info">
            {title(attr)}
            <RulesInfo topic={attributeTopic(attr)} />
          </span>
          <span className="rpg-attr-acts">
            {acts.map((a) => {
              const v = build.actions[a] ?? 0;
              return (
                <button
                  key={a}
                  type="button"
                  className="rpg-act rpg-act-btn"
                  aria-label={`${title(a)}: ${v} of 2, tap to change`}
                  onClick={() =>
                    onChange({ ...build, actions: { ...build.actions, [a]: (v + 1) % 3 } })
                  }
                >
                  {title(a)} <Dots n={v} />
                </button>
              );
            })}
          </span>
        </div>
      ))}
      {STORY_FIELDS.map((f) => (
        <label key={f} className="rpg-field">
          <span className="rpg-label">{title(f)}</span>
          <input
            value={build[f] ?? ""}
            onChange={(e) => onChange({ ...build, [f]: e.target.value })}
          />
        </label>
      ))}
    </div>
  );
}

function ChangeSheet({
  build,
  setting,
  busy,
  onSave,
  onClose,
}: {
  build: RpgBuild;
  setting: RpgSetting | null;
  busy: boolean;
  onSave: (edits: Partial<RpgBuild>) => void;
  onClose: () => void;
}) {
  const [draft, setDraft] = useState<RpgBuild>(build);
  return (
    <Sheet title={`Change ${build.name}`} onClose={onClose}>
      <BuildForm build={draft} setting={setting} onChange={setDraft} />
      <button type="button" className="rpg-btn pri" disabled={busy} onClick={() => onSave(draft)}>
        Save {draft.name || "character"}
      </button>
    </Sheet>
  );
}

function HandBuild({
  setting,
  onSaved,
}: {
  setting: RpgSetting | null;
  onSaved: (c: RpgCharacter) => void;
}) {
  const first = setting?.playbooks[0];
  const [draft, setDraft] = useState<RpgBuild>({
    name: "",
    playbook: first?.name ?? "",
    ability: first?.abilities[0] ?? "",
    actions: {},
  });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  // The setting arrives after the first render; seed the playbook once it does.
  useEffect(() => {
    if (!first) return;
    setDraft((d) =>
      d.playbook ? d : { ...d, playbook: first.name, ability: first.abilities[0] ?? "" },
    );
  }, [first]);

  async function save() {
    if (!setting) return;
    setBusy(true);
    setError("");
    const story = Object.fromEntries(
      STORY_FIELDS.map((f) => [f, (draft[f] ?? "").trim()]).filter(([, v]) => v),
    );
    try {
      onSaved(
        await api.rpgCreateCharacter(setting.id, { ...draft, name: draft.name.trim() }, story),
      );
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }

  return (
    <div className="rpg-card rpg-pad">
      <BuildForm build={draft} setting={setting} onChange={setDraft} />
      {error && <p className="rpg-msg bad">{error}</p>}
      <button
        type="button"
        className="rpg-btn pri"
        disabled={busy || !draft.name.trim() || !setting}
        onClick={() => void save()}
      >
        Save {draft.name.trim() || "character"}
      </button>
    </div>
  );
}
