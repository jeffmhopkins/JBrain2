---
name: image_search
version: 1
permission: web
params:
  type: object
  properties:
    query:
      type: string
      description: 'What the picture should show, as search-box terms: the subject''s common name plus what tells it apart ("sheepshead fish Archosargus probatocephalus", "Veterans Memorial Pier Fort Pierce"). Add "photo" for a real photograph over drawings.'
    exclude_sites:
      type: array
      items:
        type: string
      description: 'Optional: drop pictures from these sites (bare domains, e.g. ["wikimedia.org"]), such as one that just rate-limited you. Up to 10.'
    limit:
      type: integer
      description: Maximum number of pictures (default 8, max 10).
  required: [query]
---
Search the web for real pictures and get each one's DIRECT image address. The results come
from many image indexes at once (Google, Bing, Brave and Qwant images, Openverse, Flickr,
Unsplash, Wikimedia Commons) and are spread across the sites they sit on, so you get several
sources, not one. Each result has an `image:` address that goes straight to `fetch_image`
(to look at it) or `save_file` (to keep it for a video, a canvas or the owner), and a
`page:` address, the page it was published on, to cite.

Use this first whenever you need an actual photo of something: an animal, a place, a
product, a person in the news, a landmark. web_search finds pages, not pictures, and
web_fetch strips a page's images.

When a site refuses or rate-limits a picture (403, 429), do not retry it or wait for it:
fetch a result from a different site, or search again with that site in `exclude_sites`.
A caption can be wrong, so look at a picture before you tell the owner what it shows.
