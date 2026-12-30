---
name: puppets
version: 2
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
      description: Optional. With puppet_id, true keeps that draft so it is not swept. Only when the owner says to keep it.
examples:
  - {}
  - {drafts: true}
  - {puppet_id: "tom"}
  - {show: true}
  - {puppet_id: "0b6a54f2-5d1e-4c8e-9f0a-3e2d1c4b5a69", keep: true}
---
The cartoon characters a video can put on screen speaking its narration: Tinker Tom and
Scout, always there, then the owner's kept puppets (and with drafts=true the day's unkept
drawings), each with its id, voice and mouth style. Data only unless show=true, which puts
them in the chat as a card of thumbnails that talk when tapped: show them when the owner
asks to see the puppets, not when you only need an id. Use an id as make_video's presenter
or puppet recipe, or check_video's presenter. A draft is swept a day after it was drawn;
keep=true with its puppet_id keeps it, when the owner says to.
