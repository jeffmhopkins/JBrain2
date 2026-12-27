// The owner's own themes between this phone and the box. Kept apart from theme.ts so the
// screens that paint a theme without a session (the debug console, a shared map) never pull
// in the API client.

import { api } from "./api/client";
import { getOwnThemes, setOwnThemes } from "./theme";
import { type Theme, asColors } from "./themeColors";

// Bumped by every local change, so a read that left before it can't put the old list back.
let edits = 0;

function fromBox(list: { id: string; name: string; colors: Record<string, string> }[]): Theme[] {
  const out: Theme[] = [];
  for (const t of list) {
    const colors = asColors(t.colors);
    if (colors) out.push({ id: t.id, name: t.name, colors });
  }
  return out;
}

/** Read the box's list into the cache. A failure, or an edit made meanwhile, keeps ours. */
export async function syncOwnThemes(): Promise<Theme[]> {
  const at = edits;
  try {
    const themes = fromBox(await api.getThemes());
    if (at !== edits) return getOwnThemes();
    if (JSON.stringify(themes) !== JSON.stringify(getOwnThemes())) setOwnThemes(themes);
    return themes;
  } catch {
    return getOwnThemes();
  }
}

/** Keep a changed list on this phone and paint it, before the box has it. */
export function keepOwnThemes(themes: Theme[]): void {
  edits += 1;
  setOwnThemes(themes);
}

/** Write the whole list to the box. */
export async function pushOwnThemes(themes: Theme[]): Promise<void> {
  await api.putThemes(themes);
}
