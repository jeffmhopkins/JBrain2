// The inline approval card: one staged Proposal, acted on IN the conversation, drawn as
// the question card (owner's pick A of the approval-card mocks, 2026-12-23; binding mock
// docs/mocks/approval-cards/a-question-card.html). A one-leaf ask (cast, camera, JControl,
// a removal, a rule) is a question, the thing itself, one green yes, the shared pick-one bar
// for how long it lasts, and a plain no. A many-leaf one lists its leaves with a tick each,
// corrected in place or unticked with a reason, and one tap runs the ticked ones. Either
// folds to a one-line receipt that says what happened, a refusal at enact included, and
// sends one server-authored outcome back to the assistant (docs/reference/ASSISTANT.md
// "Acting on a Proposal inline").

import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, generatedImageSmallUrl } from "../api/client";
import {
  AlertTriangleIcon,
  CalendarIcon,
  CastIcon,
  CheckIcon,
  CubeIcon,
  GlobeIcon,
  type IconProps,
  ListIcon,
  MicIcon,
  MonitorIcon,
  NoteIcon,
  PencilIcon,
  TrashIcon,
  UsersIcon,
  XIcon,
} from "../components/icons";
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

const CAMERA_HOUR = { label: "1 hour", minutes: 60 as const };

const JCONTROL_GRANTS: { label: string; minutes: 5 | 30 | null | undefined }[] = [
  { label: "Ask again", minutes: undefined },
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
  const [castForChat, setCastForChat] = useState(false);
  const [cameraFor, setCameraFor] = useState<15 | 60 | 240 | null>(60);
  const [jcontrolFor, setJcontrolFor] = useState<5 | 30 | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [resolved, setResolved] = useState<{ result: EnactResult; sent: boolean } | null>(null);
  // Set synchronously the instant an enact starts, so a rapid second tap can't slip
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
      // A one-leaf card has no tick to show a no, so its leaf starts in whatever it was;
      // its own no button declines it.
      const one = d.nodes.filter((n) => n.type === "leaf").length === 1;
      for (const n of d.nodes)
        if (n.type === "leaf") init[n.id] = n.status === "rejected" && !one ? "out" : "in";
      setState(init);
    });
    return () => {
      live = false;
    };
  }, [proposalId, getProposal]);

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

  function toggle(id: string, next: LeafState): void {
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

  // One tap is the approval (owner, 2026-12-23: the double tap read as a misclick). The
  // card names exactly what runs, and a grant lands first so it is in force for whatever
  // Jerv does next; a grant that fails runs nothing and leaves the card for another tap.
  async function approve(grant?: () => Promise<void>): Promise<void> {
    if (busy || chatBusy || enacting.current) return;
    enacting.current = true;
    if (grant) {
      setBusy(true);
      try {
        await grant();
      } catch {
        enacting.current = false;
        setBusy(false);
        return;
      }
    }
    await run(state);
  }

  // A one-leaf card's no: the leaf is declined and the enact settles the card.
  async function declineAll(): Promise<void> {
    if (busy || chatBusy || enacting.current) return;
    enacting.current = true;
    await run(Object.fromEntries(leaves.map((n) => [n.id, "out" as LeafState])));
  }

  // The decide-then-enact sequence; the caller has already set `enacting`.
  async function run(picked: Record<string, LeafState>): Promise<void> {
    setBusy(true);
    try {
      // Per leaf: an edit lands before its approve (both while the proposal is still
      // 'staged', so the executor reads the corrected preview.body at enact).
      for (const n of leaves) {
        if (picked[n.id] === "out") {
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

  // Try again after a refusal: the proposal is still staged and its refused leaves can be
  // approved again, so the card asks once more. Only those come back ticked; a leaf the
  // owner unticked stays his no.
  function retry(failed: string[]): void {
    setResolved(null);
    setState((s) => ({ ...s, ...Object.fromEntries(failed.map((id) => [id, "in" as LeafState])) }));
  }

  if (detail === null) {
    return <output className="fb-inline-prop loading">Loading proposal…</output>;
  }

  // A card settled before this render (the chat reopened): say how, never offer it again.
  if (resolved === null && (detail.status === "enacted" || detail.status === "rejected")) {
    return detail.status === "enacted" ? (
      <Receipt tone="ok" title={detail.title} sub="You said yes" />
    ) : (
      <Receipt tone="no" title={detail.title} sub="You said no" />
    );
  }

  if (resolved !== null) {
    const { result, sent } = resolved;
    const told = sent ? "Jerv was told" : "Jerv hears this after the current reply";
    const failed = result.failed ?? [];
    const why = failed.map((f) => f.reason || f.label).join("; ");
    if (result.enacted.length === 0 && failed.length > 0) {
      return (
        <Receipt
          tone="bad"
          title={`Didn't work: ${detail.title}`}
          sub={`${why ? `${sentence(why)} ` : ""}Nothing ran. ${told}.`}
          action={{ label: "Try again", onClick: () => retry(failed.map((f) => f.id)) }}
        />
      );
    }
    if (result.enacted.length === 0 && result.held.length > 0) {
      return (
        <Receipt
          tone="bad"
          title={`Nothing ran: ${detail.title}`}
          sub={`${result.held.length} waited on something you said no to. ${told}.`}
        />
      );
    }
    if (result.enacted.length === 0) {
      return <Receipt tone="no" title={detail.title} sub={`You said no · ${told}`} />;
    }
    const parts = [
      leaves.length > 1 ? `${result.enacted.length} of ${leaves.length} done` : "You said yes",
      failed.length > 0 ? `${failed.length} didn't work (${why})` : "",
      result.held.length > 0 ? `${result.held.length} waited on a no` : "",
      told,
    ].filter(Boolean);
    return <Receipt tone="ok" title={detail.title} sub={parts.join(" · ")} />;
  }

  const topLevel = detail.nodes.filter((n) => n.parent_id === null);
  const solo = leaves.length === 1 && topLevel.length === 1 ? leaves[0] : undefined;
  const handlers: LeafHandlers = {
    onToggle: toggle,
    onStartEdit: startEdit,
    onCommitEdit: commitEdit,
    onReason: (id, v) => setReasons((r) => ({ ...r, [id]: v })),
  };
  const maps = { state, edits, reasons, editing, held, busy };
  const stop = busy || chatBusy;
  const waitTitle = chatBusy ? "Wait for the running reply to finish" : undefined;
  const words = askWords(detail, solo);
  const cameraPick = CAMERA_TALK_GRANTS.find((g) => g.minutes === cameraFor) ?? CAMERA_HOUR;

  // A camera card is either the timed microphone-and-speaker card or the one that switches a
  // camera on in this chat (op camera_chat_on), which has no time to pick: a plain yes.
  const cameraTalk =
    detail.kind === "camera-talk" && detail.nodes.some((n) => n.op === "camera_talk_grant");
  let yes = words.yes;
  let grant: (() => Promise<void>) | undefined;
  let pick: ReactNode = null;
  let grantNote: string | null = null;
  if (detail.kind === "cast") {
    grant = castForChat ? () => grantCast(proposalId) : undefined;
    pick = (
      <PickOne
        label="Next time"
        options={[
          { key: "ask", label: "Ask me again" },
          { key: "chat", label: "Don't ask in this chat" },
        ]}
        value={castForChat ? "chat" : "ask"}
        disabled={stop}
        onPick={(k) => setCastForChat(k === "chat")}
      />
    );
  } else if (cameraTalk) {
    grant = () => grantCameraTalk(proposalId, cameraPick.minutes);
    yes = cameraPick.minutes === null ? "Allow for this chat" : `Allow for ${cameraPick.label}`;
    pick = (
      <PickOne
        label="For how long"
        options={CAMERA_TALK_GRANTS.map((g) => ({ key: String(g.minutes), label: g.label }))}
        value={String(cameraPick.minutes)}
        disabled={stop}
        onPick={(k) => setCameraFor(k === "null" ? null : (Number(k) as 15 | 60 | 240))}
      />
    );
    grantNote = "Another chat that has this camera loses it.";
  } else if (detail.kind === "jcontrol") {
    const minutes = jcontrolFor;
    grant = minutes === undefined ? undefined : () => grantJControl(proposalId, minutes);
    pick = (
      <PickOne
        label="Next time"
        options={JCONTROL_GRANTS.map((g) => ({ key: String(g.minutes), label: g.label }))}
        value={String(minutes)}
        disabled={stop}
        onPick={(k) =>
          setJcontrolFor(
            k === "undefined" ? undefined : k === "null" ? null : (Number(k) as 5 | 30),
          )
        }
      />
    );
    if (minutes !== undefined)
      grantNote =
        "Until then Jerv can click, type anything and use shortcuts like Win+R in this chat without asking, including when a screen tells it to.";
  }

  const Glyph = kindIcon(detail.kind);
  const readyCount = leaves.filter((n) => state[n.id] === "in" && !held(n.id)).length;
  const yesLabel = solo ? yes : `Approve ${readyCount}`;

  return (
    <section className="fb-inline-prop" aria-label={`Proposal: ${detail.title}`}>
      <div className="ip-head">
        <span className="ip-icon" aria-hidden="true">
          <Glyph size={18} />
        </span>
        <span className="ip-title">{asQuestion(detail.title)}</span>
        <span className="ip-chip">Needs your OK</span>
      </div>
      {solo ? (
        <Leaf
          node={solo}
          hideLabel={solo.label.trim() === detail.title.trim()}
          state="in"
          edited={edits[solo.id]}
          reason=""
          editing={editing === solo.id}
          held={false}
          busy={busy}
          solo
          {...handlers}
        />
      ) : (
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
      )}
      <button
        type="button"
        className="ip-yes"
        disabled={stop || readyCount === 0}
        title={waitTitle}
        onClick={() => void approve(grant)}
      >
        {busy ? "Working…" : yesLabel}
      </button>
      {pick}
      {grantNote && <p className="ip-grant-note">{grantNote}</p>}
      <button
        type="button"
        className="ip-nope"
        disabled={stop}
        title={waitTitle}
        onClick={() => void declineAll()}
      >
        {words.no}
      </button>
    </section>
  );
}

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// A failure's reason may already end its sentence ("Casting to Parents failed: … ."): one stop.
function sentence(text: string): string {
  const said = capital(text.trim());
  return /[.!?]$/.test(said) ? said : `${said}.`;
}

// A proposal's title is Jerv's label for the change ("Play YouTube on Parents"); the card
// asks it as a question.
function asQuestion(title: string): string {
  const t = title.trim();
  return /[?.!…]$/.test(t) ? t : `${t}?`;
}

// The green yes and the plain no, in words for what the card does.
function askWords(
  detail: ProposalDetail,
  solo: ProposalNode | undefined,
): { yes: string; no: string } {
  const tv = typeof solo?.preview.tv_name === "string" ? solo.preview.tv_name : "";
  switch (detail.kind) {
    case "cast":
      return { yes: tv ? `Cast to ${tv}` : "Cast it", no: "Don't cast" };
    case "camera-talk":
      return { yes: "Allow", no: "Don't allow" };
    case "jcontrol":
      return { yes: "Do it", no: "Don't" };
    case "remove-library-video":
    case "remove-research-report":
      return { yes: "Remove it", no: "Keep it" };
    case "minecraft":
      return { yes: "Run it", no: "Don't run it" };
    case "egress":
      return { yes: "Send it", no: "Don't send" };
    default:
      return { yes: "Approve", no: solo ? "Decline" : "Decline all" };
  }
}

function kindIcon(kind: string): (p: IconProps) => ReactNode {
  switch (kind) {
    case "cast":
      return CastIcon;
    case "camera-talk":
      return MicIcon;
    case "jcontrol":
      return MonitorIcon;
    case "minecraft":
      return CubeIcon;
    case "egress":
      return GlobeIcon;
    case "remove-library-video":
    case "remove-research-report":
      return TrashIcon;
    case "owner-prefs":
      return ListIcon;
    case "appointment":
      return CalendarIcon;
    case "merge":
      return UsersIcon;
    case "correction":
      return PencilIcon;
    default:
      return NoteIcon;
  }
}

// The shared pick-one bar (DESIGN.md: the Reasoning row's `.seg-row`), for how long a yes
// lasts.
function PickOne({
  label,
  options,
  value,
  disabled,
  onPick,
}: {
  label: string;
  options: { key: string; label: string }[];
  value: string;
  disabled: boolean;
  onPick: (key: string) => void;
}): ReactNode {
  return (
    <div className="ip-pick">
      <span className="ip-pick-label">{label}</span>
      <div className="seg-row">
        {options.map((o) => (
          <button
            key={o.key}
            type="button"
            className={`seg${o.key === value ? " seg-on" : ""}`}
            aria-pressed={o.key === value}
            disabled={disabled}
            onClick={() => onPick(o.key)}
          >
            {o.label}
          </button>
        ))}
      </div>
    </div>
  );
}

// What an answered card folds to: one line, its mark, what happened, and at most one action.
function Receipt({
  tone,
  title,
  sub,
  action,
}: {
  tone: "ok" | "no" | "bad";
  title: string;
  sub: string;
  action?: { label: string; onClick: () => void };
}): ReactNode {
  const Mark = tone === "ok" ? CheckIcon : tone === "no" ? XIcon : AlertTriangleIcon;
  return (
    <output className={`fb-inline-prop done ${tone}`}>
      <span className="ip-mark" aria-hidden="true">
        <Mark size={16} />
      </span>
      <span className="ip-done-text">
        {title}
        <span className="ip-sub">{sub}</span>
      </span>
      {action && (
        <button type="button" className="ip-again" onClick={action.onClick}>
          {action.label}
        </button>
      )}
    </output>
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
  solo = false,
  hideLabel = false,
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
  /** The card's only leaf: its yes and no are the card's own buttons, so it has no tick. */
  solo?: boolean;
  /** The label only repeats the card's question. */
  hideLabel?: boolean;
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
  const cls = `ip-leaf${solo ? " solo" : ""}${out ? " out" : ""}${corrected ? " corrected" : ""}${held ? " held" : ""}`;
  return (
    <div className={cls}>
      <div className="ip-leaf-main">
        {(isMerge || !hideLabel || corrected) && (
          <div className="ip-leaf-label">
            {/* A merge reads as its two entity chips (never a uuid sentence), same as the
                panel; every other leaf shows its label. */}
            {isMerge ? (
              <MergeHead preview={node.preview} />
            ) : hideLabel ? (
              ""
            ) : (
              node.label || node.op
            )}
            {corrected && <span className="ip-edited"> · edited</span>}
          </div>
        )}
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
        {held && <span className="ip-held-badge">Waits on one you unticked</span>}
      </div>
      {!solo && (
        <button
          type="button"
          className={`ip-tick${!out ? " on" : ""}${corrected ? " corrected" : ""}`}
          aria-pressed={!out}
          aria-label={`Include ${node.label}`}
          disabled={busy}
          onClick={() => onToggle(node.id, out ? "in" : "out")}
        >
          <span className="ip-tick-box">
            <CheckIcon size={16} />
          </span>
        </button>
      )}
      {out && (
        <div className="ip-reason">
          <span className="ip-reason-label">Why not? Jerv learns from this.</span>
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
      {typeof preview.title === "string" && preview.title && (
        <span className="ip-cast-what">{preview.title}</span>
      )}
      {plays && <span className="ip-cast-plays">{plays}</span>}
      {/* The house's Philips sets read standby while lit at their home screen, so the
          box cannot tell off from on there. */}
      {preview.woke === true && (
        <span className="ip-cast-note">If the TV is off, this turns it on, and it stays on.</span>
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
