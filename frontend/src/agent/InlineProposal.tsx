// The inline approval card (docs/mocks/inline-approvals/d-one-tree.html): one staged
// Proposal, acted on IN the conversation. Each leaf is approved, declined with a reason,
// or corrected in place; one double-tap Enact runs the approved, prerequisite-satisfied
// leaves and sends a single server-authored outcome back to the assistant so it follows
// up (docs/reference/ASSISTANT.md "Acting on a Proposal inline"). The chat is the only
// place a chat's proposal is acted on: the Proposals side panel was retired for the
// Artifacts panel (owner, 2026-12-14).

import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, generatedImageSmallUrl } from "../api/client";
import { CheckIcon, XIcon } from "../components/icons";
import { MergeHead } from "./ProposalTree";
import type { Decision, EnactResult, ProposalDetail, ProposalNode } from "./types";

// The kinds acted on inline. intake-link (a bespoke mint editor that shows its secret
// once) keeps the "Review proposal" chip, which opens its tree in a sheet over the chat.
export const INLINE_KINDS = new Set([
  "correction",
  "knowledge",
  "appointment",
  "merge",
  "egress",
  // A one-leaf library-video removal jerv staged; the owner approves it here and the executor
  // hard-deletes. Renders as a plain labeled leaf ("Remove … from your library").
  "remove-library-video",
  // The same one-leaf shape for a saved research report jerv was asked to delete.
  "remove-research-report",
  // A change to the owner's standing instructions (prefs_write): one leaf whose rule
  // text shows as its value, so the owner reads exactly what will be added or changed.
  "owner-prefs",
  // A Minecraft_Dave server change (a console command or a server action): one labeled
  // leaf naming exactly what runs on approval.
  "minecraft",
  // Something Jerv wants to type or press on the owner's PC through JControl: one leaf, and
  // the foot offers "just once / 5 min / 30 min / this chat" in place of Enact.
  "jcontrol",
  // A picture Jerv wants to cast to one TV: one leaf showing the frame, and the foot offers
  // "Just once / This chat" (that TV only) in place of Enact.
  "cast",
  // A chat asking to hold a camera's microphone and speaker: one leaf naming the camera, and
  // the foot offers "15 min / 1 hour / 4 hours / This chat" in place of Enact.
  "camera-talk",
]);

// How long a JControl approval also frees its chat from asking (null: the rest of it).
// A camera card always lends the camera for a while: there is no "just once", because a
// conversation through a camera is many sayings and listens (owner, 2026-12-22).
const CAMERA_TALK_GRANTS: { label: string; minutes: 15 | 60 | 240 | null }[] = [
  { label: "15 min", minutes: 15 },
  { label: "1 hour", minutes: 60 },
  { label: "4 hours", minutes: 240 },
  { label: "This chat", minutes: null },
];

const JCONTROL_GRANTS: { label: string; minutes: 5 | 30 | null | undefined }[] = [
  { label: "Just once", minutes: undefined },
  { label: "5 min", minutes: 5 },
  { label: "30 min", minutes: 30 },
  { label: "This chat", minutes: null },
];

// A leaf whose proposed text the owner may correct in place (the executor reads
// preview.body at enact) — the same ops the backend's patch_node_body accepts.
const EDITABLE_OPS = new Set(["add_note", "manage_appointment"]);

