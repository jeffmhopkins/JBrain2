// Server settings → The assistant → Medicines & conditions (MEDICAL_REFS.md): the box's
// own copies of NLM's RxNorm and MedlinePlus. Brain's medicine and condition lookups read them
// first, so a match never leaves the box and needs no approval; only a miss asks to go online.
// Each downloads, updates or is removed from here, never from a shell.

import { useCallback, useEffect, useState } from "react";
import { type MedicalRefSource, api } from "../api/client";
import { SettingHint } from "../components/SettingsControls";
import { RefRow, refRunning } from "../food/FoodRefsSheet";

const POLL_MS = 2000;

const ABOUT: Record<MedicalRefSource["id"], string> = {
  rxnorm:
    "Every US prescription drug: ingredients, brands, strengths and forms. Updated monthly by the National Library of Medicine.",
  medlineplus:
    "Plain-language overviews of about a thousand conditions, tests and health topics. Updated most weekdays.",
};

const NOUN: Record<MedicalRefSource["id"], string> = {
  rxnorm: "drugs",
  medlineplus: "topics",
};

export type MedicalRefsState = {
  sources: MedicalRefSource[] | null;
  error: string | null;
  install: (id: MedicalRefSource["id"]) => Promise<void>;
  remove: (id: MedicalRefSource["id"]) => Promise<void>;
};

export function useMedicalRefs(): MedicalRefsState {
  const [sources, setSources] = useState<MedicalRefSource[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const got = await api.medicalRefs();
      // A box older than this screen has no such route, and answers with something else.
      setSources(Array.isArray(got) ? got : null);
      setError(null);
    } catch {
      setError("Couldn't read the medical tables on the box.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const anyRunning = sources?.some(refRunning) ?? false;
  useEffect(() => {
    if (!anyRunning) return;
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [anyRunning, load]);

  return {
    sources,
    error,
    install: async (id) => {
      try {
        setSources(await api.medicalInstallRef(id));
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    },
    remove: async (id) => {
      try {
        await api.medicalRemoveRef(id);
        await load();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    },
  };
}

export function medicalRefsSummary(m: MedicalRefsState): string {
  if (!m.sources) return "";
  if (m.sources.some(refRunning)) return "Downloading…";
  const ready = m.sources.filter((s) => s.rows > 0).length;
  if (ready === m.sources.length) return "On the box";
  return ready ? `${ready} of ${m.sources.length} on the box` : "Not downloaded";
}

export function MedicalRefsLines({ m }: { m: MedicalRefsState }) {
  return (
    <div className="food-refs">
      <SettingHint>
        Brain looks medicines and conditions up here first, so a match never leaves the box. Only
        when neither table has it does Brain ask you before looking it up online.
      </SettingHint>
      {m.sources === null && !m.error && <SettingHint>Loading…</SettingHint>}
      {m.sources && (
        <ul className="food-ref-list">
          {m.sources.map((s) => (
            <RefRow
              key={s.id}
              source={s}
              license={s.license}
              about={ABOUT[s.id] ?? ""}
              noun={NOUN[s.id] ?? "rows"}
              onInstall={() => m.install(s.id)}
              onRemove={() => m.remove(s.id)}
            />
          ))}
        </ul>
      )}
      {m.error && (
        <p className="food-error-line" role="alert">
          {m.error}
        </p>
      )}
    </div>
  );
}
