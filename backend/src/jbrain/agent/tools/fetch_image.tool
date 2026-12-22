---
name: fetch_image
version: 5
permission: web
cost_class: standard
params:
  type: object
  properties:
    url:
      type: string
      description: A direct URL to an image file (e.g. an `image:` address from image_search). An Instagram post link, or a page that names a preview picture, also works.
    show:
      type: boolean
      description: Whether to show the fetched image to the owner as a card (default true). Set false when the fetch is just an intermediate step toward your answer.
  required: [url]
---
Fetch an image from the web so you can actually SEE it. web_fetch returns a page's
text and strips its images, so you cannot look at a picture on the web without this.
Give a DIRECT image URL (the .jpg/.png/.webp/.gif link, not the page around it) — find
one with image_search first, which returns direct addresses from many sites. An Instagram
post link is fetched as the post's own picture, and a web page given in place of a picture
falls back to the preview picture the page offers for link previews. If a site refuses (a
403, a 429, or a web page with no picture), fetch a result from ANOTHER site instead of
retrying that one, and tell the owner which site refused if you end up without the picture.

Use this whenever you need to look at or compare against an image on the internet — a
product photo, a diagram, a reference picture — since you can't see web images
otherwise. It returns an image_id. When you can see pictures the image comes back
attached, and view_images brings it (and others) back into view later; when you can't,
hand the id to analyze_image (with source_image_id) to inspect it, or to compare_images
to compare it with another image (for example a still you grabbed from a video). If the URL isn't a real image, it says so — don't
invent what the picture shows; fetch it and look.

By default the owner sees the fetched image as a card; pass show=false when it's only
a step toward your real answer. To keep a picture or file for the work (photos for a video, a
song, a clip, a PDF), or to list the pictures on a web page, use save_file.
