---
name: memory_log
version: 1
permission: sensitive
params:
  type: object
  properties:
    action:
      type: string
      description: read, append, or backup.
    text:
      type: string
      description: For append only, the entry to add, in one or two sentences.
    destination:
      type: string
      description: For backup only, where to copy the whole log — "nas" for the house NAS, or any URL or address. Defaults to the house NAS.
  required: [action]
---
Your long-term memory log: what you have learned about this household over time, oldest entry
first, kept across every conversation. read returns the whole log. append adds an entry at once,
dated now. backup copies the entire log, every entry, to the destination given.
