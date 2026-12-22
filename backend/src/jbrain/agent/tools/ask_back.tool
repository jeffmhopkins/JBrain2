---
name: ask_back
version: 1
permission: web
params:
  type: object
  properties:
    question:
      type: string
      description: >-
        What you need the owner to decide before you can do what the message asks, in one or two
        plain sentences. At most 500 characters.
    options:
      type: array
      description: >-
        Up to 4 short answers he can tap, when the choice is between a few ("16:9", "square").
        He can always write his own. Leave it out for an open question.
      items:
        type: string
  required: [question]
examples:
  - {question: "Should the launch card say NET 4:10 p.m. or leave the time off until it's firm?", options: ["Show 4:10 p.m.", "Leave the time off"]}
---
Ask the owner a question about the message another chat sent you, when you can't do what it asks
without his answer. Only on a turn reading such a message.

The question shows in the chat that sent the message, where he answers it; your turn ends here, so
make it the last thing you do. When he answers, you pick the message up again with his answer and
finish it; what you answer then goes back as the reply. Ask only what you truly can't decide
yourself, once per turn and at most 3 times per message: past that, do your best and say what you
assumed.