interface Props {
  proposalId: string;
  /** Send the server-authored enact outcome back to the assistant as a data-framed
   * follow-up turn (fb.send(text, { proposalOutcome: true })). Resolves TRUE when the
   * turn actually started, FALSE when it was dropped (e.g. another turn is streaming) —
   * so the card never claims "sent" when it wasn't. */
  onOutcome: (outcome: string) => Promise<boolean>;
  /** Refresh dependent views (the home stream an add_note leaf just wrote into). */
  onEnacted?: (() => void) | undefined;
  /** A turn is already streaming in this chat — Enact is disabled so the outcome
   * follow-up turn isn't dropped by the single-in-flight-turn guard. */
  chatBusy?: boolean | undefined;
  getProposal?: (id: string) => Promise<ProposalDetail>;
  decideNode?: (id: string, nodeId: string, decision: Decision, reason?: string) => Promise<void>;
  editNode?: (id: string, nodeId: string, body: string) => Promise<void>;
  enactProposal?: (id: string) => Promise<EnactResult>;
  grantJControl?: (id: string, minutes: 5 | 30 | null) => Promise<void>;
  grantCast?: (id: string) => Promise<void>;
  grantCameraTalk?: (id: string, minutes: 15 | 60 | 240 | null) => Promise<void>;
}

type LeafState = "in" | "out";

function prefsRule(preview: Record<string, unknown>): string {
  const text = typeof preview.text === "string" ? preview.text.trim() : "";
  if (text) return text;
  return typeof preview.prev === "string" ? preview.prev : "";
}

