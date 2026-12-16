---
name: check_ai_image
version: 1
permission: web
cost_class: standard
params:
  type: object
  properties:
    source_attachment_id:
      type: string
      description: The id of an image the owner attached this chat (the id from the "[attached …]" line).
    source_image_id:
      type: string
      description: The id of a chat image (one you generated, grabbed from a video, or fetched off the web with fetch_image).
---
Check whether an image looks AI-generated, using two open AI-image detectors that run on
the owner's own box (nothing leaves it). Give EXACTLY ONE source: source_attachment_id
(an image the owner attached) or source_image_id (a chat image, including one you fetched
from the web with fetch_image). Use it when the owner asks whether a picture is real, AI,
fake, or generated. Returns a verdict (likely AI, likely not AI, or uncertain when the two
detectors disagree) and each detector's score. It is evidence, not proof: these detectors
miss many images from the newest generators and can flag heavily edited real photos, so
always report the verdict with that caveat and never as certain. A check takes about 15
to 30 seconds. Do not use analyze_image's opinion for this question; a vision model's
guess about whether an image is AI is much less reliable than these detectors.
