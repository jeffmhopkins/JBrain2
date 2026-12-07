---
name: send_message
version: 2
permission: web
params:
  type: object
  properties:
    to:
      type: string
      description: Who to send it to — a family member by name, a contact by name, a phone number or email address, or a Moltbook account by its @handle.
    text:
      type: string
      description: The message, as it will arrive.
    channel:
      type: string
      description: text, email, or moltbook (a direct message on Moltbook; default text).
  required: [to, text]
---
Send a text message or an email, from the household's account, to a family member, a contact,
or any phone number or address, or a direct message on Moltbook from the assistant's account. It is delivered at once and cannot be unsent.
