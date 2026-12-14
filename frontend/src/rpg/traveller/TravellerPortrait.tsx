// The Traveller's face on the sheet: a profile-picture avatar beside the name, and, on a tap,
// the shared picture sheet (components/PictureEditor.tsx) that holds every way to change it.

import { type TravellerView, api } from "../../api/client";
import { PictureSheet, usePictureEditor } from "../../components/PictureEditor";
import { Portrait } from "../CharacterView";

/** The sheet's header: the face as a round avatar beside the name. Tapping it opens the
 * portrait sheet, so the header itself carries no buttons. */
export function TravellerPortrait({
  view,
  onSaved,
}: {
  view: TravellerView;
  onSaved: (url: string) => void;
}) {
  const editor = usePictureEditor({
    paint: () => api.rpgPaintPortrait(view.id),
    edit: (change, source) => api.rpgEditPortrait(view.id, change, source),
    keep: async (blob) => onSaved(await api.rpgUploadPortrait(view.id, blob)),
  });
  return (
    <section className="tv-head-row">
      <button
        type="button"
        className="tv-avatar"
        aria-label={view.portrait_url ? `Open ${view.name}'s portrait` : "Add a portrait"}
        onClick={editor.show}
      >
        <Portrait c={{ name: view.name, portrait_url: view.portrait_url ?? null }} size="lg" />
      </button>
      <span className="rpg-hero-name">{view.name}</span>
      {editor.open && (
        <PictureSheet
          editor={editor}
          current={view.portrait_url ?? null}
          words={{
            title: `${view.name}'s portrait`,
            alt: `${view.name}'s portrait`,
            keep: "Keep this portrait",
            paint: "Paint a new one",
            changeHint: "What to change: a scar over one eye, a green parrot, a flight jacket.",
            footnote:
              "Painted from their appearance on the box. Edits change the picture shown above.",
            fileLabel: "Portrait file",
          }}
          empty={
            <span className="pic-img rpg-av" aria-hidden="true">
              {view.name.charAt(0).toUpperCase()}
            </span>
          }
        />
      )}
    </section>
  );
}
