/** The GrowBot screen's Voices tab (docs/plans/VOICE_ID_PLAN.md V2; binding mock
 *  docs/mocks/voice-id/a-record-sheet.html, the owner's pick A): the household's voices, one
 *  row each with how well they're known, a person's sheet to record more, start over, rename
 *  or delete, and the record sheet (GrowbotVoiceRecord) that teaches a new one. A voice
 *  belongs to the household, so the words say "every persona", never one persona's name. */
import { useRef, useState } from "react";
import { ApiError, type GrowbotVoice, api, growbotVoicePhotoUrl } from "../api/client";
import { ago, day } from "../growbot";
import type { StartLine, StartListen } from "../voiceLine";
import { shrinkPhoto } from "../voicePhoto";
import type { Say } from "./GrowbotPersonaSheets";
import {
  GrowbotVoiceRecord,
  type RecordMode,
  VoiceKeepNote,
  plural,
  straightQuotes,
} from "./GrowbotVoiceRecord";
import { GrowbotVoiceTest } from "./GrowbotVoiceTest";
import { Sheet } from "./Sheet";
import { useArm } from "./growbotArm";

/** At this many samples a voice is told apart reliably (VOICE_ID_PLAN §1: three lines name a
 *  reader, but a short "hi" still falls under the floor until there are more). */
export const KNOWS_WELL = 10;

export type VoiceSheet =
  | { kind: "person"; id: string }
  | { kind: "rename"; id: string }
  | { kind: "record"; mode: RecordMode; id?: string }
  | { kind: "test" }
  | null;

export function wellWord(n: number): string {
  if (n >= KNOWS_WELL) return "knows well";
  return n > 0 ? "getting there" : "no samples yet";
}

/** Five pips, two samples each: full at KNOWS_WELL. */
export function pipCount(n: number): number {
  return Math.min(5, Math.ceil(Math.max(0, n) / 2));
}

export function lastHeard(v: GrowbotVoice, now = Date.now()): string {
  return v.last_heard_at ? `Last heard ${ago(v.last_heard_at, now)}` : "Not heard yet";
}

function Pips({ n }: { n: number }) {
  const on = pipCount(n);
  return (
    <span className={`gb-vo-pips${n < KNOWS_WELL ? " low" : ""}`} aria-hidden="true">
      {[1, 2, 3, 4, 5].map((i) => (
        <i key={i} className={i <= on ? "on" : ""} />
      ))}
    </span>
  );
}

/** The person's disc: their photo when they have one, else their initial. */
export function VoiceFace({ v, className = "" }: { v: GrowbotVoice; className?: string }) {
  return (
    <span className={`gb-av gb-vo-av${v.samples < KNOWS_WELL ? " low" : ""} ${className}`}>
      {v.photo_at ? (
        <img className="gb-vo-photo" src={growbotVoicePhotoUrl(v.id, v.photo_at)} alt="" />
      ) : (
        v.name.charAt(0).toUpperCase()
      )}
    </span>
  );
}

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

interface Props {
  /** null: not read yet. */
  voices: GrowbotVoice[] | null;
  /** Why they couldn't be read (an older box, or no voices kept on it). */
  error: string;
  sheet: VoiceSheet;
  onSheet: (s: VoiceSheet) => void;
  /** Read the list again after a change. */
  reload: () => Promise<void>;
  say: Say;
  /** The mic, swapped in tests. */
  record?: StartLine | undefined;
  listen?: StartListen | undefined;
  /** The photo shrinker, swapped in tests (jsdom has no canvas). */
  shrink?: ((f: Blob) => Promise<Blob>) | undefined;
}

