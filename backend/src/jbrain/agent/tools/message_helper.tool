---
name: message_helper
version: 1
permission: web
cost_class: cheap
params:
  type: object
  properties:
    id:
      type: string
      description: The helper's id or label.
    text:
      type: string
      description: Your direction or answer, a sentence or two.
  required: [id, text]
examples:
  - {id: "100m world record", text: "Skip Wikipedia; World Athletics' own record page is enough."}
---
Send one helper direction, or the answer to a question it asked you. It reads the message
after its current step and keeps going with it. Use it to narrow a search, point it at a
source, tell it what another helper already found, or answer what it asked. A helper takes
at most six messages a turn, so make each one count.
