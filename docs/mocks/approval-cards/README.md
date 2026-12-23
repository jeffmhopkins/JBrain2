# Approval cards — one look for every approval in the chat

> **Status:** GUI gate settled — **owner chose A, the question card** (`a-question-card.html`,
> 2026-12-23), now the binding spec for `agent/InlineProposal` (DESIGN.md "Inline approval
> card"). B and C are kept as the record.

## The problem

The owner tried to approve "Play YouTube on Parents" and could not tell what had happened. The
old card (`../inline-approvals/d-one-tree.html`) put a ✓ and ✕ on the leaf, *Just once* and
*This chat* in the foot beside "1 of 1 ready", and folded to "Enacted 0 operations · 1 held".
The outcome sent to Jerv then showed in the chat as if the owner had typed it ("Enacted nothing
… Returned to assistant as 0 approvals"). The TV had in fact refused the cast, and nothing on
screen said so.

## The three directions

Each page shows the cast card waiting in the chat, the same card working, approved, declined and
failed, and the camera, PC-click and several-notes asks in the same style.

- **A · The question card** (chosen). The past-chats ask grown into the one card every approval
  uses: a question for a title with *Needs your OK*, the thing itself, one big green yes, the
  shared pick-one bar for how long it lasts, then a plain no. It folds to a one-line receipt.
- **B · Picture first.** The thing leads edge to edge, then *Not now* and a wide green yes side
  by side, and extras on one line above them. Answered, it shrinks to a thumbnail with a badge.
- **C · One row.** A single compact row inside the reply: a small picture or icon, the question,
  and the yes with an ✕ beside it, extras on a short line under it.

## What A settled

One tap approves, with no arming tap. The pick-one bar is the Reasoning row's `.seg-row`. A
refusal at enact is a **failed** receipt with the executor's reason and *Try again*, never
"held". The outcome Jerv reads draws no owner bubble. The mock's quiet "You said yes · Jerv was
told" line between turns was folded into the receipt itself, since the bubble it replaced is
gone.
