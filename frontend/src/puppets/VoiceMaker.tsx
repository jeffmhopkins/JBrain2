/** Make a voice for a puppet (owner, 2026-12-31: "an option to auto-generate a voice ... it
 *  should make a description that matches the puppet"). The box's model describes a voice that
 *  fits the puppet, streamed as it writes; the owner can change the words; then the voice
 *  designer makes it and the puppet gets it. Each step says what the box is doing, because the
 *  models swap on the GPU and a quiet minute reads as a hang. */
import { useEffect, useRef, useState } from "react";
import { ApiError, type Puppet, type PuppetJob, api } from "../api/client";

const POLL_MS = 1500;
const LIVE_RETRY_MS = 1000;
// Polls in a row that may fail (a phone waking, a blip) before the watch gives up.
const POLL_MISSES = 8;

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiError && err.message ? err.message : fallback;
}

/** Run one job to its end: its live feed hands each piece over as it comes, and the poll
 *  carries only the result, the same split a drawing uses. */
async function runJob(
  started: PuppetJob,
  alive: () => boolean,
  heard: (
    event:
      | { type: "description" | "thinking"; text: string; reset?: boolean }
      | { snapshot: string; description: string },
  ) => void,
): Promise<PuppetJob> {
  const abort = new AbortController();
  void (async () => {
    while (!abort.signal.aborted) {
      try {
        for await (const event of api.puppetJobLive(started.job_id, abort.signal)) {
          if (event.type === "snapshot")
            heard({ snapshot: event.thinking, description: event.description ?? "" });
          else if (event.type === "description" || event.type === "thinking") heard(event);
          else if (event.type === "end") return;
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return;
      }
      await new Promise((r) => setTimeout(r, LIVE_RETRY_MS));
    }
  })();
  let job = started;
  let misses = 0;
  try {
    while (job.status === "drawing" && alive()) {
      await new Promise((r) => setTimeout(r, POLL_MS));
      try {
        job = await api.puppetJob(job.job_id);
        misses = 0;
      } catch (err) {
        misses += 1;
        if ((err instanceof ApiError && err.status === 404) || misses >= POLL_MISSES) throw err;
      }
    }
    return job;
  } finally {
    abort.abort();
  }
}

export function VoiceMaker({
  puppet,
  onMade,
  onClose,
}: {
  puppet: Puppet;
  /** The puppet with its new voice, once the box made it. */
  onMade: (p: Puppet) => void;
  onClose: () => void;
}) {
  const [description, setDescription] = useState("");
  const [steps, setSteps] = useState("");
  const [busy, setBusy] = useState<"" | "describe" | "voice">("");
  const [jobId, setJobId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  const running = useRef(false);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // A voice still being made when the maker opens (the screen was left, or another puppet
  // shown) is followed again, so its words and its result still land.
  useEffect(() => {
    api.puppetJobs().then(
      (jobs) => {
        const running = jobs.find(
          (j) => j.status === "drawing" && j.kind !== "draw" && j.start_from === puppet.id,
        );
        if (running && alive.current && (running.kind === "voice" || running.kind === "describe")) {
          if (running.kind === "voice") setDescription(running.words);
          void run(running.kind, running);
        }
      },
      () => undefined,
    );
  }, [puppet.id]);

  async function run(kind: "describe" | "voice", resumed?: PuppetJob) {
    // One run at a time: a tap while a resumed job is still being looked up waits it out.
    if (running.current) return;
    running.current = true;
    setBusy(kind);
    setError(null);
    setSteps("");
    if (kind === "describe") setDescription("");
    try {
      const started =
        resumed ??
        (kind === "describe"
          ? await api.puppetVoiceDescribe(puppet.id)
          : await api.puppetVoiceDesign(puppet.id, description.trim()));
      setJobId(started.job_id);
      let said = "";
      const job = await runJob(
        started,
        () => alive.current,
        (event) => {
          if (!alive.current) return;
          if ("snapshot" in event) {
            // A (re)connect's snapshot is everything so far, so nothing is written twice.
            setSteps(event.snapshot);
            if (kind === "describe") {
              said = event.description;
              setDescription(said);
            }
          } else if (event.type === "thinking") {
            setSteps((s) => s + event.text);
          } else if (kind === "describe") {
            // A second answer, after one that didn't parse, starts the words over.
            said = event.reset ? event.text : said + event.text;
            setDescription(said);
          }
        },
      );
      if (!alive.current) return;
      if (job.status === "failed") setError(job.error || "That didn't work; try again.");
      else if (job.status === "done" && kind === "describe")
        setDescription(job.description ?? said);
      else if (job.status === "done" && job.puppet) onMade(job.puppet);
    } catch (err) {
      if (alive.current) setError(errorText(err, "The box didn't answer."));
    } finally {
      running.current = false;
      if (alive.current) {
        setBusy("");
        setJobId(null);
      }
    }
  }

  async function stop() {
    if (jobId) await api.puppetStop(jobId).catch(() => undefined);
  }

  return (
    <div className="pup-voicemaker" aria-busy={busy !== ""}>
      <div className="pup-voicemaker-head">
        <span className="pup-label">A voice made for {puppet.name}</span>
        <button type="button" className="pup-ghost" disabled={busy !== ""} onClick={onClose}>
          Close
        </button>
      </div>
      <label className="pup-label" htmlFor="pup-voice-description">
        How it sounds
      </label>
      <textarea
        id="pup-voice-description"
        rows={4}
        maxLength={500}
        value={description}
        readOnly={busy === "describe"}
        placeholder="Describe the voice, or let the box write it from the puppet"
        onChange={(e) => setDescription(e.target.value)}
      />
      {steps && (
        <pre className="pup-voicemaker-steps" aria-live="polite">
          {steps.trim()}
        </pre>
      )}
      {error && (
        <p className="pup-error" role="alert">
          {error}
        </p>
      )}
      <div className="pup-voicemaker-actions">
        <button
          type="button"
          className="pup-ghost"
          disabled={busy !== ""}
          onClick={() => void run("describe")}
        >
          {description ? "Write it again" : "Write it for me"}
        </button>
        <button
          type="button"
          className="pup-primary"
          disabled={busy !== "" || !description.trim()}
          onClick={() => void run("voice")}
        >
          {busy === "voice" ? "Making the voice…" : "Make this voice"}
        </button>
        {busy && (
          <button type="button" className="pup-ghost" disabled={!jobId} onClick={() => void stop()}>
            Stop
          </button>
        )}
      </div>
    </div>
  );
}
