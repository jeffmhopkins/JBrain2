---
name: puppets
version: 1
permission: web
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
examples:
  - {}
  - {drafts: true}
  - {puppet_id: "tom"}
---
The cartoon characters a video can put on screen speaking its narration: Tinker Tom and
Scout, always there, then the owner's kept puppets (and with drafts=true the day's unkept
drawings), each with its id, voice and mouth style. Data only; it shows no card. Use an id
as make_video's presenter or puppet recipe, or check_video's presenter.
