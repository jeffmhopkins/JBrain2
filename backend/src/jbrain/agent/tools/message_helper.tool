---
name: message_helper
version: 3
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
    handover:
      type: array
      items: {type: string}
      description: For a builder only, pictures, uploads or tracks it may now use, by full key (img:<id>, att:<id>, music:<id>), at most 8.
  required: [id, text]
examples:
  - {id: "100m world record", text: "Skip Wikipedia; World Athletics' own record page is enough."}
---
Send one helper direction, or the answer to a question it asked you. It reads the message
after its current step and keeps going with it. Use it to narrow a search, point it at a
source, tell it what another helper already found, or answer what it asked. A helper takes
at most six messages a turn, so make each one count. To give a builder a picture
or an upload it lacks, list its key in `handover`; naming an id in `text` hands nothing over.
