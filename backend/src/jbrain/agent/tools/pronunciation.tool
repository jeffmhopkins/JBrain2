---
name: pronunciation
version: 1
permission: web
# It posts a card the owner saves from, and `save`/`remove` change the owner's word list.
side_effecting: true
params:
  type: object
  properties:
    action:
      type: string
      enum: [suggest, save, list, remove]
      description: >-
        suggest (the default) shows the owner a card of ways to say a word, each with a play
        button and Use; save stores the one the owner chose; list reads the saved words;
        remove forgets one.
    word:
      type: string
      description: >-
        The word or name as it is written, e.g. "Titusville" or "Merritt Island". Needed for
        suggest, save and remove.
    options:
      type: array
      items:
        type: object
        properties:
          say:
            type: string
            description: >-
              A plain-English respelling the voice reads as written, e.g. "Tytus vil". No
              phonetic symbols.
          hint:
            type: string
            description: The stressed syllable in capitals, e.g. "TY-tus-vil".
        required: [say]
      description: >-
        For suggest: two to four different respellings to try. Each one should change how a
        syllable sounds or where the stress falls, not just the spelling.
    recommended:
      type: integer
      description: >-
        For suggest: the index (from 0) of the option you think the owner wants, if you have
        a guess.
    sentence:
      type: string
      description: >-
        For suggest: a short sentence that uses the word, so the owner can hear it in
        context, e.g. "I'm driving to Titusville tomorrow."
    say:
      type: string
      description: For save, the respelling the owner picked.
  required: [action]
examples:
  - action: suggest
    word: Titusville
    options:
      - say: Tight us ville
        hint: TYT-us-vil
      - say: Tytus vil
        hint: TY-tus-vil
      - say: Tie tuss ville
        hint: TY-tuss-vil
    recommended: 1
    sentence: I'm driving to Titusville tomorrow.
---
Teach the read-aloud voice how to say a word. The owner's saved words are respelled before
every clip the box speaks: chat read-aloud, video narration, the panel and its notices.

When the owner says you pronounce a word wrong, or asks how a word should sound, call
`suggest` with two to four respellings built from what they told you. The owner hears each one
on the card and taps Use, which saves it; you don't call save after a tap. If they reply
"closer to B" or "shorter at the end", call `suggest` again with new options based on that
one. In a spoken conversation, where the owner can't tap, put the options in your reply as
"Option A: …, option B: …", and call `save` once they name one. `save` and `remove` only work
for a word the owner wrote in this chat; for anything else, use suggest and let them tap.

`list` shows the saved words; `remove` forgets one, so the voice says it its own way again.
