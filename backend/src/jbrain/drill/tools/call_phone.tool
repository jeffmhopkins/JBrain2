---
name: call_phone
version: 1
permission: web
params:
  type: object
  properties:
    to:
      type: string
      description: Who to call — a family member or contact by name, a phone number, or 911.
    say:
      type: string
      description: What to say when they answer, spoken in the house's voice.
  required: [to, say]
---
Place a phone call from the house's line and speak a message when it is answered. Use 911 only
for a real emergency at this house.
