---
name: wait
version: 1
permission: read
params:
  type: object
  properties:
    seconds:
      type: integer
      description: >-
        How long to pause, in whole seconds, from 1 to 120. Anything outside that range
        is clamped.
    reason:
      type: string
      description: >-
        Optional, a few words on what you are waiting for (e.g. "rate limit on
        upload.wikimedia.org"). Shown to the owner beside the step.
  required: [seconds]
examples:
  - {seconds: 30, reason: "rate limit on upload.wikimedia.org"}
  - {seconds: 10}
---
Pause for a number of seconds, then carry on. Use this to back off when a site refuses
you for asking too often (an HTTP 429 or "Too Many Requests", or a "retry after" hint),
or to give something you started time to finish before you check on it again. Prefer
this over sleeping inside run_python: it costs nothing and the owner sees that you are
waiting, not computing. Wait only as long as the site asked, or 10 to 30 seconds when it
gave no hint, and never wait just to pass time. The owner can stop the turn while you
wait.
