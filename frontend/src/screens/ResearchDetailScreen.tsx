// The Research Library detail layer (docs/reference/DESIGN.md "Research Library"). A
// slide-up layer over the list, like the list/wiki/entity views: own TopBar + swipe-down
// exit. A report renders its provenance strip + report_md through the shared <Markdown>
// path (the same renderer an assistant turn and the deep_research_report view use); a video
// renders the settled <VideoAnalysis> card (YouTube embed via video_id, filmstrip, summary
// + transcript). The per-item actions (open-in-jerv / copy / download / open-source) live on
// the list's consolidated ⋯ menu (ResearchScreen), not here — this layer is pure reading.

import { useEffect, useRef, useState } from "react";
import { ReportPlayer, type ReportReadAloud } from "../agent/ReportPlayer";
import { type CiteTarget, Markdown } from "../agent/markdown";
import { useReadAloud } from "../agent/useReadAloud";
import { type ReportDetail, type VideoDetail, api } from "../api/client";
import { transcriptWords } from "../components/AudioTranscript";
import { TopBar } from "../components/TopBar";
import { VideoAnalysis } from "../components/VideoAnalysis";
import type { SyncStatus } from "../notes/useNotes";
import type { ResearchKind } from "./ResearchScreen";

const SWIPE_DOWN_PX = 112;

type State =
  | { phase: "loading" }
  | { phase: "error" }
  | { phase: "report"; report: ReportDetail }
  | { phase: "video"; video: VideoDetail };

interface ResearchDetailScreenProps {
  kind: ResearchKind;
  /** A report uuid, or a video's video_id. */
  id: string;
  syncStatus: SyncStatus;
  onClose: () => void;
}

export function ResearchDetailScreen({ kind, id, syncStatus, onClose }: ResearchDetailScreenProps) {
  const [state, setState] = useState<State>({ phase: "loading" });
  const swipeStart = useRef<{ x: number; y: number } | null>(null);
  // Read-aloud for the opened report — the same TTS the deep-research card offers, so a report
  // reached through the Research Library can be played here without pasting it into chat. Gated on
  // the brain_read_aloud setting + a usable engine (device voice or the box's piper voices); when
  // unavailable the body simply renders no play control. Unmounting the layer stops any playback.
  const readAloud = useReadAloud();

  useEffect(() => {
    let stale = false;
    setState({ phase: "loading" });
    const load =
      kind === "report"
        ? api.researchReport(id).then((report) => ({ phase: "report", report }) as const)
        : api.researchVideo(id).then((video) => ({ phase: "video", video }) as const);
    load
      .then((next) => {
        if (!stale) setState(next);
      })
      .catch(() => {
        if (!stale) setState({ phase: "error" });
      });
    return () => {
      stale = true;
    };
  }, [kind, id]);

  // Swipe-down-at-top climbs back, like every card layer (an input/scroll opts out).
  function onTouchStart(event: React.TouchEvent): void {
    const target = event.target as HTMLElement;
    const scroller = event.currentTarget.querySelector<HTMLElement>(".rl-detail");
    if (target.closest("input, textarea, video, iframe, .tv-vid-strip")) return;
    if ((scroller?.scrollTop ?? 0) > 4) return;
    const t = event.touches[0];
    swipeStart.current = t ? { x: t.clientX, y: t.clientY } : null;
  }
  function onTouchMove(event: React.TouchEvent): void {
    const start = swipeStart.current;
    const t = event.touches[0];
    if (!start || !t) return;
    if (
      t.clientY - start.y > SWIPE_DOWN_PX &&
      t.clientY - start.y > Math.abs(t.clientX - start.x) * 2
    ) {
      swipeStart.current = null;
      onClose();
    }
  }

  const title = kind === "report" ? "Report" : "Video analysis";

  return (
    <div className="subscreen" onTouchStart={onTouchStart} onTouchMove={onTouchMove}>
      <TopBar title={title} onBack={onClose} syncStatus={syncStatus} />
      <div className="screen-body rl-detail">
        {state.phase === "loading" && <p className="muted rl-empty">Loading…</p>}
        {state.phase === "error" && (
          <p className="muted rl-empty">Couldn't load this — reopen to retry.</p>
        )}
        {state.phase === "report" && (
          <ReportDetailBody
            report={state.report}
            readAloud={
              readAloud.available
                ? {
                    playing: readAloud.playing,
                    onToggle: readAloud.toggle,
                    playSections: readAloud.playSections,
                    progress: readAloud.progress,
                  }
                : undefined
            }
          />
        )}
        {state.phase === "video" && <VideoDetailBody video={state.video} />}
      </div>
    </div>
  );
}

