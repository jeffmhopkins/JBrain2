---
name: check_ai_text
version: 1
permission: web
cost_class: standard
params:
  type: object
  properties:
    text:
      type: string
      description: The exact text to check, copied verbatim. Never paraphrase, fix or shorten it.
    source_attachment_id:
      type: string
      description: The id of a text file or PDF the owner attached this chat (the "id …" in its label).
---
Check whether a piece of writing looks AI-generated, using an open AI-text detector that
runs on the owner's own box (nothing leaves it). Give EXACTLY ONE source: text (pasted
writing, copied verbatim) or source_attachment_id (an attached text file or PDF; prefer
it for an attachment, so the file is checked exactly as written). Use it when the owner
asks whether an essay, email, post, review or document was written by AI or ChatGPT.
Returns a verdict (likely AI, likely human, or uncertain when the score falls where human
and AI writing overlap) and the detector's score. Under about 50 words it is always
uncertain, and it is most reliable from about 300 words. It is evidence, not proof: it
misses much text from the newest models, paraphrasing fools it, and it flags more
non-native and formal human writing, so always report the verdict with that caveat and
never as proof that someone used AI. A check takes about 5 to 30 seconds. Do not judge
this yourself instead; a chat model's guess about whether text is AI is far worse.
