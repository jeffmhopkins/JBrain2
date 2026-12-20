---
name: ask_jerv
version: 1
permission: read
cost_class: cheap
params:
  type: object
  properties:
    question:
      type: string
      description: One short, specific question.
  required: [question]
examples:
  - {question: "The brief says 'current record': men's outdoor 100 m, or indoor 60 m too?"}
---
Ask jerv, who gave you your brief, a question when the brief is unclear or you need a
decision you should not guess. It returns at once: keep working on what you can, and jerv's
answer arrives with one of your next tool results. If none comes, go on with your best
judgment and say in your summary what you assumed. Anything that needs the owner's decision
goes through jerv this way too; you never ask the owner yourself. At most three questions.