/** Distinct `[^n]` citation markers actually placed in the report body (ASCII `[^n]` or the
 * fullwidth 【^n】/【n】 a browsing model emits), counting only markers that resolve to a stored
 * source. The `sources` registry is every page the run REACHED; this is how many it CITED —
 * so the provenance can be honest instead of labeling the whole registry "N sources". */
export function citedSourceCount(reportMd: string, reached: number): number {
  const nums = new Set<number>();
  for (const m of reportMd.matchAll(/\[\^(\d+)\]|【\^?(\d+)】/g)) {
    const n = Number(m[1] ?? m[2]);
    if (n >= 1 && n <= reached) nums.add(n);
  }
  return nums.size;
}

export function ReportDetailBody({
  report,
  readAloud,
}: {
  report: ReportDetail;
  /** The drive-mode player's read-aloud capability (the same one the deep-research card
   * uses). Absent (e.g. the public share app) = no player. */
  readAloud?: ReportReadAloud | undefined;
}) {
  // The report's `[^n]` markers map positionally to its stored source registry, so each
  // renders as a tappable favicon citation — the same rendering the deep_research_report
  // tool-view uses (registry.tsx builds these from the identical `sources` list), not a
  // bare numbered chip.
  const cites: CiteTarget[] = report.sources.map((s) => ({
    kind: "web",
    url: String(s.url ?? ""),
    title: String(s.title ?? ""),
  }));
  // "N sources" alone conflated pages reached with pages cited (a deep run reaches far more
  // than it cites); show both when they differ so the count isn't misread.
  const reached = report.sources.length;
  const cited = citedSourceCount(report.report_md, reached);
  return (
    <article className="rl-report">
      <div className="rl-report-head">
        <h2 className="rl-report-q">{report.question}</h2>
      </div>
      {/* A per-report key distinct from any chat turn's, so the report's audio never collides
          with (or is mistaken for) a turn's — the same convention the deep-research card uses. */}
      {readAloud && (
        <ReportPlayer
          playKey={`rl-report:${report.id}`}
          reportMd={report.report_md}
          readAloud={readAloud}
        />
      )}
      <div className="rl-prov">
        {report.complexity === "plan" ? (
          // A `save_report` report: its count is the pages it cites, and it has no rounds.
          <span className="rl-chip">research plan</span>
        ) : (
          <>
            <span className={`rl-cx rl-cx-${report.complexity}`}>{report.complexity}</span>
            <span className="rl-chip">{report.sub_agents} agents</span>
            <span className="rl-chip">
              {report.rounds} round{report.rounds === 1 ? "" : "s"}
            </span>
          </>
        )}
        {cited < reached ? (
          <span
            className="rl-chip"
            title={`${reached} pages reached; ${cited} cited in this report`}
          >
            {cited} cited · {reached} reached
          </span>
        ) : (
          <span className="rl-chip">
            {reached} source{reached === 1 ? "" : "s"}
          </span>
        )}
        {report.analyzed && <span className="rl-flag rl-flag-ok">cross-checked</span>}
        {report.revised && <span className="rl-flag rl-flag-ok">revised</span>}
        {report.coverage_limited && <span className="rl-flag rl-flag-warn">coverage limited</span>}
        {report.truncated && <span className="rl-flag rl-flag-danger">truncated</span>}
      </div>
      <div className="rl-md">
        <Markdown text={report.report_md} cites={cites} />
      </div>
    </article>
  );
}

function VideoDetailBody({ video }: { video: VideoDetail }) {
  // Reuse the shared word mapper so the transcript tints on real per-word confidence (the
  // rose→amber→green gradient), the same as jerv's in-chat analyze card — not a flat color.
  const words = transcriptWords(video.cued_transcript?.words);
  // Build the transcript text from the ordered windows when there's no word-level cue data;
  // the card renders the plain reader in that case. YouTube sources embed by video_id.
  const transcriptText =
    words.length === 0 ? video.windows.map((w) => w.text).join("\n") : undefined;
  return (
    <VideoAnalysis
      youtubeId={video.provider === "youtube" ? video.video_id : undefined}
      sourceUrl={video.url}
      filename={video.title}
      summary={video.summary}
      // Carry each frame's inline still (thumb_data_uri) as its thumbUrl so the filmstrip
      // renders thumbnails; a frame whose blob was purged has none and shows a marker.
      frames={video.frames.map((f) => ({
        tMs: f.t_ms ?? 0,
        caption: f.caption ?? "",
        thumbUrl: f.thumb_data_uri,
      }))}
      words={words}
      transcriptText={transcriptText}
      transcriptSource={video.transcript_source}
    />
  );
}
