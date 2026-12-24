// JControl (Server settings → Connections, Device settings → PCs): the shapes the api passes
// on from the jcontrol sidecar (deploy/jcontrol/server.py), and how each is said there.

export type Pairing = "paired" | "waiting" | "declined" | "failed" | "unknown";

export interface JControlPc {
  pc: string;
  running: boolean;
  exit_code: number | null;
  pairing: Pairing;
  log: { at: number; line: string }[];
}

export interface JControlState {
  binary: { version: string | null; error: string | null; checked_at?: number | null };
  pcs: JControlPc[];
}

export interface JControlAccess {
  enabled: boolean;
  write: boolean;
  /** Clicks, text Jerv didn't get from you, and Windows-key shortcuts: an approval card, or not. */
  text: "ask" | "allow";
}

export interface OfferingPc {
  name: string;
  fingerprint: string;
  squares: string[];
  addresses: string[];
}

export interface Offering {
  pcs: OfferingPc[];
  said: string;
}

/** What a served PC's state means to the owner, and whether to keep asking. */
export function pairingNote(pc: JControlPc): { text: string; settled: boolean } {
  switch (pc.pairing) {
    case "paired":
      return { text: "Paired. Jerv can look at it when you name JControl.", settled: true };
    case "waiting":
      return {
        text: "Waiting for you to press Approve on the PC. Check its fingerprint and squares match.",
        settled: false,
      };
    case "declined":
      return { text: "The PC declined. Pair again to ask it once more.", settled: true };
    case "failed":
      return { text: "Couldn't reach or pair with it; its last line says why.", settled: true };
    default:
      return pc.running
        ? { text: "Starting…", settled: false }
        : { text: "Not running. Pair again to restart it.", settled: true };
  }
}

/** The binary's line: its version, or why there is none yet. */
export function binaryNote(state: JControlState): string {
  const { version, error } = state.binary;
  if (version) return `JControl ${version} is installed on the box.`;
  return error ? `JControl isn't installed on the box: ${error}` : "JControl isn't installed yet.";
}

/** JControl names its squares as color words; only a bare word may become a CSS color. */
export function swatch(name: string): string | undefined {
  return /^[a-z]+$/i.test(name) ? name.toLowerCase() : undefined;
}
