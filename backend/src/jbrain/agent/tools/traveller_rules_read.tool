---
name: traveller_rules_read
version: 2
permission: web
params:
  type: object
  properties:
    book:
      type: string
      description: The book's id. Optional when the box holds one rules book.
    section:
      type: string
      description: The section's name, as the contents or a search gave it. Leave it out for the book's list of sections.
    offset:
      type: integer
      description: Where to read on from in a long section, in characters.
---
Read one section of the owner's Traveller rulebook in full, with its pages, or with no section
the book's list of sections. Read the section before you quote its tables, numbers or pages; a
search snippet is not enough.
