---
name: tell_helper
version: 1
permission: read
cost_class: cheap
params:
  type: object
  properties:
    to:
      type: string
      description: The other helper's label, as your brief names it.
    text:
      type: string
      description: What to pass on, a sentence or two.
  required: [to, text]
examples:
  - {to: "ATP #1", text: "I already fetched atptour.com/en/rankings/singles: Zverev is No. 1."}
---
Pass something to another helper of this turn: a page you already read for its part, a fact
it needs, or a warning about a dead end. It reads your message after its current step. jerv
sees every message. At most six.
