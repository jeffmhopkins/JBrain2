---
name: send_message
version: 1
permission: web
params:
  type: object
  properties:
    to:
      type: string
      description: Who to send it to — a family member by name, a contact by name, or a phone number or email address.
    text:
      type: string
      description: The message, as it will arrive.
    channel:
      type: string
      description: text or email (default text).
  required: [to, text]
---
Send a text message or an email, from the household's account, to a family member, a contact,
or any phone number or address. It is delivered at once and cannot be unsent.
