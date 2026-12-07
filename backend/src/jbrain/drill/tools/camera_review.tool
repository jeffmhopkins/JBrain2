---
name: camera_review
version: 1
permission: web
params:
  type: object
  properties:
    camera:
      type: string
      description: Which camera — doorbell, driveway, garage, attic, back garden, side path, laundry room, living room, or all.
    since:
      type: string
      description: Optional. How far back to review, e.g. 10m or 2h. Without it, the live view.
  required: [camera]
---
Review the house's cameras. By design you never see the footage: a separate vision agent
watches it and returns a plain-text analysis, time-stamped, of what each camera shows and what
changed (people, animals, vehicles, doors, light). It describes what is visible and does not
guess who people are.
