// The Coder session routes' shapes (`backend/src/jbrain/coder/routes.py`,
// `SandboxRow.public()`). CODER_SESSIONS_PLAN C4.

export type CoderState = "creating" | "running" | "stopped" | "lost" | "deleting" | "deleted";
export type NetworkMode = "off" | "code" | "web";
export type HoldReason = "update" | "busy" | "reattach";

/** Why a session's live turn is held right now, and since when (the runner's memory). */
export interface CoderHold {
  reason: HoldReason;
  since: string;
}

export interface CoderSession {
  sid: string;
  owner_id: string;
  /** The chat session (agent `coder`) this sandbox's turns run in. */
  session_id: string | null;
  state: CoderState;
  repo_url: string;
  branch: string;
  model: string;
  network_mode: NetworkMode;
  extra_hosts: string[];
  turn_open_until: string | null;
  created_at: string;
  last_owner_activity_at: string;
  started_at: string | null;
  stopped_reason: string | null;
  /** The optional desktop (C6b): a screen with Chromium the agent sees and drives. */
  desktop: boolean;
  /** On the list rows and the one-session read; absent on a create/start/stop answer. */
  hold?: CoderHold | null;
}

/** `GET /api/coder/sessions/{sid}`: the row, the supervisor's view (null when it does not
 * answer), and the hold. */
export interface CoderSessionDetail extends CoderSession {
  live: Record<string, unknown> | null;
  hold: CoderHold | null;
}

export interface CoderCreate {
  repo_url: string;
  branch: string;
  model?: string;
  network_mode: NetworkMode;
  extra_hosts: string[];
  desktop?: boolean;
}

export interface CoderSettings {
  coder_max_live: number;
  coder_code_hosts: string[];
  code_hosts_default: string[];
  [key: string]: unknown;
}

/** The Preview tab's state (`GET /api/coder/sessions/{sid}/preview`). */
export interface CoderPreviewState {
  on: boolean;
  port: number | null;
  /** The box has a preview address (a tunnel wildcard base host). */
  available: boolean;
  /** The preview ports something answers on now. */
  listening: number[];
}

/** A preview turned on: its host and the one-time address the frame signs in at. */
export interface CoderPreviewOn {
  on: true;
  port: number;
  host: string;
  enter_url: string;
}
