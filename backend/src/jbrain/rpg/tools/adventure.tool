---
name: adventure
version: 1
permission: read
params:
  type: object
  properties:
    action:
      type: string
      description: '"done" when a section of the book has been played through; "clue" when
        the crew has found something the adventure needs them to know.'
    section:
      type: string
      description: For done, the section's name as your sheet lists it.
    text:
      type: string
      description: For clue, what the crew now knows, in one line.
    seat:
      type: string
      description: For clue, optional, the seat of the Traveller who found it.
  required:
  - action
---
Keep your record of where play stands in the book. Every section you read_book is noted for you;
mark one done once its events are played out, and note each clue the crew finds. Your sheet then
shows what is done, what is still in play, the next section in the chapter's order and the clues
they hold. The record is yours alone and carries to the next game in this chapter.
