// The image launcher (docs/archive/IMAGE_LAUNCHER_PLAN.md "Wave L1", reference mock
// docs/mocks/image-launcher/launcher-b-gallery.html). A card-launcher destination
// that drives on-box renders DIRECTLY with FLUX.2 [klein] 4B, or the 9B behind the
// HD switch, beside the loaded language model (nothing is unloaded on its own; a
// render that won't fit is refused with the reason, and the owner may then say yes
// to unloading the language model for that one render, as on the Music screen).
// Not a chat surface: only a one-line "ask jerv in chat" note, never a chat
// affordance. Violet image accent.
//
// Renders go through api.generateImage/editImage — the L3 direct-render API in
// production, api/mock.ts fixtures under dev:mock. The by-id <img> srcs come from
// the client URL builders (invariant #9: never a hand-authored URL). A failed
// render (model not installed, no room, ComfyUI down) surfaces the backend's message
// with a retry rather than spinning forever.

import { type ChangeEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { Lightbox } from "../agent/views/Lightbox";
import { EditCompare, ImageFrame, useRetryingImage } from "../agent/views/registry";
import {
  ApiError,
  type EditImageRequest,
  type GenerateImageRequest,
  type GeneratedImageOut,
  IMAGE_HD_EDIT_MODEL_ID,
  IMAGE_HD_MODEL_ID,
  IMAGE_NSFW_EDIT_MODEL_ID,
  IMAGE_NSFW_MODEL_ID,
  type ImageAspect,
  type ImageResolution,
  api,
  generatedImageThumbUrl,
  generatedImageUrl,
} from "../api/client";
import { EngineBanner } from "../components/EngineBanner";
import { TopBarVitals } from "../components/TopBarVitals";
import { WriteHelp, type WriteHelpMode } from "../components/WriteHelp";
import { ChevronLeftIcon, ImageIcon, PlusIcon, XIcon } from "../components/icons";
import type { SyncStatus } from "../notes/useNotes";
import { useArmed } from "../review/useArmed";

// Mirrors the backend's presets (jbrain.image_gen.render): the long edge is the
// resolution's square edge, the short edge scales by the ratio, both snapped to 64.
const ASPECT: Record<ImageAspect, { label: string; frac: [number, number] }> = {
  square: { label: "1:1", frac: [1, 1] },
  portrait: { label: "3:4", frac: [0.75, 1] },
  landscape: { label: "4:3", frac: [1, 0.75] },
  tall: { label: "9:16", frac: [0.5625, 1] },
  wide: { label: "16:9", frac: [1, 0.5625] },
};
const EDGE: Record<ImageResolution, number> = { tiny: 512, small: 768, medium: 1024, large: 1280 };
const ASPECTS = Object.keys(ASPECT) as ImageAspect[];
const RESOLUTIONS: ImageResolution[] = ["tiny", "small", "medium", "large"];
// The writing help's route takes at most this much text (api/image_assist.py).
const PROMPT_MAX = 2000;

interface GenConfig {
  aspect: ImageAspect;
  resolution: ImageResolution;
  seed: string;
  hd: boolean;
  // The NSFW LoRA rides the 9B only, so it counts only while `hd` is on.
  nsfw: boolean;
}
interface EditConfig {
  resolution: ImageResolution;
  seed: string;
  hd: boolean;
  // As on generate; an NSFW edit takes only a render the box generated, and no references.
  nsfw: boolean;
}

const QUALITIES: Array<{ value: "standard" | "hd"; label: string }> = [
  { value: "standard", label: "Standard" },
  { value: "hd", label: "HD" },
];

const NSFW_IDS: ReadonlySet<string | null> = new Set([
  IMAGE_NSFW_MODEL_ID,
  IMAGE_NSFW_EDIT_MODEL_ID,
]);

function isNsfw(g: GeneratedImageOut): boolean {
  return NSFW_IDS.has(g.model);
}

// What the NSFW edit may start from, as the server rules it: a plain generate is text alone and
// an NSFW render's own chain was held to this, while a plain edit may have begun as an upload.
function boxMade(g: GeneratedImageOut): boolean {
  return g.kind === "generate" || isNsfw(g);
}

function nsfwEdit(c: EditConfig): boolean {
  return c.hd && c.nsfw;
}

function editModel(c: EditConfig): string | null {
  if (!c.hd) return null;
  return c.nsfw ? IMAGE_NSFW_EDIT_MODEL_ID : IMAGE_HD_EDIT_MODEL_ID;
}

// The chosen edit source: a prior render (id known, dims/model carried for the
// summary) or an uploaded file (objectURL for the before-preview).
interface EditSource {
  kind: "render" | "upload";
  id: string | null;
  file: File | null;
  previewUrl: string;
  name: string;
  width: number;
  height: number;
  model: string | null;
  seed: number | null;
  // Whether an NSFW edit may take it (`boxMade`); never an upload.
  boxMade: boolean;
  // An NSFW render, which only the NSFW edit may take.
  nsfw: boolean;
}

// queued → rendering, then the reveal — an honest phased sequence (no fake
// progress bar). reduced-motion shows the same text without the shimmer/spinner.
const PHASES = ["queued — ComfyUI is free, starting…", "rendering… beside the language model"];
const PHASES_FREED = ["unloading the language model…", "rendering… language model unloaded"];
const PHASE_MS = 700;

// The owner-facing reason a render failed. The API carries an actionable detail
// (the model isn't installed yet, or there's no room beside the language model);
// anything else is a
// reachability problem, stated plainly.
function renderErrorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  return "the render didn't complete — is ComfyUI running?";
}

