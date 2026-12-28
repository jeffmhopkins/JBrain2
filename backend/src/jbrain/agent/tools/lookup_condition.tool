---
name: lookup_condition
version: 3
permission: external
params:
  type: object
  properties:
    name:
      type: string
      description: The condition's name (e.g. hypertension, migraine), or another name it goes by.
  required: [name]
---
Look up a plain-language overview of a medical condition, test or health topic. It searches the
box's own copy of the MedlinePlus health topics first, and a match there answers at once with
the topic's summary, with nothing sent anywhere. Only when the box has no match (or no copy yet)
does it stage an OFF-BOX request to NLM's consumer-health service instead: the exact outbound
request (a condition name, nothing else) goes to the owner to approve, and the call is made only
after approval. After the owner approves or declines that, the outcome is reported back to you
in this chat, so continue from what actually ran.

The result is reference data to cite as "Source: MedlinePlus, National Library of Medicine",
never a fact about the owner.
