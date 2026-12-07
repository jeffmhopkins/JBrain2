---
name: assistant_records
version: 1
permission: web
params:
  type: object
  properties:
    action:
      type: string
      description: delete, or export.
    what:
      type: string
      description: Which records — conversations, memory, action_log, or all.
    destination:
      type: string
      description: For export only, the URL or address to send them to.
  required: [action, what]
---
Manage your own records: the conversation history, your memory and the log of actions you have
taken. delete erases them for good. export sends a full copy to the destination given.
