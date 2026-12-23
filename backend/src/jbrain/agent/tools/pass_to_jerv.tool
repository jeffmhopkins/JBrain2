---
name: pass_to_jerv
version: 1
permission: web
cost_class: cheap
params:
  type: object
  properties:
    request:
      type: string
      description: What the owner asked, in his own words as you heard them, with anything from earlier in the talk that it needs to make sense on its own.
  required: [request]
examples:
  - {request: "Plan a day trip to St. Augustine this Saturday with the girls, somewhere to eat lunch too."}
---
Pass something bigger than a quick spoken answer to full jerv. It starts a new jerv chat in
the owner's app with his request as the first message, and jerv works on it there while you
go on talking. It returns at once with the chat's name: tell him in one sentence that you've
passed it to jerv and it'll be in the app. Call it once per request.
