---
name: card_values
version: 1
permission: mutate
params:
  type: object
  properties:
    action:
      type: string
      enum: [list, read, scan]
      description: >-
        list: the owner's card stacks with their totals. read: one stack's cards, values and
        open questions (give stack_id). scan: start a scan of a video or photos the owner
        attached in THIS chat (give attachments).
    stack_id:
      type: string
      description: With read, the stack's id (from list or scan; its first 8+ characters do).
    attachments:
      type: array
      items: {type: string}
      description: With scan, the ids of ONE video, or of up to 30 photos, attached in this chat.
    title:
      type: string
      description: With scan, a name for the stack ("Holiday stack"). Optional.
  required: [action]
examples:
  - {action: list}
  - {action: read, stack_id: "6f1c2a9e"}
  - {action: scan, attachments: ["0c7d41e2"], title: "Binder pages"}
---
The owner's trading-card stacks on the Card values screen: a video or photos of a stack of
cards (Pokémon above all) that the box reads card by card on its own vision model and prices
from the TCGdex catalog (TCGplayer market prices in dollars, Cardmarket in euros). This tool
only reads and starts scans; it shows nothing in the chat, so use its data in your answer.

- **scan** takes the video or photos the owner attached here and starts the scan as a
  background job (a short clip takes a minute or two). It answers at once with the stack's id;
  call read with it later (`wait` between, or come back next turn) for the cards.
- **read** gives each card: the printing it matched, its condition (NM, LP, MP, HP, eyeballed
  from the picture), its value (the near-mint market price scaled for condition), and any open
  question, with the candidate printings. The total counts dollar prices only. Every value is a
  raw-card estimate, not an appraisal; say so if the owner treats it as one.
- Answering the box's questions, fixing a condition and making or turning off the stack's
  share page happen on the Card values screen, not here: point the owner there. If a stack has
  a share page, read gives its link.
