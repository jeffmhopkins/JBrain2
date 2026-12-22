# Jerv asks another chat: mocks

> **Status:** Living · **Last verified:** 2026-12-22

The mocks for `docs/proposed/CROSS_CHAT_MESSAGES_PLAN.md`. The owner asked on 2026-12-21: "can you
ask that chat to build me a new card for the launch?", with the message going to the past chat
jerv had just found, and the traffic shown in the Sub agents tab under an "Other chats" group.
`mock.html` (with `tokens.css`, the app's own tokens) is the source; the PNGs are its render.

- `1-asking-chat.png`: the draft and its approval card (Allow once · Allow for rest of chat ·
  Cancel), the live card while the other chat works, the reply coming back, and the edge cases
  (a busy chat reads it at its next tool step; the other chat asks a question back).
- `2-receiving-chat.png`: the request as a violet "From another chat" bubble that names its
  sender; the same message read mid-reply at a tool step; the receiving chat's panel listing who
  asked it.
- `3-panel-options.png`: three panel layouts. **The owner picked A** (2026-12-21): an "Other
  chats" group inside the Sub agents tab, arrows for direction.
- `4-inline-link.png`: the inline past-chat chip and the best-match card with **Ask this chat**,
  plus the open questions as they stood.
- `5-passing-artifacts.png`: files going out with a message as links, each **Read only** or
  **Can edit**; the receiving shelf's "Linked from other chats" with ↙ tags; a read-only file
  copied before any change while an editable one gets a new version in its home chat; the
  reply's links coming back.

Decided by the owner (2026-12-21): panel option A; every send needs an OK, Allow once or Allow for
rest of chat; one hop only; artifacts pass as links, each read-only or editable; a busy chat reads the message at its next tool step, the way a
message sent mid-reply does.
