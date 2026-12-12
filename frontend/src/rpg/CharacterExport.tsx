// A character as a file and back (owner, 2026-12-10): the JSON backup and the readable
// Markdown sheet download from the character's screen, and the hub imports a backup as a new
// character. The box rebuilds every field of an import, so a file that doesn't read as a
// character comes back as the box's reason.

import { useRef, useState } from "react";
import { type RpgCharacter, api } from "../api/client";
import { errorText } from "./bits";

function save(blob: Blob, filename: string): void {
  if (typeof URL.createObjectURL !== "function") return;
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1_000);
}

/** A picked file's text. FileReader rather than `File.text()`, which older WebViews lack. */
function readText(f: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("The file couldn't be read."));
    reader.readAsText(f);
  });
}

export function CharacterExport({ id, name }: { id: number; name: string }) {
  const [busy, setBusy] = useState<"json" | "md" | null>(null);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  async function download(kind: "json" | "md") {
    setBusy(kind);
    setError("");
    setDone("");
    try {
      const { blob, filename } = await api.rpgExportCharacter(id, kind);
      save(blob, filename);
      setDone(`Saved ${filename}.`);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="rpg-card rpg-pad rpg-export" aria-label={`Export ${name}`}>
      <span className="rpg-t">Export</span>
      <span className="rpg-f">
        The backup brings {name} back whole with Import character; the sheet is for reading.
      </span>
      <button
        type="button"
        className="rpg-btn"
        disabled={busy !== null}
        onClick={() => void download("json")}
      >
        {busy === "json" ? "Exporting…" : "Backup (JSON)"}
      </button>
      <button
        type="button"
        className="rpg-btn"
        disabled={busy !== null}
        onClick={() => void download("md")}
      >
        {busy === "md" ? "Exporting…" : "Sheet (Markdown)"}
      </button>
      {done && <p className="rpg-msg ok">{done}</p>}
      {error && <p className="rpg-msg bad">{error}</p>}
    </section>
  );
}

export function ImportCharacter({ onImported }: { onImported: (c: RpgCharacter) => void }) {
  const file = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function read(f: File) {
    setBusy(true);
    setError("");
    try {
      const text = await readText(f);
      if (!isTravellerBackup(text)) {
        setError("Only a Traveller's backup imports here.");
        return;
      }
      onImported(await api.rpgImportCharacter(text));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button
        type="button"
        className="rpg-btn"
        disabled={busy}
        onClick={() => file.current?.click()}
      >
        {busy ? "Importing…" : "Import character"}
      </button>
      <input
        ref={file}
        type="file"
        accept="application/json,.json"
        hidden
        aria-label="Character backup file"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) void read(f);
          e.target.value = "";
        }}
      />
      {error && <p className="rpg-msg bad">{error}</p>}
    </>
  );
}

/** Only Traveller shows in the GUI (owner, 2026-12-12), so a dice-pool backup would import
 * into a list that hides it. A file that isn't JSON passes, for the box to say what's wrong. */
function isTravellerBackup(text: string): boolean {
  try {
    const raw: unknown = JSON.parse(text);
    const ch = (raw as { character?: { ruleset?: unknown } } | null)?.character;
    return ch === undefined || ch === null || ch.ruleset === "traveller";
  } catch {
    return true;
  }
}