export function GrowbotVoices({
  voices,
  error,
  sheet,
  onSheet,
  reload,
  say,
  record,
  listen,
  shrink,
}: Props) {
  const list = voices ?? [];
  const find = (id: string | undefined) => list.find((v) => v.id === id);
  const shown = sheet && "id" in sheet ? find(sheet.id) : undefined;

  return (
    <>
      <p className="gb-hint">
        Who's talking: when a voice here speaks, every persona knows who it is. A voice it doesn't
        know, it guesses — a man, a woman or a child.
      </p>
      {error && <p className="gb-msg info">{error}</p>}
      {voices === null && !error && <p className="gb-hint dim">Loading voices…</p>}
      {voices !== null && (
        <div className="gb-list">
          {list.length === 0 && (
            <div className="gb-li static">
              <span className="gb-tx">
                <span className="gb-t1">No voices yet</span>
                <span className="gb-t2">
                  Add a person below. Until then every voice is a guess.
                </span>
              </span>
            </div>
          )}
          {list.map((v) => (
            <button
              key={v.id}
              type="button"
              className="gb-li"
              data-voice-row={v.id}
              aria-haspopup="dialog"
              aria-label={`${v.name} — ${plural(v.samples, "sample")}, ${wellWord(v.samples)}`}
              onClick={() => onSheet({ kind: "person", id: v.id })}
            >
              <VoiceFace v={v} />
              <span className="gb-tx">
                <span className="gb-t1">{v.name}</span>
                <span className="gb-vo-sub">
                  <Pips n={v.samples} />
                  {plural(v.samples, "sample")} · {wellWord(v.samples)}
                </span>
                <span className="gb-vo-sub">{lastHeard(v)}</span>
              </span>
              <span className="gb-chev" aria-hidden="true">
                ›
              </span>
            </button>
          ))}
        </div>
      )}
      <VoiceKeepNote />

      {sheet?.kind === "person" && shown && (
        <PersonSheet v={shown} onSheet={onSheet} reload={reload} say={say} shrink={shrink} />
      )}
      {sheet?.kind === "rename" && shown && (
        <RenameSheet v={shown} onSheet={onSheet} reload={reload} say={say} />
      )}
      {sheet?.kind === "test" && (
        <GrowbotVoiceTest
          listen={listen}
          onClose={() => {
            onSheet(null);
            void reload();
          }}
        />
      )}
      {sheet?.kind === "record" && (sheet.mode === "add" || shown) && (
        <GrowbotVoiceRecord
          mode={sheet.mode}
          voice={shown ?? null}
          record={record}
          onClose={() => {
            onSheet(shown ? { kind: "person", id: shown.id } : null);
            void reload();
          }}
          onSaved={(v, text) => {
            onSheet(sheet.mode === "add" ? null : { kind: "person", id: v.id });
            void reload();
            say(text);
          }}
        />
      )}
    </>
  );
}

