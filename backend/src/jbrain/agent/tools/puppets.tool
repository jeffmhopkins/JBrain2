---
name: puppets
version: 3
permission: web
side_effecting: true
cost_class: cheap
params:
  type: object
  properties:
    puppet_id:
      type: string
      description: Optional. One puppet to look up, tom, scout or a full id this tool listed.
    drafts:
      type: boolean
      description: Optional. true lists the day's unkept drawings too (default false).
    show:
      type: boolean
      description: Optional. true shows the owner the puppets as a card they can tap to hear; default false is data only.
    keep:
      type: boolean
      description: Optional. With puppet_id, true keeps that draft so it is not swept; for an unsaved change to a puppet, it saves the change over that puppet. Only when the owner says to keep it.
    look:
      type: boolean
      description: Optional. With puppet_id, true renders that puppet as a picture for you to judge your own drawing.
    question:
      type: string
      description: Optional. With look, what to check if your model reads the picture through a vision model ("does the collar sit right?").
    name:
      type: string
      description: Optional. With puppet_id, a new name for a saved puppet or draft (not tom or scout).
examples:
  - {}
  - {drafts: true}
  - {puppet_id: "tom"}
  - {show: true}
  - {puppet_id: "0b6a54f2-5d1e-4c8e-9f0a-3e2d1c4b5a69", keep: true}
  - {puppet_id: "0b6a54f2-5d1e-4c8e-9f0a-3e2d1c4b5a69", look: true}
  - {puppet_id: "0b6a54f2-5d1e-4c8e-9f0a-3e2d1c4b5a69", name: "Captain Bill"}
---
The cartoon characters a video can put on screen speaking its narration: Tinker Tom and
Scout, always there, then the owner's kept puppets (and with drafts=true the day's unkept
drawings), each with its id, voice and mouth style. Data only unless show=true, which puts
them in the chat as a card of thumbnails that talk when tapped: show them when the owner
asks to see the puppets, not when you only need an id. Use an id as make_video's presenter
or puppet recipe, or check_video's presenter. A draft is swept a day after it was drawn;
keep=true with its puppet_id keeps it, when the owner says to. look=true with a puppet_id
renders it so you can judge a drawing you made: when something looks wrong, redraw it with
generate_puppet start_from and words saying what to change, then look again, until it is
right (a few rounds, not endlessly). name renames a saved puppet, as when you made one for
a video and want to name it.