// A 503 is the co-load refusal (its detail carries the numbers): the one failure an
// unload of the language model can fix.
function isNoRoom(err: unknown): boolean {
  return err instanceof ApiError && err.status === 503;
}

type RenderState =
  | { phase: "idle" }
  | { phase: "queued" | "rendering"; step: number; freed: boolean }
  | { phase: "done"; result: GeneratedImageOut; beforeSrc: string | null }
  | {
      phase: "error";
      message: string;
      noroom: boolean;
      freed: boolean;
      // What was refused, so "unload and render" sends that render even if the form changed.
      cfg: GenConfig | EditConfig;
    };

function genDims(c: GenConfig): [number, number] {
  const [fw, fh] = ASPECT[c.aspect].frac;
  const edge = EDGE[c.resolution];
  const snap = (v: number): number => Math.max(64, Math.round(v / 64) * 64);
  return [snap(edge * fw), snap(edge * fh)];
}
function seedLabel(seed: string): string {
  return seed.trim() ? seed.trim() : "random";
}
function parseSeed(seed: string): number | null {
  const n = Number(seed.trim());
  return seed.trim() && Number.isFinite(n) ? Math.trunc(n) : null;
}

function reducedMotion(): boolean {
  return (
    typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

export function ImageScreen({
  onClose,
  onOpenVitals,
  syncStatus = "synced",
}: {
  onClose: () => void;
  onOpenVitals?: () => void;
  syncStatus?: SyncStatus;
}): ReactNode {
  const [tab, setTabRaw] = useState<Tab>("generate");
  const [gallery, setGallery] = useState<GeneratedImageOut[]>([]);
  // Edit's "pick from gallery" opens the Gallery tab to choose a source; leaving it ends that.
  const [pickMode, setPickMode] = useState(false);
  const [lightbox, setLightbox] = useState<GeneratedImageOut | null>(null);
  const [zoom, setZoom] = useState<string | null>(null);

  const [genCfg, setGenCfg] = useState<GenConfig>({
    aspect: "square",
    resolution: "medium",
    seed: "",
    hd: false,
    nsfw: false,
  });
  const [editCfg, setEditCfg] = useState<EditConfig>({
    resolution: "medium",
    seed: "",
    hd: false,
    nsfw: false,
  });
  // Whether the 9B's weights are on the box; null until the settings answer (or an older
  // backend), which leaves HD selectable and lets the render's own 400 say what's missing.
  const [hdReady, setHdReady] = useState<boolean | null>(null);
  const [nsfwReady, setNsfwReady] = useState<boolean | null>(null);
  const [genCardOpen, setGenCardOpen] = useState(true);
  const [editCardOpen, setEditCardOpen] = useState(true);
  const [genPrompt, setGenPrompt] = useState("");
  const [editPrompt, setEditPrompt] = useState("");
  const [editSource, setEditSource] = useState<EditSource | null>(null);
  const [refs, setRefs] = useState<(File | null)[]>([null, null]);

  const [genRender, setGenRender] = useState<RenderState>({ phase: "idle" });
  const [editRender, setEditRender] = useState<RenderState>({ phase: "idle" });
  const [seedCopied, setSeedCopied] = useState(false);

  const bodyRef = useRef<HTMLDivElement>(null);

  // A new tab opens at its top, not at the scroll the last tab left (the old gallery overlay did).
  function setTab(t: Tab): void {
    if (t === tab) return;
    setPickMode(false);
    setTabRaw(t);
    bodyRef.current?.scrollTo?.({ top: 0 });
  }

  useEffect(() => {
    let stale = false;
    api
      .getImageSettings()
      .then((s) => {
        if (stale) return;
        const hd = s.models.find((m) => m.id === IMAGE_HD_MODEL_ID);
        setHdReady(hd ? hd.enabled : null);
        const nsfw = s.models.find((m) => m.id === IMAGE_NSFW_MODEL_ID);
        setNsfwReady(nsfw ? nsfw.enabled : null);
        if (nsfw && !nsfw.enabled) {
          setGenCfg((c) => ({ ...c, nsfw: false }));
          setEditCfg((c) => ({ ...c, nsfw: false }));
        }
        if (hd && !hd.enabled) {
          // Picked before the answer came: a disabled HD must not stay selected.
          setGenCfg((c) => ({ ...c, hd: false }));
          setEditCfg((c) => ({ ...c, hd: false }));
        }
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, []);

  useEffect(() => {
    let stale = false;
    api
      .listGeneratedImages()
      .then((list) => {
        if (!stale) setGallery(list);
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, []);

  // Revoke an uploaded source's objectURL when it's replaced/cleared.
  useEffect(() => {
    const url = editSource?.kind === "upload" ? editSource.previewUrl : null;
    return () => {
      if (url) URL.revokeObjectURL(url);
    };
  }, [editSource]);

  function useRenderAsSource(g: GeneratedImageOut): void {
    setEditSource({
      kind: "render",
      id: g.id,
      file: null,
      previewUrl: generatedImageUrl(g.id),
      name: "from gallery",
      width: g.width,
      height: g.height,
      model: g.model,
      seed: g.seed,
      boxMade: boxMade(g),
      nsfw: isNsfw(g),
    });
    // Only the NSFW edit takes an NSFW render, so picking one switches it on.
    if (isNsfw(g)) setEditCfg((c) => ({ ...c, hd: true, nsfw: true }));
    setTab("edit");
    setLightbox(null);
  }

  // Destructive (DESIGN "Buttons"): the lightbox arms the delete; confirm drops
  // the row (blobs are keep-all), prunes the tile + live count, and closes the
  // lightbox. The render bytes are unaffected — only this gallery row goes.
  async function deleteRender(g: GeneratedImageOut): Promise<void> {
    try {
      await api.deleteGeneratedImage(g.id);
    } catch {
      return; // leave the tile in place if the delete didn't land
    }
    setGallery((prev) => prev.filter((x) => x.id !== g.id));
    setLightbox(null);
  }

  function onUploadSource(e: ChangeEvent<HTMLInputElement>): void {
    const file = e.target.files?.[0];
    if (!file) return;
    setEditSource({
      kind: "upload",
      id: null,
      file,
      previewUrl: URL.createObjectURL(file),
      name: file.name,
      width: 1024,
      height: 1024,
      model: null,
      seed: null,
      boxMade: false,
      nsfw: false,
    });
  }

  function onUploadRef(slot: number, e: ChangeEvent<HTMLInputElement>): void {
    const file = e.target.files?.[0];
    if (!file) return;
    setRefs((prev) => prev.map((r, i) => (i === slot ? file : r)));
  }

  // The writing help under each tab's text: the prompt composes for the chosen frame, and the
  // edit instruction gives each attached reference a role.
  function assist(field: "prompt" | "instruction", mode: WriteHelpMode, change: string) {
    return api.assistImage({
      field,
      mode,
      text: field === "prompt" ? genPrompt : editPrompt,
      change,
      aspect: genCfg.aspect,
      references: refs.filter((r) => r !== null).length,
    });
  }

  // The server holds both lines too; saying so here spares a render that would only be refused.
  const editBlocked: string | null = !editSource
    ? null
    : nsfwEdit(editCfg) && !editSource.boxMade
      ? "NSFW edits only a render the box generated: not an upload or an edit of one"
      : !nsfwEdit(editCfg) && editSource.nsfw
        ? "an NSFW render is edited with HD and NSFW on"
        : null;

  // The honest sequence: flip queued → rendering on a timer (or instantly under
  // reduced motion), await the render, then reveal. The await resolves quickly in
  // mock mode; the phase text is the truthful "what's happening", not a bar.
  // `freeLlm` is the owner's yes, given on the refusal, for this one render only.
  async function runRender(
    mode: "generate" | "edit",
    freeLlm = false,
    refused?: GenConfig | EditConfig,
  ): Promise<void> {
    const setRender = mode === "generate" ? setGenRender : setEditRender;
    const gen: GenConfig = refused && "aspect" in refused ? refused : genCfg;
    const edit: EditConfig = refused && !("aspect" in refused) ? refused : editCfg;
    const reduce = reducedMotion();
    setRender({ phase: "queued", step: 0, freed: freeLlm });

    let request: Promise<GeneratedImageOut>;
    let beforeSrc: string | null = null;
    if (mode === "generate") {
      const req: GenerateImageRequest = {
        prompt: genPrompt,
        aspect: gen.aspect,
        resolution: gen.resolution,
        seed: parseSeed(gen.seed),
        model: gen.hd ? (gen.nsfw ? IMAGE_NSFW_MODEL_ID : IMAGE_HD_MODEL_ID) : null,
        freeLlm,
      };
      request = api.generateImage(req);
    } else {
      if (!editSource) return;
      beforeSrc = editSource.previewUrl;
      const req: EditImageRequest = {
        prompt: editPrompt,
        resolution: edit.resolution,
        seed: parseSeed(edit.seed),
        sourceImageId: editSource.id,
        model: editModel(edit),
        freeLlm,
      };
      // The NSFW edit takes no references; the server refuses any it is sent.
      const files = nsfwEdit(edit) ? [] : refs.filter((r): r is File => r !== null);
      request = api.editImage(req, editSource.file, files);
    }

    if (!reduce) {
      await new Promise((r) => setTimeout(r, PHASE_MS));
      setRender({ phase: "rendering", step: 1, freed: freeLlm });
      await new Promise((r) => setTimeout(r, PHASE_MS));
    }
    try {
      const result = await request;
      setGallery((prev) => [result, ...prev]);
      setRender({ phase: "done", result, beforeSrc });
    } catch (err) {
      // A swallowed rejection would leave the spinner up forever (e.g. an
      // model not installed → 400, no room → 503, ComfyUI down → 502). Surface the
      // backend's message and let the owner retry.
      setRender({
        phase: "error",
        message: renderErrorMessage(err),
        noroom: isNoRoom(err),
        freed: freeLlm,
        cfg: mode === "generate" ? gen : edit,
      });
    }
  }

  function copySeed(seed: number | null): void {
    if (seed === null) return;
    try {
      navigator.clipboard?.writeText(String(seed));
    } catch {
      // best-effort; the seed is also shown in the meta line
    }
    setSeedCopied(true);
    setTimeout(() => setSeedCopied(false), 1600);
  }

  return (
    <div className="subscreen imgscreen">
      <header className="imgscreen-nav">
        <button type="button" className="back-btn" onClick={onClose} aria-label="Back">
          <ChevronLeftIcon size={22} />
          <span className="screen-title">Image</span>
        </button>
        {/* Music's header (owner, 2026-12-15): the house GPU chart linking to Box vitals. The
            gallery shortcut became the Gallery tab, and the always-on readiness dot said
            nothing the engine banner doesn't. */}
        <div className="imgscreen-nav-right">
          <TopBarVitals syncStatus={syncStatus} onOpen={onOpenVitals} />
        </div>
      </header>
      <EngineBanner />
      {/* Music's tab strip: the house segmented control, one panel per tab. */}
      <div className="seg-row imgtabs" role="tablist" aria-label="Image">
        {TABS.map((id) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            className={`seg${tab === id ? " seg-on" : ""}`}
            onClick={() => setTab(id)}
          >
            {TAB_LABEL[id]}
            {id === "gallery" && gallery.length > 0 && (
              <span className="imgtabs-cnt"> {gallery.length}</span>
            )}
          </button>
        ))}
      </div>

      <div className="screen-body imgscreen-body" ref={bodyRef}>
        {tab !== "gallery" && (
          <div className="imgscreen-residency">
            <span>
              <b>renders on-box</b> · FLUX.2 klein (4B, or 9B for HD), beside the language model
            </span>
          </div>
        )}

        {tab === "gallery" ? (
          <GalleryPane
            gallery={gallery}
            pickMode={pickMode}
            pickBoxMadeOnly={nsfwEdit(editCfg)}
            onPick={useRenderAsSource}
            onOpen={setLightbox}
          />
        ) : tab === "generate" ? (
          <section className="imgpanel" aria-label="Generate">
            <div className="imgfield">
              <label htmlFor="genPrompt">prompt</label>
              <textarea
                id="genPrompt"
                value={genPrompt}
                maxLength={PROMPT_MAX}
                onChange={(e) => setGenPrompt(e.target.value)}
                placeholder="describe the image — a calm subject, a setting, a light…"
              />
              <WriteHelp
                label="prompt"
                changeHint="What to change: make it night, a red coat, shot from below"
                value={genPrompt}
                onSet={setGenPrompt}
                ask={(mode, change) => assist("prompt", mode, change)}
              />
            </div>

            <ConfigCard
              open={genCardOpen}
              onToggle={() => setGenCardOpen((v) => !v)}
              summary={`${genCfg.hd ? (genCfg.nsfw ? "HD · NSFW · " : "HD · ") : ""}${genDims(genCfg)[0]}×${genDims(genCfg)[1]} · seed ${seedLabel(genCfg.seed)}`}
            >
              <QualityKnob
                hd={genCfg.hd}
                hdReady={hdReady}
                onChange={(hd) => setGenCfg((c) => ({ ...c, hd }))}
              />
              {genCfg.hd && (
                <NsfwKnob
                  on={genCfg.nsfw}
                  ready={nsfwReady}
                  hint="adult nudity, HD only · never in chat"
                  onChange={(nsfw) => setGenCfg((c) => ({ ...c, nsfw }))}
                />
              )}
              <Knob label="aspect" hint="ratio of the frame">
                <MiniSeg
                  five
                  options={ASPECTS.map((k) => ({ value: k, label: ASPECT[k].label }))}
                  value={genCfg.aspect}
                  onChange={(v) => setGenCfg((c) => ({ ...c, aspect: v }))}
                />
              </Knob>
              <Knob label="resolution" hint="medium = native ~1MP">
                <MiniSeg
                  options={RESOLUTIONS.map((k) => ({ value: k, label: k }))}
                  value={genCfg.resolution}
                  onChange={(v) => setGenCfg((c) => ({ ...c, resolution: v }))}
                />
              </Knob>
              <Knob label="seed" hint="blank = random">
                <input
                  type="number"
                  placeholder="random"
                  value={genCfg.seed}
                  onChange={(e) => setGenCfg((c) => ({ ...c, seed: e.target.value }))}
                />
              </Knob>
            </ConfigCard>

            <button
              type="button"
              className="imgbtn"
              disabled={isRunning(genRender)}
              onClick={() => void runRender("generate")}
            >
              Generate
            </button>
            <p className="imgnote">
              runs ComfyUI on-box · same can be asked of jerv in chat instead
            </p>

            <RenderResult
              state={genRender}
              onUseAsSource={useRenderAsSource}
              onCopySeed={copySeed}
              onZoom={setZoom}
              onRetry={(freeLlm, cfg) => void runRender("generate", freeLlm, cfg)}
              seedCopied={seedCopied}
            />
          </section>
        ) : (
          <section className="imgpanel" aria-label="Edit">
            <div className="imgfield">
              {/* biome-ignore lint/a11y/noLabelWithoutControl: the dropzone/upload is the control beneath this group label */}
              <label>source image</label>
              {editSource ? (
                <div className="imgsrc">
                  <span className="imgsrc-thumb">
                    <img src={editSource.previewUrl} alt="source" />
                  </span>
                  <span className="imgsrc-meta">
                    <span className="imgsrc-name">{editSource.name}</span>
                    <span className="imgsrc-dim">
                      {editSource.width} × {editSource.height}
                      {editSource.model ? ` · ${editSource.model}` : ""}
                      {editSource.seed !== null ? ` · seed ${editSource.seed}` : ""}
                    </span>
                  </span>
                  <button
                    type="button"
                    className="imgsrc-x"
                    onClick={() => setEditSource(null)}
                    aria-label="Remove source"
                  >
                    <XIcon size={16} />
                  </button>
                </div>
              ) : (
                <label className="imgdrop">
                  <ImageIcon size={26} />
                  <span className="imgdrop-t">
                    {nsfwEdit(editCfg)
                      ? "NSFW edits a render the box generated"
                      : "upload an image, or pick from the gallery"}
                  </span>
                  <span className="imgdrop-s">
                    {nsfwEdit(editCfg) ? (
                      <>
                        <b>choose a render</b> below · no uploads
                      </>
                    ) : (
                      <>
                        tap to load · or <b>choose a render</b> below
                      </>
                    )}
                  </span>
                  <input
                    type="file"
                    accept="image/*"
                    onChange={onUploadSource}
                    disabled={nsfwEdit(editCfg)}
                    hidden
                  />
                </label>
              )}
              <button
                type="button"
                className="imgpick"
                onClick={() => {
                  setTabRaw("gallery");
                  setPickMode(true);
                  bodyRef.current?.scrollTo?.({ top: 0 });
                }}
              >
                <ImageIcon size={14} /> pick from gallery
              </button>
            </div>

            {!nsfwEdit(editCfg) && (
              <div className="imgfield">
                {/* biome-ignore lint/a11y/noLabelWithoutControl: labels the two reference upload slots below */}
                <label>
                  references <span className="imgmuted">— up to 2, for style or compositing</span>
                </label>
                <div className="imgrefs">
                  {[0, 1].map((slot) => (
                    <RefSlot
                      key={slot}
                      file={refs[slot] ?? null}
                      onUpload={(e) => onUploadRef(slot, e)}
                      onClear={() => setRefs((prev) => prev.map((r, i) => (i === slot ? null : r)))}
                    />
                  ))}
                </div>
              </div>
            )}

            <div className="imgfield">
              <label htmlFor="editPrompt">edit instruction</label>
              <textarea
                id="editPrompt"
                className="imgedit-prompt"
                value={editPrompt}
                maxLength={PROMPT_MAX}
                onChange={(e) => setEditPrompt(e.target.value)}
                placeholder='what to change — "make the background a warm sunset"'
              />
              <WriteHelp
                label="edit instruction"
                changeHint="What to change: keep her face, only the sky, warmer light"
                value={editPrompt}
                onSet={setEditPrompt}
                ask={(mode, change) => assist("instruction", mode, change)}
              />
            </div>

            <ConfigCard
              open={editCardOpen}
              onToggle={() => setEditCardOpen((v) => !v)}
              summary={`${editCfg.hd ? (editCfg.nsfw ? "HD · NSFW · " : "HD · ") : ""}${editCfg.resolution} · seed ${seedLabel(editCfg.seed)}`}
            >
              <QualityKnob
                hd={editCfg.hd}
                hdReady={hdReady}
                onChange={(hd) => setEditCfg((c) => ({ ...c, hd }))}
              />
              {editCfg.hd && (
                <NsfwKnob
                  on={editCfg.nsfw}
                  ready={nsfwReady}
                  hint="only on a render the box generated · no uploads, no references"
                  onChange={(nsfw) => setEditCfg((c) => ({ ...c, nsfw }))}
                />
              )}
              <Knob label="aspect" hint="inherited from source">
                <div className="imgmseg">
                  <button type="button" className="on" disabled>
                    matches source image
                  </button>
                </div>
              </Knob>
              <Knob label="resolution" hint="medium = native ~1MP">
                <MiniSeg
                  options={RESOLUTIONS.map((k) => ({ value: k, label: k }))}
                  value={editCfg.resolution}
                  onChange={(v) => setEditCfg((c) => ({ ...c, resolution: v }))}
                />
              </Knob>
              <Knob label="seed" hint="blank = random">
                <input
                  type="number"
                  placeholder="random"
                  value={editCfg.seed}
                  onChange={(e) => setEditCfg((c) => ({ ...c, seed: e.target.value }))}
                />
              </Knob>
            </ConfigCard>

            <button
              type="button"
              className="imgbtn"
              disabled={!editSource || editBlocked !== null || isRunning(editRender)}
              onClick={() => void runRender("edit")}
            >
              Apply edit
            </button>
            {editBlocked && <p className="imgnote">{editBlocked}</p>}
            <p className="imgnote">
              edits the source on-box · same can be asked of jerv in chat instead
            </p>

            <RenderResult
              state={editRender}
              onUseAsSource={useRenderAsSource}
              onCopySeed={copySeed}
              onZoom={setZoom}
              onRetry={(freeLlm, cfg) => void runRender("edit", freeLlm, cfg)}
              seedCopied={seedCopied}
            />
          </section>
        )}
      </div>

      {lightbox && (
        <LightboxCard
          image={lightbox}
          onClose={() => setLightbox(null)}
          onUseAsSource={useRenderAsSource}
          onCopySeed={copySeed}
          onDelete={deleteRender}
          seedCopied={seedCopied}
        />
      )}

      {zoom && <Lightbox src={zoom} alt="render" onClose={() => setZoom(null)} />}
    </div>
  );
}

function isRunning(state: RenderState): boolean {
  return state.phase === "queued" || state.phase === "rendering";
}

function ConfigCard({
  open,
  summary,
  onToggle,
  children,
}: {
  open: boolean;
  summary: string;
  onToggle: () => void;
  children: ReactNode;
}): ReactNode {
  return (
    <div className={`imgcard${open ? " open" : ""}`}>
      <button type="button" className="imgcard-head" onClick={onToggle} aria-expanded={open}>
        <span className="imgcard-title">configuration</span>
        <span className="imgcard-summary">{summary}</span>
        <span className="imgcard-caret" aria-hidden="true">
          <ChevronLeftIcon size={16} />
        </span>
      </button>
      {open && <div className="imgcard-body">{children}</div>}
    </div>
  );
}

function Knob({
  label,
  hint,
  children,
}: { label: string; hint: string; children: ReactNode }): ReactNode {
  return (
    <div className="imgrow">
      <div className="imgrow-head">
        <span className="imgrow-label">{label}</span>
        <span className="imgrow-hint">{hint}</span>
      </div>
      {children}
    </div>
  );
}

// The NSFW LoRA's switch, shown only while HD is on (it rides the 9B alone).
function NsfwKnob({
  on,
  ready,
  hint,
  onChange,
}: {
  on: boolean;
  ready: boolean | null;
  hint: string;
  onChange: (on: boolean) => void;
}): ReactNode {
  return (
    <Knob
      label="nsfw"
      hint={ready === false ? "the NSFW LoRA isn't downloaded yet: Ops → Update fetches it" : hint}
    >
      <div className="imgmseg">
        {[false, true].map((v) => (
          <button
            key={String(v)}
            type="button"
            className={on === v ? "on" : ""}
            aria-pressed={on === v}
            aria-label={v ? "NSFW on" : "NSFW off"}
            disabled={v && ready === false}
            onClick={() => onChange(v)}
          >
            {v ? "On" : "Off"}
          </button>
        ))}
      </div>
    </Knob>
  );
}

// Standard is the 4B, HD the 9B: a per-render switch like Music's XL. HD stays
// selectable until the settings say its weights are missing.
function QualityKnob({
  hd,
  hdReady,
  onChange,
}: {
  hd: boolean;
  hdReady: boolean | null;
  onChange: (hd: boolean) => void;
}): ReactNode {
  return (
    <Knob
      label="model"
      hint={
        hdReady === false
          ? "HD isn't downloaded yet: Ops → Update fetches it"
          : "HD is the 9B: finer detail, slower"
      }
    >
      <div className="imgmseg">
        {QUALITIES.map((q) => {
          const on = (q.value === "hd") === hd;
          return (
            <button
              key={q.value}
              type="button"
              className={on ? "on" : ""}
              aria-pressed={on}
              disabled={q.value === "hd" && hdReady === false}
              onClick={() => onChange(q.value === "hd")}
            >
              {q.label}
            </button>
          );
        })}
      </div>
    </Knob>
  );
}

function MiniSeg<T extends string>({
  options,
  value,
  onChange,
  five = false,
}: {
  options: Array<{ value: T; label: string }>;
  value: T;
  onChange: (value: T) => void;
  five?: boolean;
}): ReactNode {
  return (
    <div className={`imgmseg${five ? " five" : ""}`}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          className={value === o.value ? "on" : ""}
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function RefSlot({
  file,
  onUpload,
  onClear,
}: {
  file: File | null;
  onUpload: (e: ChangeEvent<HTMLInputElement>) => void;
  onClear: () => void;
}): ReactNode {
  const url = file ? URL.createObjectURL(file) : null;
  useEffect(() => {
    return () => {
      if (url) URL.revokeObjectURL(url);
    };
  }, [url]);
  if (file && url) {
    return (
      <div className="imgrefslot filled">
        <img src={url} alt="reference" />
        <button
          type="button"
          className="imgrefslot-x"
          onClick={onClear}
          aria-label="Remove reference"
        >
          <XIcon size={12} />
        </button>
      </div>
    );
  }
  return (
    <label className="imgrefslot">
      <PlusIcon size={20} />
      <input type="file" accept="image/*" onChange={onUpload} hidden aria-label="Add reference" />
    </label>
  );
}

function metaLine(g: GeneratedImageOut): string {
  return `${g.width}×${g.height} · ${g.model}${g.seed !== null ? ` · seed ${g.seed}` : ""}`;
}

function RenderResult({
  state,
  onUseAsSource,
  onCopySeed,
  onZoom,
  onRetry,
  seedCopied,
}: {
  state: RenderState;
  onUseAsSource: (g: GeneratedImageOut) => void;
  onCopySeed: (seed: number | null) => void;
  onZoom: (src: string) => void;
  // A plain retry reads the form; the unload resends the refused render (`cfg`).
  onRetry: (freeLlm: boolean, cfg?: GenConfig | EditConfig) => void;
  seedCopied: boolean;
}): ReactNode {
  const [asking, setAsking] = useState(false);
  // A new render, or a new result, closes a confirm left open on the one before.
  // biome-ignore lint/correctness/useExhaustiveDependencies: closing on any new state is the point
  useEffect(() => setAsking(false), [state]);
  if (state.phase === "idle") return null;

  if (state.phase === "error") {
    const offer = state.noroom && !state.freed;
    return (
      <div className="imgresult" aria-live="polite">
        <div className="imgstage imgstage-error">
          <p className="imgerror">{state.message}</p>
          {asking && offer ? (
            <fieldset className="imglend">
              <legend>Unload the language model?</legend>
              <p>
                It unloads for this one picture. Until it ends, jerv and chat can't answer and
                background jobs wait. It reloads on its own when the render finishes, fails or is
                stopped.
              </p>
              <div className="imgactions">
                <button
                  type="button"
                  className="imgchip"
                  onClick={() => {
                    setAsking(false);
                    onRetry(true, state.cfg);
                  }}
                >
                  unload and render
                </button>
                <button type="button" className="imgchip" onClick={() => setAsking(false)}>
                  cancel
                </button>
              </div>
            </fieldset>
          ) : (
            <div className="imgactions">
              {/* A yes covers one render: trying again asks again. */}
              <button type="button" className="imgchip" onClick={() => onRetry(false)}>
                try again
              </button>
              {offer ? (
                <button type="button" className="imgchip" onClick={() => setAsking(true)}>
                  unload the language model and render
                </button>
              ) : null}
            </div>
          )}
        </div>
      </div>
    );
  }

  if (state.phase !== "done") {
    return (
      <div className="imgresult" aria-live="polite">
        <div className="imgstage imgstage-pending">
          <span className="imgspin" aria-hidden="true" />
          <span className="imgphase">{(state.freed ? PHASES_FREED : PHASES)[state.step]}</span>
        </div>
      </div>
    );
  }

  const g = state.result;
  const src = generatedImageUrl(g.id);
  return (
    <div className="imgresult">
      {g.kind === "edit" && state.beforeSrc ? (
        <EditCompare
          beforeSrc={state.beforeSrc}
          afterSrc={src}
          width={g.width}
          height={g.height}
          alt={g.prompt || "edited image"}
        />
      ) : (
        <ImageFrame
          src={src}
          alt={g.prompt || "generated image"}
          width={g.width}
          height={g.height}
        />
      )}
      <div className="imgmeta">{metaLine(g)}</div>
      <div className="imgactions">
        <button type="button" className="imgchip" onClick={() => onUseAsSource(g)}>
          use as edit source
        </button>
        <button
          type="button"
          className={`imgchip${seedCopied ? " done" : ""}`}
          disabled={g.seed === null}
          onClick={() => onCopySeed(g.seed)}
        >
          {seedCopied ? "copied" : "copy seed"}
        </button>
        {g.kind === "generate" && (
          <button type="button" className="imgchip" onClick={() => onZoom(src)}>
            expand
          </button>
        )}
      </div>
    </div>
  );
}

// The Gallery tab: an IMAGE-ONLY 2-col masonry, newest first, a kind badge per tile. Reached
// from Edit's "pick from gallery", a tap sets the edit source directly; otherwise it opens the
// lightbox. Empty = one sentence.
function GalleryPane({
  gallery,
  pickMode,
  pickBoxMadeOnly,
  onPick,
  onOpen,
}: {
  gallery: GeneratedImageOut[];
  pickMode: boolean;
  // An NSFW edit's pick: only what the box generated is tappable.
  pickBoxMadeOnly: boolean;
  onPick: (g: GeneratedImageOut) => void;
  onOpen: (g: GeneratedImageOut) => void;
}): ReactNode {
  return (
    <section className="imggallery" aria-label="Gallery">
      <p className="imggallery-hint">
        {pickMode
          ? "tap a render to use it as the edit source"
          : "every render on this device · owner-only, never a note · tap to view"}
      </p>
      {gallery.length === 0 ? (
        <p className="imggallery-empty">
          nothing rendered yet — generate an image and it lands here.
        </p>
      ) : (
        <div className="imggallery-grid">
          {gallery.map((g) => (
            <GalleryTile
              key={g.id}
              image={g}
              disabled={pickMode && pickBoxMadeOnly && !boxMade(g)}
              onTap={() => (pickMode ? onPick(g) : onOpen(g))}
            />
          ))}
        </div>
      )}
    </section>
  );
}

// One gallery tile. It shows the small thumbnail, loads only when scrolled near (the width and
// height reserve its place, so tiles below the fold really are below it), and retries the way a
// chat picture does (`useRetryingImage`): the gallery asks for many pictures at once, and one
// dropped connection used to leave dozens broken with their prompt text spilling over the tile
// until a reload. A tile that gives up says so plainly, and a tap on it tries again instead of
// opening it (a Retry button can't sit inside the tile's own button).
// The backend's GALLERY_THUMB_MAX_RATIO (jbrain/media.py): a tile is never taller than this.
const THUMB_MAX_RATIO = 3;

function GalleryTile({
  image,
  disabled,
  onTap,
}: {
  image: GeneratedImageOut;
  disabled: boolean;
  onTap: () => void;
}): ReactNode {
  const img = useRetryingImage(generatedImageThumbUrl(image.id));
  // The thumbnail shows at most the top THUMB_MAX_RATIO widths of a tall capture, so the
  // reserved space matches what loads and the columns don't jump under the reader.
  const shown =
    image.width && image.height
      ? { w: image.width, h: Math.min(image.height, image.width * THUMB_MAX_RATIO) }
      : null;
  const shape = shown ? { aspectRatio: `${shown.w} / ${shown.h}` } : undefined;
  return (
    <button
      type="button"
      className={img.failed ? "imgtile imgtile--failed" : "imgtile"}
      disabled={disabled}
      onClick={img.failed ? img.retry : onTap}
      aria-label={
        img.failed
          ? `${image.kind} render didn't load, tap to retry`
          : `${image.kind} render ${image.width}×${image.height}`
      }
    >
      <span className="imgtile-kind">{image.kind}</span>
      {img.showImg ? (
        <img
          src={img.src}
          alt={image.prompt || `${image.kind} render`}
          width={shown?.w}
          height={shown?.h}
          loading="lazy"
          decoding="async"
          onError={img.onError}
        />
      ) : img.failed ? (
        <span className="imgtile-retry">Picture didn't load · tap to retry</span>
      ) : (
        <span className="imgtile-wait" style={shape} aria-hidden="true" />
      )}
    </button>
  );
}

function LightboxCard({
  image,
  onClose,
  onUseAsSource,
  onCopySeed,
  onDelete,
  seedCopied,
}: {
  image: GeneratedImageOut;
  onClose: () => void;
  onUseAsSource: (g: GeneratedImageOut) => void;
  onCopySeed: (seed: number | null) => void;
  onDelete: (g: GeneratedImageOut) => void;
  seedCopied: boolean;
}): ReactNode {
  // Tap-again confirm for the destructive delete (DESIGN "Buttons"): first tap
  // arms to a filled-rose "tap again…" that auto-disarms in ~3s; second confirms.
  const [armed, tap] = useArmed();
  const deleteArmed = armed === "delete";
  return (
    <div className="imglb" aria-label="Render detail">
      {/* biome-ignore lint/a11y/useKeyWithClickEvents: the close + card buttons cover keyboard; the backdrop tap is a pointer convenience */}
      <div className="imglb-top" onClick={onClose}>
        <img src={generatedImageUrl(image.id)} alt={image.prompt || "render"} />
      </div>
      <div className="imglb-card">
        <span className="imglb-grip" aria-hidden="true" />
        <div className="imglb-meta">
          <span className="imglb-kind">{image.kind}</span>
          <span>{metaLine(image)}</span>
        </div>
        <div className="imgactions">
          <button type="button" className="imgchip" onClick={() => onUseAsSource(image)}>
            use as edit source
          </button>
          <button
            type="button"
            className={`imgchip${seedCopied ? " done" : ""}`}
            disabled={image.seed === null}
            onClick={() => onCopySeed(image.seed)}
          >
            {seedCopied ? "copied" : "copy seed"}
          </button>
          <button
            type="button"
            className={`imgchip imgchip-danger${deleteArmed ? " armed" : ""}`}
            onClick={() => {
              if (tap("delete")) onDelete(image);
            }}
            onBlur={() => deleteArmed && tap("delete")}
          >
            {deleteArmed ? "tap again — deletes this render" : "delete"}
          </button>
          <button type="button" className="imgchip" onClick={onClose}>
            close
          </button>
        </div>
      </div>
    </div>
  );
}

type Tab = "generate" | "edit" | "gallery";
const TABS: Tab[] = ["generate", "edit", "gallery"];
const TAB_LABEL: Record<Tab, string> = {
  generate: "Generate",
  edit: "Edit",
  gallery: "Gallery",
};
