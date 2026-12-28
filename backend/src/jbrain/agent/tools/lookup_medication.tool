---
name: lookup_medication
version: 3
permission: external
params:
  type: object
  properties:
    name:
      type: string
      description: The medication's name (e.g. metformin, Lipitor), with a strength when it matters (metformin 500).
  required: [name]
---
Look up reference information about a medication: its ingredients, brands, strengths and dose
forms. It searches the box's own copy of NLM RxNorm first, and a match there answers at once,
with nothing sent anywhere. Only when the box has no match (or no copy yet) does it stage an
OFF-BOX request to NLM's drug database instead: the exact outbound request (a medication name,
nothing else) goes to the owner to approve, and the call is made only after approval. After the
owner approves or declines that, the outcome is reported back to you in this chat, so continue
from what actually ran.

The result is reference data to cite with its source (NLM RxNorm), never a fact about the owner.
It names drugs, not what they are for or their side effects: say so rather than guess.
