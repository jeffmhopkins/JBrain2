---
name: generate_puppet
version: 1
permission: web
side_effecting: true
cost_class: expensive
params:
  type: object
  properties:
    words:
      type: string
      description: What the puppet looks and sounds like, in plain words (under 1000 characters).
    start_from:
      type: string
      description: Optional. A puppet to change instead of starting fresh (tom, scout or a full id), with words saying what to change.
  required: [words]
examples:
  - {words: "a cheerful lighthouse keeper with a yellow raincoat and a deep voice"}
  - {words: "the same, but with a green beard", start_from: "tom"}
---
Draws a new cartoon puppet from words on the box's own model and saves it as a draft;
data only, it shows no card. It takes a few minutes and one runs at a time. It answers with
the draft's id, name, voice and mouth style: use the id at once as make_video's presenter or
puppet recipe, or check_video's presenter. A draft is swept a day after it was drawn: ask
the owner whether to keep it, and keep it with puppets keep=true when they say so. Only when
the owner asks for a new character; Tom and Scout come free.
