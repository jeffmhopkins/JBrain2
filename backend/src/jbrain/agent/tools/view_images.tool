---
name: view_images
version: 1
permission: web
cost_class: cheap
params:
  type: object
  properties:
    image_ids:
      type: array
      items:
        type: string
      description: Ids of chat images to look at — images you generated or edited, grabbed from a video (grab_frame), fetched from the web (fetch_image), or compared. The first 8 characters of an id are enough.
    attachment_ids:
      type: array
      items:
        type: string
      description: Ids of images the owner attached this chat. Combine with image_ids; at most six images in total.
    region:
      type: array
      items:
        type: number
      description: Optional zoom into ONE image - [x1, y1, x2, y2] as 0-1000 fractions across and down it (e.g. [500, 0, 1000, 500] is the top-right quarter). That part comes back cut from the full-resolution original.
---
Put one or more chat images in front of you again, by id, so you can look at them
yourself: an image that has dropped out of view, or several you want to see side by
side to compare, check or choose between. The pictures come back attached to the
result, in the order given; nothing is shown to the owner, so say what you see.
You do not need this for a picture that is still in view.

A picture in view is scaled down to fit (a tool's to about 2000 px on its long side,
1024 when several come at once, and a large photo is shrunk by your vision encoder too),
so small text or fine detail can be lost. To read or check
it, zoom: pass one id with `region`, and that part comes back at the original's full
resolution. Read the box off the picture you already have, in 0-1000 fractions.