function PersonSheet({
  v,
  onSheet,
  reload,
  say,
  shrink = shrinkPhoto,
}: {
  v: GrowbotVoice;
  onSheet: (s: VoiceSheet) => void;
  reload: () => Promise<void>;
  say: Say;
  shrink?: ((f: Blob) => Promise<Blob>) | undefined;
}) {
  const { isArmed, arm } = useArm();
  const [error, setError] = useState("");
  const [photoError, setPhotoError] = useState("");
  const [photoBusy, setPhotoBusy] = useState(false);
  const picker = useRef<HTMLInputElement | null>(null);
  const armed = isArmed("del");
  const photoArmed = isArmed("photo");

  async function setPhoto(file: File) {
    setPhotoBusy(true);
    setPhotoError("");
    try {
      await api.setGrowbotVoicePhoto(v.id, await shrink(file));
      await reload();
      say(`Every persona will know ${v.name}'s face.`);
    } catch (e) {
      const old = e instanceof ApiError && e.status === 404;
      setPhotoError(old ? "This box can't keep photos yet — run Ops → Update." : message(e));
    } finally {
      setPhotoBusy(false);
    }
  }

  async function removePhoto() {
    if (!arm("photo")) return;
    setPhotoError("");
    try {
      await api.clearGrowbotVoicePhoto(v.id);
      await reload();
      say(`${v.name}'s photo is gone; every persona forgot the face.`);
    } catch (e) {
      setPhotoError(`The photo wasn't removed — ${message(e)}`);
    }
  }

  async function remove() {
    if (!arm("del")) return;
    try {
      await api.deleteGrowbotVoice(v.id);
      onSheet(null);
      await reload();
      say(`Every persona forgot ${v.name}'s voice.`);
    } catch (e) {
      setError(`${v.name}'s voice wasn't deleted — ${message(e)}`);
    }
  }

  return (
    <Sheet title={v.name} onClose={() => onSheet(null)}>
      <div className="gb-vo-face">
        <VoiceFace v={v} className="lg" />
        <span className="gb-tx">
          <span className="gb-t1">{v.photo_at ? "Their face" : "No photo yet"}</span>
          <span className="gb-t2">
            {v.photo_at
              ? "Every persona knows this face when it sees it."
              : "A photo of their face, close up, lets every persona know them on sight."}
          </span>
          <span className="gb-vo-face-acts">
            <button
              type="button"
              className="gb-linkbtn"
              disabled={photoBusy}
              onClick={() => picker.current?.click()}
            >
              {photoBusy ? "Saving…" : v.photo_at ? "Change photo" : "Add a photo"}
            </button>
            {v.photo_at && !photoBusy && (
              <button
                type="button"
                className={`gb-linkbtn danger${photoArmed ? " armed" : ""}`}
                onClick={() => void removePhoto()}
              >
                {photoArmed ? "Tap again to remove" : "Remove"}
              </button>
            )}
          </span>
        </span>
        <input
          ref={picker}
          type="file"
          accept="image/*"
          hidden
          aria-label={`Photo of ${v.name}`}
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = "";
            if (f) void setPhoto(f);
          }}
        />
      </div>
      {photoError && (
        <p className="gb-msg bad" role="alert">
          {photoError}
        </p>
      )}
      <div className="gb-vo-well">
        <Pips n={v.samples} />
        <span className="gb-t2">
          {plural(v.samples, "sample")} · {wellWord(v.samples)}
        </span>
      </div>
      <dl className="gb-facts">
        <dt>Known since</dt>
        <dd>{day(v.created_at)}</dd>
        <dt>Last heard</dt>
        <dd>{v.last_heard_at ? ago(v.last_heard_at) : "not yet"}</dd>
        <dt>Learned from</dt>
        <dd>{Math.round(v.seconds)} s of speech</dd>
      </dl>
      {v.samples < KNOWS_WELL ? (
        <p className="gb-msg warn gb-gap">
          {v.samples === 0
            ? `There are no samples of ${v.name} yet, so every voice is a guess. Record three lines.`
            : `${plural(v.samples, "sample")} is a start, so ${v.name} may be mixed up with someone. Three more lines help.`}
        </p>
      ) : (
        <p className="gb-hint dim gb-gap">
          This voice is known well. Record more only if it starts getting mixed up — after a cold,
          or as a child's voice changes.
        </p>
      )}
      {error && (
        <p className="gb-msg bad" role="alert">
          {error}
        </p>
      )}
      <div className="gb-acts col">
        <button
          type="button"
          className="gb-btn primary block"
          onClick={() => onSheet({ kind: "record", mode: "more", id: v.id })}
        >
          Record three more lines
        </button>
      </div>
      <div className="gb-acts two">
        <button
          type="button"
          className="gb-btn"
          onClick={() => onSheet({ kind: "record", mode: "redo", id: v.id })}
        >
          Start over
        </button>
        <button
          type="button"
          className="gb-btn"
          onClick={() => onSheet({ kind: "rename", id: v.id })}
        >
          Rename
        </button>
      </div>
      <div className="gb-acts col">
        <button
          type="button"
          className={`gb-btn danger block${armed ? " armed" : ""}`}
          onClick={() => void remove()}
        >
          {armed ? `Tap again — forget ${v.name}'s voice` : `Delete ${v.name}'s voice`}
        </button>
      </div>
      <p className="gb-hint dim gb-gap">Deleting makes every persona forget this voice.</p>
    </Sheet>
  );
}

function RenameSheet({
  v,
  onSheet,
  reload,
  say,
}: {
  v: GrowbotVoice;
  onSheet: (s: VoiceSheet) => void;
  reload: () => Promise<void>;
  say: Say;
}) {
  const [name, setName] = useState(v.name);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const back = () => onSheet({ kind: "person", id: v.id });

  async function save() {
    const next = name.trim();
    if (!next) {
      setError("A voice needs a name — nothing was saved.");
      return;
    }
    if (next === v.name) {
      back();
      return;
    }
    setBusy(true);
    try {
      await api.renameGrowbotVoice(v.id, next);
      await reload();
      back();
      say(`Renamed ${v.name} to ${next}.`);
    } catch (e) {
      setError(`${message(e)} Nothing was saved.`);
      setBusy(false);
    }
  }

  return (
    <Sheet title={`Rename ${v.name}`} onClose={back}>
      <label className="gb-field">
        Their name
        <input
          className="input"
          value={name}
          maxLength={40}
          autoComplete="off"
          onChange={(e) => {
            setName(straightQuotes(e.target.value));
            setError("");
          }}
        />
      </label>
      {error ? (
        <p className="gb-msg bad" role="alert">
          {error}
        </p>
      ) : (
        <p className="gb-hint dim">Every persona greets them by this name.</p>
      )}
      <div className="gb-acts two">
        <button type="button" className="gb-btn" onClick={back}>
          Cancel
        </button>
        <button
          type="button"
          className="gb-btn primary"
          disabled={busy}
          onClick={() => void save()}
        >
          Save
        </button>
      </div>
    </Sheet>
  );
}
