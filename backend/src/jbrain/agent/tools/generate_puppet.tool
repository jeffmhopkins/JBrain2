---
name: generate_puppet
version: 3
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
    show:
      type: boolean
      description: Optional. Default true shows the new puppet talking with Keep and Try again; false keeps it out of the chat.
  required: [words]
examples:
  - {words: "a cheerful lighthouse keeper with a yellow raincoat and a deep voice"}
  - {words: "the same, but with a green beard", start_from: "tom"}
---
Draws a new cartoon puppet from words on the box's own model, saves it as a draft and
shows it in the chat talking, with Keep and Try again (show=false is data only, as when you
draw one only to put straight into a video). It takes a few minutes and one runs at a time.
It answers with the draft's id, name, voice and mouth style: use the id at once as
make_video's presenter or puppet recipe, or check_video's presenter. A draft is swept a day
after it was drawn, unless the card's Keep keeps it; when the owner says in words to keep
it, call puppets with keep=true. Check a drawing with puppets look=true before putting it in a
video, and redraw with start_from to fix what looks wrong. Draw one when the owner asks for
a new character or a video calls for one; Tom and Scout come free.
