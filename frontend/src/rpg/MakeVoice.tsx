// A new voice for someone at the table (owner, 2026-12-31: "each character should have a voice
// section where we can describe the voice and lock it in"): Settings' Add a voice sheet,
// opened on Describe with who they are already written, or on Record. What is kept is one of
// the owner's voices, so the character speaks in exactly that voice from then on.

import { useState } from "react";
import { type AddMode, AddVoiceSheet } from "../components/VoiceClones";
import { designReady } from "../voices";

export function MakeVoice({
  who,
  idea,
  onMade,
}: {
  /** Whose voice it is: the sheet's title and the name it is kept under. */
  who: string;
  /** Who they are, for Describe to start from. */
  idea: string;
  /** The new voice's id, once the owner kept it. */
  onMade: (voice: string) => void;
}) {
  const [open, setOpen] = useState<AddMode | null>(null);
  return (
    <>
      <div className="rpg-vc-make">
        {designReady() && (
          <button type="button" className="rpg-btn sm" onClick={() => setOpen("describe")}>
            Describe a voice
          </button>
        )}
        <button type="button" className="rpg-btn sm" onClick={() => setOpen("rec")}>
          Record a voice
        </button>
      </div>
      {open && (
        <AddVoiceSheet
          initialMode={open}
          initialDescription={idea}
          initialName={who.slice(0, 40)}
          title={`A voice for ${who}`}
          onClose={() => setOpen(null)}
          onSaved={(clone) => {
            setOpen(null);
            onMade(clone.voice);
          }}
        />
      )}
    </>
  );
}