export function InlineProposal({
  proposalId,
  onOutcome,
  onEnacted,
  chatBusy = false,
  getProposal = api.getProposal,
  decideNode = api.decideNode,
  editNode = api.editNode,
  enactProposal = api.enactProposal,
  grantJControl = api.grantJControl,
  grantCast = api.grantCast,
  grantCameraTalk = api.grantCameraTalk,
}: Props): ReactNode {
  const [detail, setDetail] = useState<ProposalDetail | null>(null);
  const [state, setState] = useState<Record<string, LeafState>>({});
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [editing, setEditing] = useState<string | null>(null);
  const [armed, setArmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [resolved, setResolved] = useState<{ result: EnactResult; sent: boolean } | null>(null);
  const armTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  // Set synchronously the instant an enact starts, so a rapid third tap can't slip
  // through the pre-flush window and fire the decide→enact→outcome sequence twice.
  const enacting = useRef(false);
  // The edit session that owns the current commit — guards the input's onBlur from
  // re-committing after Enter/Escape already settled it.
  const editingRef = useRef<string | null>(null);

  useEffect(() => {
    let live = true;
    void getProposal(proposalId).then((d) => {
      if (!live) return;
      setDetail(d);
      // Default every leaf to approved — the mock's starting point; the owner declines
      // or corrects the exceptions, then enacts once.
      const init: Record<string, LeafState> = {};
      for (const n of d.nodes)
        if (n.type === "leaf") init[n.id] = n.status === "rejected" ? "out" : "in";
      setState(init);
    });
    return () => {
      live = false;
    };
  }, [proposalId, getProposal]);

  // Clear the arm timer if the card unmounts mid-arm.
  useEffect(() => () => clearTimeout(armTimer.current), []);

  const nodes = detail?.nodes;
  const leaves = useMemo(() => (nodes ?? []).filter((n) => n.type === "leaf"), [nodes]);
  const byId = useMemo(() => new Map((nodes ?? []).map((n) => [n.id, n])), [nodes]);

  // A leaf is held when it is approved but a prerequisite is declined (or itself held) —
  // presentation only; the server re-derives it authoritatively at enact.
  const held = useCallback(
    (id: string): boolean => {
      const seen = new Set<string>();
      const walk = (nid: string): boolean => {
        if (seen.has(nid)) return false;
        seen.add(nid);
        const node = byId.get(nid);
        if (!node || state[nid] !== "in") return false;
        return node.deps.some((d) => state[d] === "out" || walk(d));
      };
      return walk(id);
    },
    [byId, state],
  );

  const readyCount = leaves.filter((n) => state[n.id] === "in" && !held(n.id)).length;

  function disarm(): void {
    setArmed(false);
    if (armTimer.current) clearTimeout(armTimer.current);
  }

  function toggle(id: string, next: LeafState): void {
    disarm();
    setState((s) => ({ ...s, [id]: next }));
  }

  function startEdit(id: string): void {
    editingRef.current = id;
    setEditing(id);
  }

  function commitEdit(id: string, value: string): void {
    if (editingRef.current !== id) return; // already settled by Enter/Escape
    editingRef.current = null;
    setEditing(null);
    const node = byId.get(id);
    const original = typeof node?.preview.body === "string" ? node.preview.body : "";
    const next = value.trim();
    setEdits((e) => {
      const rest = { ...e };
      // An edit back to the original clears the correction — the owner reverted it, so
      // enact must NOT still file the intermediate value (review finding #2).
      if (next && next !== original.trim()) rest[id] = next;
      else delete rest[id];
      return rest;
    });
    if (next && next !== original.trim()) setState((s) => ({ ...s, [id]: "in" }));
  }

  async function enact(): Promise<void> {
    if (busy || chatBusy || readyCount === 0 || enacting.current) return;
    if (!armed) {
      setArmed(true);
      if (armTimer.current) clearTimeout(armTimer.current);
      armTimer.current = setTimeout(() => setArmed(false), 3000);
      return;
    }
    enacting.current = true;
    await run();
  }

  // One tap on a JControl card is the approval: the label says exactly what runs, and the
  // grant (if any) lands first so it is in force for whatever Jerv does next.
  async function approveJControl(minutes: 5 | 30 | null | undefined): Promise<void> {
    if (busy || chatBusy || enacting.current) return;
    enacting.current = true;
    if (minutes !== undefined && readyCount > 0) {
      setBusy(true);
      try {
        await grantJControl(proposalId, minutes);
      } catch {
        // The grant didn't land: nothing runs, and the card stays for another tap.
        enacting.current = false;
        setBusy(false);
        return;
      }
    }
    await run();
  }

  // The same one tap on a cast card; "This chat" lets Jerv cast to that TV again in this
  // chat without a card (owner, 2026-12-20), landing first like a JControl grant.
  async function approveCast(forChat: boolean): Promise<void> {
    if (busy || chatBusy || enacting.current) return;
    enacting.current = true;
    if (forChat && readyCount > 0) {
      setBusy(true);
      try {
        await grantCast(proposalId);
      } catch {
        enacting.current = false;
        setBusy(false);
        return;
      }
    }
    await run();
  }

  // A camera card's time choice lands first, like a JControl grant; Decline (nothing ready)
  // skips it and the enact declines the card.
  async function approveCameraTalk(minutes: 15 | 60 | 240 | null | undefined): Promise<void> {
    if (busy || chatBusy || enacting.current) return;
    enacting.current = true;
    if (minutes !== undefined && readyCount > 0) {
      setBusy(true);
      try {
        await grantCameraTalk(proposalId, minutes);
      } catch {
        enacting.current = false;
        setBusy(false);
        return;
      }
    }
    await run();
  }

  // The decide-then-enact sequence; the caller has already set `enacting`.
  async function run(): Promise<void> {
    disarm();
    setBusy(true);
    try {
      // Per leaf: an edit lands before its approve (both while the proposal is still
      // 'staged', so the executor reads the corrected preview.body at enact).
      for (const n of leaves) {
        if (state[n.id] === "out") {
          await decideNode(proposalId, n.id, "reject", reasons[n.id]?.trim() || undefined);
        } else {
          const edit = edits[n.id];
          if (edit !== undefined) await editNode(proposalId, n.id, edit);
          await decideNode(proposalId, n.id, "approve");
        }
      }
      const result = await enactProposal(proposalId);
      // Only claim "sent" if the follow-up turn actually started (it can be dropped if a
      // turn is mid-stream) — the card must not assert an outcome it didn't deliver.
      const sent = result.outcome ? await onOutcome(result.outcome) : true;
      setResolved({ result, sent });
      onEnacted?.();
    } finally {
      setBusy(false);
      enacting.current = false;
    }
  }

  if (detail === null) {
    return <output className="fb-inline-prop loading">Loading proposal…</output>;
  }

  // A card settled before this render (the chat reopened): say how, never offer it again.
  if (resolved === null && (detail.status === "enacted" || detail.status === "rejected")) {
    return (
      <output className="fb-inline-prop done">
        <span className="ip-check" aria-hidden="true">
          {detail.status === "enacted" ? "✓" : "✕"}
        </span>
        <span>
          {detail.title}
          <span className="ip-sub">{detail.status === "enacted" ? "approved" : "declined"}</span>
        </span>
      </output>
    );
  }

  if (
    resolved !== null &&
    resolved.result.enacted.length === 0 &&
    resolved.result.held.length === 0
  ) {
    return (
      <output className="fb-inline-prop done">
        <span className="ip-check" aria-hidden="true">
          ✕
        </span>
        <span>
          Declined
          <span className="ip-sub">
            {resolved.sent
              ? "one message sent to the assistant"
              : "the assistant will hear this after the current reply"}
          </span>
        </span>
      </output>
    );
  }

  if (resolved !== null) {
    return (
      <output className="fb-inline-prop done">
        <span className="ip-check" aria-hidden="true">
          ✓
        </span>
        <span>
          Enacted {resolved.result.enacted.length} operation
          {resolved.result.enacted.length === 1 ? "" : "s"}
          {resolved.result.held.length > 0 && ` · ${resolved.result.held.length} held`}
          <span className="ip-sub">
            {resolved.sent
              ? "one message sent to the assistant"
              : "the assistant will hear this after the current reply"}
          </span>
        </span>
      </output>
    );
  }

  const topLevel = detail.nodes.filter((n) => n.parent_id === null);
  // A camera card is either the timed microphone-and-speaker card or the one that switches a
  // camera on in this chat (op camera_chat_on), which has no time to pick: the plain buttons.
  const cameraTalk =
    detail.kind === "camera-talk" && detail.nodes.some((n) => n.op === "camera_talk_grant");
  const declinedCount = leaves.filter((n) => state[n.id] === "out").length;
  const heldCount = leaves.filter((n) => state[n.id] === "in" && held(n.id)).length;
  const handlers: LeafHandlers = {
    onToggle: toggle,
    onStartEdit: startEdit,
    onCommitEdit: commitEdit,
    onReason: (id, v) => setReasons((r) => ({ ...r, [id]: v })),
  };
  const maps = { state, edits, reasons, editing, held, busy };

  return (
    <section className="fb-inline-prop" aria-label={`Proposal: ${detail.title}`}>
      <div className="ip-head">
        <span className="ip-title">{detail.title}</span>
        <span className={`ip-domain pill ${detail.domain}`}>{detail.domain}</span>
      </div>
      <div className="ip-tree">
        {topLevel.map((n) =>
          n.type === "group" ? (
            <Group key={n.id} group={n} nodes={detail.nodes} {...maps} {...handlers} />
          ) : (
            <Leaf
              key={n.id}
              node={n}
              state={state[n.id] ?? "in"}
              edited={edits[n.id]}
              reason={reasons[n.id] ?? ""}
              editing={editing === n.id}
              held={held(n.id)}
              busy={busy}
              {...handlers}
            />
          ),
        )}
      </div>
      <div className="ip-foot">
        <span className="ip-tally" aria-live="polite">
          <b>{readyCount}</b> of {leaves.length} ready
          {declinedCount > 0 && <span className="ip-no"> · {declinedCount} declined</span>}
          {heldCount > 0 && <span className="ip-held"> · {heldCount} held</span>}
        </span>
        {detail.kind === "jcontrol" && readyCount > 0 && (
          <span className="ip-grant-note">
            5 min, 30 min and This chat also let Jerv click, type anything and use shortcuts like
            Win+R in this chat without asking, including when a screen tells it to.
          </span>
        )}
        {cameraTalk && readyCount > 0 && (
          <span className="ip-grant-note">
            Jerv can talk and listen through this camera in this chat until the time runs out.
            Another chat that had it loses it.
          </span>
        )}
        {detail.kind === "cast" ? (
          <span className="ip-grants">
            {readyCount === 0 ? (
              <button
                type="button"
                className="ip-enact"
                disabled={busy || chatBusy}
                title={chatBusy ? "Wait for a running reply to finish" : undefined}
                onClick={() => void approveCast(false)}
              >
                Decline
              </button>
            ) : (
              <>
                <button
                  type="button"
                  className="ip-enact"
                  disabled={busy || chatBusy}
                  title={chatBusy ? "Wait for a running reply to finish" : undefined}
                  aria-label="Cast just once"
                  onClick={() => void approveCast(false)}
                >
                  Just once
                </button>
                <button
                  type="button"
                  className="ip-enact"
                  disabled={busy || chatBusy}
                  title={chatBusy ? "Wait for a running reply to finish" : undefined}
                  aria-label="Cast, and don't ask again for this TV in this chat"
                  onClick={() => void approveCast(true)}
                >
                  This chat
                </button>
              </>
            )}
          </span>
        ) : cameraTalk ? (
          <span className="ip-grants">
            {readyCount === 0 ? (
              <button
                type="button"
                className="ip-enact"
                disabled={busy || chatBusy}
                title={chatBusy ? "Wait for a running reply to finish" : undefined}
                onClick={() => void approveCameraTalk(undefined)}
              >
                Decline
              </button>
            ) : (
              CAMERA_TALK_GRANTS.map((g) => (
                <button
                  key={g.label}
                  type="button"
                  className="ip-enact"
                  disabled={busy || chatBusy}
                  title={chatBusy ? "Wait for a running reply to finish" : undefined}
                  aria-label={
                    g.minutes === null
                      ? "Lend the camera to this chat"
                      : `Lend the camera to this chat for ${g.label}`
                  }
                  onClick={() => void approveCameraTalk(g.minutes)}
                >
                  {g.label}
                </button>
              ))
            )}
          </span>
        ) : detail.kind === "jcontrol" ? (
          <span className="ip-grants">
            {readyCount === 0 ? (
              <button
                type="button"
                className="ip-enact"
                disabled={busy || chatBusy}
                title={chatBusy ? "Wait for a running reply to finish" : undefined}
                onClick={() => void approveJControl(undefined)}
              >
                Decline
              </button>
            ) : (
              JCONTROL_GRANTS.map((g) => (
                <button
                  key={g.label}
                  type="button"
                  className="ip-enact"
                  disabled={busy || chatBusy}
                  title={chatBusy ? "Wait for a running reply to finish" : undefined}
                  aria-label={
                    g.minutes === undefined
                      ? "Approve just once"
                      : `Approve, and don't ask again ${g.minutes === null ? "in this chat" : `for ${g.minutes} minutes`}`
                  }
                  onClick={() => void approveJControl(g.minutes)}
                >
                  {g.label}
                </button>
              ))
            )}
          </span>
        ) : (
          <button
            type="button"
            className={`ip-enact${armed ? " armed" : ""}`}
            disabled={busy || chatBusy || readyCount === 0}
            title={chatBusy ? "Wait for a running reply to finish" : undefined}
            onClick={() => void enact()}
          >
            {armed ? `Tap to enact ${readyCount}` : `Enact${readyCount ? ` ${readyCount}` : ""}`}
          </button>
        )}
      </div>
    </section>
  );
}

// The per-leaf callbacks, shared by the flat and grouped render paths.
interface LeafHandlers {
  onToggle: (id: string, next: LeafState) => void;
  onStartEdit: (id: string) => void;
  onCommitEdit: (id: string, value: string) => void;
  onReason: (id: string, value: string) => void;
}

// The state maps a group needs to derive each child leaf's scalar props.
interface LeafMaps {
  state: Record<string, LeafState>;
  edits: Record<string, string>;
  reasons: Record<string, string>;
  editing: string | null;
  held: (id: string) => boolean;
  busy: boolean;
}

function Group({
  group,
  nodes,
  state,
  edits,
  reasons,
  editing,
  held,
  busy,
  ...handlers
}: { group: ProposalNode; nodes: ProposalNode[] } & LeafMaps & LeafHandlers): ReactNode {
  const children = nodes.filter((n) => n.parent_id === group.id);
  return (
    <div className="ip-group">
      <div className="ip-group-head">{group.label}</div>
      <div className="ip-group-body">
        {children.map((n) => (
          <Leaf
            key={n.id}
            node={n}
            state={state[n.id] ?? "in"}
            edited={edits[n.id]}
            reason={reasons[n.id] ?? ""}
            editing={editing === n.id}
            held={held(n.id)}
            busy={busy}
            {...handlers}
          />
        ))}
      </div>
    </div>
  );
}

function Leaf({
  node,
  state,
  edited,
  reason,
  editing,
  held,
  busy,
  onToggle,
  onStartEdit,
  onCommitEdit,
  onReason,
}: {
  node: ProposalNode;
  state: LeafState;
  edited: string | undefined;
  reason: string;
  editing: boolean;
  held: boolean;
  busy: boolean;
} & LeafHandlers): ReactNode {
  const body = typeof node.preview.body === "string" ? node.preview.body : "";
  // A standing-instruction leaf carries its rule as `text` (a removal: the rule it removes,
  // as `prev`), not `body`; shown read-only so the card reads the whole rule, untruncated.
  const ruleText = node.op === "edit_owner_prefs" ? prefsRule(node.preview) : "";
  const value = edited ?? (body || ruleText);
  const editable = EDITABLE_OPS.has(node.op) && body !== "";
  const isMerge = node.op === "merge_entities";
  const out = state === "out";
  const corrected = edited !== undefined;
  const cls = `ip-leaf${out ? " out" : ""}${corrected ? " corrected" : ""}${held ? " held" : ""}`;
  return (
    <div className={cls}>
      <div className="ip-leaf-main">
        <div className="ip-leaf-label">
          {/* A merge reads as its two entity chips (never a uuid sentence), same as the
              panel; every other leaf shows its label. */}
          {isMerge ? <MergeHead preview={node.preview} /> : node.label || node.op}
          {corrected && <span className="ip-edited"> · edited</span>}
        </div>
        {value && (
          <div className="ip-value">
            {editing ? (
              <input
                className="ip-edit-input"
                aria-label={`Correct ${node.label}`}
                defaultValue={value}
                // biome-ignore lint/a11y/noAutofocus: focus follows the owner's tap-to-edit
                autoFocus
                onBlur={(e) => onCommitEdit(node.id, e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") onCommitEdit(node.id, e.currentTarget.value);
                  if (e.key === "Escape") onCommitEdit(node.id, value);
                }}
              />
            ) : (
              <button
                type="button"
                className="ip-value-text"
                disabled={busy || !editable}
                aria-label={editable ? `Correct ${node.label}` : undefined}
                onClick={() => onStartEdit(node.id)}
                title={editable ? "Tap to correct" : undefined}
              >
                {node.op === "jcontrol_act" ? shownKeystrokes(value) : value}
                {editable && (
                  <span className="ip-pen" aria-hidden="true">
                    ✎
                  </span>
                )}
              </button>
            )}
          </div>
        )}
        {node.op === "jcontrol_act" && <ClickSpot preview={node.preview} label={node.label} />}
        {node.op === "cast_frame" && <CastFrame preview={node.preview} label={node.label} />}
        {held && <span className="ip-held-badge">held — a prerequisite is declined</span>}
      </div>
      <div className="ip-ctl">
        <button
          type="button"
          className={`ip-ok${!out ? " on" : ""}${corrected ? " corrected" : ""}`}
          aria-label={`Approve ${node.label}`}
          aria-pressed={!out}
          disabled={busy}
          onClick={() => onToggle(node.id, "in")}
        >
          <CheckIcon size={18} />
        </button>
        <button
          type="button"
          className={`ip-no${out ? " on" : ""}`}
          aria-label={`Decline ${node.label}`}
          aria-pressed={out}
          disabled={busy}
          onClick={() => onToggle(node.id, out ? "in" : "out")}
        >
          <XIcon size={18} />
        </button>
      </div>
      {out && (
        <div className="ip-reason">
          <span className="ip-reason-label">Why decline? The assistant learns from this.</span>
          <input
            className="ip-reason-input"
            aria-label={`Reason for declining ${node.label}`}
            placeholder="Add a reason (optional)…"
            value={reason}
            disabled={busy}
            onChange={(e) => onReason(node.id, e.target.value)}
          />
        </div>
      )}
    </div>
  );
}

// What the TV would show: the frame Jerv drew, as cast. An off TV says it will wake and stay on,
// since Cast has no way to turn it back off (JPANEL_CAST_PLAN.md finding 4).
function CastFrame({
  preview,
  label,
}: {
  preview: ProposalNode["preview"];
  label: string;
}): ReactNode {
  if (typeof preview.image !== "string" || !preview.image) return null;
  const plays = castPlays(preview);
  return (
    <div className="ip-cast">
      <img
        src={generatedImageSmallUrl(preview.image, 1280)}
        alt={`What goes on the TV: ${label}`}
      />
      {plays && <span className="ip-cast-plays">{plays}</span>}
      {preview.woke === true && (
        <span className="ip-cast-note">The TV is off: this turns it on, and it stays on.</span>
      )}
    </div>
  );
}

// What a cast with sound or motion plays, and for how long (JPANEL_CAST_PLAN.md K3).
export function castPlays(preview: ProposalNode["preview"]): string {
  const runs = typeof preview.runs_s === "number" ? preview.runs_s : null;
  const long = runs === null ? "" : runs >= 90 ? ` · ${Math.round(runs / 60)} min` : ` · ${runs} s`;
  if (typeof preview.youtube === "string" && preview.youtube)
    return "Plays it in the TV's YouTube app, until it ends";
  if (preview.video) return `Plays the video, with its sound${long}`;
  if (preview.say) return `Says it aloud${long}`;
  if (preview.sound) return `Plays the track over this picture${long}`;
  return "";
}

// Where a JControl click card would land: the screenshot Jerv acted on, a ring on the point
// (and, for a drag, a line to where it lets go). Coordinates are that screenshot's 0-1000.
function ClickSpot({
  preview,
  label,
}: {
  preview: ProposalNode["preview"];
  label: string;
}): ReactNode {
  const at = scalePoint(preview.at);
  if (typeof preview.image !== "string" || !preview.image || !at) return null;
  const to = scalePoint(preview.to);
  return (
    <div className="ip-click">
      <img
        src={generatedImageSmallUrl(preview.image, 1280)}
        alt={`Where: ${label}`}
        loading="lazy"
      />
      <svg viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-hidden="true">
        {to && <line x1={at[0]} y1={at[1]} x2={to[0]} y2={to[1]} />}
        {to && <circle className="ip-click-to" cx={to[0]} cy={to[1]} r={10} />}
      </svg>
      <span className="ip-click-ring" style={{ left: `${at[0] / 10}%`, top: `${at[1] / 10}%` }} />
    </div>
  );
}

function scalePoint(value: unknown): [number, number] | null {
  if (!Array.isArray(value) || value.length !== 2) return null;
  const [x, y] = value;
  if (typeof x !== "number" || typeof y !== "number") return null;
  if (x < 0 || x > 1000 || y < 0 || y > 1000) return null;
  return [x, y];
}

// What a JControl card would type, with nothing hidden: a newline presses Enter and a tab
// moves focus, so each is shown as its key, and the text keeps its line breaks.
export function shownKeystrokes(text: string): string {
  return text.replace(/\t/g, "⇥").replace(/\r?\n/g, "⏎\n");
}
