---
name: read_book
version: 1
permission: read
params:
  type: object
  properties:
    section:
      type: string
      description: 'A section name from your sheet''s list, to read it whole.'
    query:
      type: string
      description: 'Or words to find in the adventure, such as a place or a person''s name.'
    book:
      type: string
      description: 'Which book a section is in, only when the same name is in two books.'
---
Read the adventure you are running: a section by name, or the sections that match words. This
is the referee's book: the players never see it, so reveal it only through play. With neither
argument it lists this chapter's sections.
