---
name: mark_xp
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: 'The crew seat: s1, s2, s3 or s4.'
    track:
      type: string
      description: insight, prowess, resolve or playbook.
  required:
  - seat
  - track
---
Mark experience for a crew member who struggled with their flaw, played to their playbook or
the crew's drive. Desperate rolls mark it on their own.
