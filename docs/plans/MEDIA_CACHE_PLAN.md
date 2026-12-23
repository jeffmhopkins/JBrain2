# Keep images, artifacts and long chats on the phone, inside a size limit

> **Status:** In progress · **Last verified:** 2026-12-23 — C1 built (`api/blob_cache.py`), C2 built (`api/small_versions.py`); 2 GB per device by default (owner, via the coordinator, 2026-12-23); health, finance and location files are cached like the rest (owner, 2026-12-23) · **Waves:** C1✅ C2✅ C3◻️ C4◻️ C5◻️

Jeff (2026-12-22): "I think maybe we need to look into image or artifact caching now that we'll have
the Android app as well. We should keep a certain amount of artifacts cache so it opens up faster,
but limited it to a certain amount of gigabytes etc. Got to be smart about it." And: "Caching might
even be good for sessions that are long." And: "maybe we also need to keep thumbnails of things
versus full scale?"

## 1. What happens today

The Android app is the PWA in a WebView (`ANDROID_APP_PLAN.md`), so one cache in the PWA's service
worker serves both the browser install and the app. Today that worker precaches only the app's own
code (`frontend/vite.config.ts`, Workbox `generateSW`, no runtime routes). Everything else relies on
the browser's HTTP cache, which the page can neither size nor see.

| What | Route | Cache header today | Result on a reopen |
| --- | --- | --- | --- |
| Generated image, its thumb and edit source | `/api/images/generated/{id}…` | `private, max-age=1y, immutable` | Kept by the HTTP cache until the browser evicts it. |
| Video frame thumbs | `/api/chat-attachments/{id}/thumb/{sha}` | immutable | Same. |
| Chat upload or saved file (photo, audio, video, PDF) | `/api/chat-attachments/{id}` | none | Revalidated or re-downloaded every open. |
| Kept-shelf file | `/api/kept/{id}/file` | none | Same. |
| Music track, stems | `/api/music/generated/{id}/audio`, `…/stems/{stem}` | none | Same. |
| Music cover, video strip | | `private, max-age=300` | Re-downloaded after 5 minutes. |
| Rendered video and poster | `/api/videos/{id}/video`, `…/poster` | none | Re-downloaded; the video streams by Range. |
| Long chat | `/api/sessions/{id}/transcript` | none | The whole transcript, every turn, on every open. |

**Everything outside the Images gallery loads at full size.** The gallery grid uses the 640 px
WebP from `/api/images/generated/{id}/thumb`, but a chat's image cards, the Artifacts dock's tiles
and the Kept shelf all load the full render (`generatedImageUrl`), and an uploaded photo's tile is
the whole upload (`chatAttachmentUrl`; `ArtifactsPanel.tsx` `stillSrc`). A video upload's tile is
the video itself at `#t=0.1`, so the browser starts fetching the file to draw one frame. A 12 MP
phone photo is 3 to 6 MB; its small version is about 40 KB. Neither route answered a conditional
request with a 304 (Starlette's `FileResponse` never does), so a revalidation re-sent every byte.

The HTTP cache is also the wrong place to hold these for good: Chromium sizes and evicts it on its own
terms, and sign-out in the browser leaves it in place.

## 2. The design

**Small versions everywhere a list or a chat shows a picture.** Two widths per blob and no
more: 640 px for a list tile, 1280 px for a chat card (a card is a phone's whole width, about
1,200 device pixels). A WebP, never upscaled, EXIF-upright, not cropped (a tile crops with CSS; a
chat shows it whole, a long screenshot fitted in six widths). Made on the box on first ask from
the blob's own bytes, so photos already on the box get one the first time they are shown with no
backfill job, and stored by the source blob's digest (`storage.FsDerivedStore`, under the blob
volume's `ns-derived/`) so a restart never makes it again. The route is per thing, never by sha
(`/api/chat-attachments/{id}/small/{w}`, `/api/kept/{id}/small/{w}`,
`/api/images/generated/{id}/small/{w}`), so the domain firewall still decides who sees it. A still
gets one; a video gets its most typical early frame (ffmpeg's `thumbnail` filter); anything else,
or bytes that won't decode, answers 404 and the tile keeps its glyph card. The chat's image card,
the Artifacts dock, the Kept shelf, the linked-work list and the TV previews show the small
version; the full file loads only when opened (the full-screen viewer, the player, a download).
A GIF is left whole (a still would stop it moving), and a tile whose small version fails
falls back to the full file. Deleting a blob (`FsBlobStore.delete`) deletes its small versions with
it, so a deleted photo leaves no copies. A video's frame is read with a video-only demuxer
allowlist, from frames scaled down first; a file past 50 MB called a picture is not read. A busy
box (an ffmpeg timeout) answers 503 and is asked again, never remembered as a file with none.
A bare video upload's tile keeps its paused clip, because the clip's header is the only place its
length is known, but wears the small first frame as its poster. The gallery keeps its cropped
`/thumb`.

**One budget, owned by the PWA.** A runtime route in the service worker keeps id-addressed bytes in
Cache Storage (`jbrain-media-v1`), with a small IndexedDB index of each entry's size and last-opened
time. The worker enforces a byte limit itself, because Workbox's expiration plugin counts entries,
not bytes.

- **What goes in.** Only responses whose URL names one set of bytes forever: generated images,
  chat attachments, kept files, music audio and covers, stems, video posters, frame thumbs. A
  `200` only, never a `404`/`206`/error, and never a response marked `no-store`.
- **The limit.** Owner-set in Settings → *This device*, 2 GB by default. The worker also
  never uses more than half of what `navigator.storage.estimate()` says the origin may hold, so a
  nearly full phone gets a smaller cache rather than an eviction storm.
- **What is cleared first.** Least recently *opened*, not least recently cached: a photo looked at
  yesterday outlives a video fetched once a month ago. Small versions sit in their own cache
  (`jbrain-small-v1`) and are cleared only after every full file is gone: they cost almost
  nothing and are what every list and chat shows. Over the limit, the worker drops the oldest until it is back
  under 90%, so it is not trimming on every save.
- **Big files.** A single file over 100 MB is not kept (a long video): one would push out hundreds
  of photos. Rendered videos stream by Range, which Cache Storage does not answer; a kept video under
  the cut is served from the cached copy with a range slice made in the worker.
- **Fresh opens.** A hit is answered from the phone with no network round trip. A miss fetches,
  shows, and stores in the background.
- **Clearing.** Signing out of the PWA deletes `jbrain-media-v1`, `jbrain-small-v1` and the index,
  and the sign-out reply sends `Clear-Site-Data: "cache"` so the HTTP cache's year-long copies
  (C1) go too. Unpairing the
  Android app already wipes the WebView's HTTP cache, service worker and Cache Storage
  (`MainActivity.forget`, `WebStorageCompat.deleteBrowsingData`), so the app shell needs no change.
  Deleting an attachment, a kept file, a video or a chat drops its entries on that device;
  another device keeps its copy until it is opened and 404s, or evicted. Settings shows what is used
  and has *Clear this device's cache*.

**Long chats.** The transcript route gains `?after=<turn seq>` and returns only turns after it,
plus any earlier turn that changed (a streamed turn finishing, a label). The PWA keeps each chat's
last transcript in IndexedDB, draws it at once on open, and fetches only what is new. Transcripts
share the same byte budget and the same least-recently-opened rule, and clear on sign-out the same
way.

## 3. Waves

- **C1 — headers. Built.** `api/blob_cache.py` `blob_file`: the blob's sha as the ETag, a 304 with
  no body when the phone already has it, nosniff. `private, max-age=1y, immutable` where an id
  names its bytes forever (chat attachments, kept files, a music track's audio);
  `private, no-cache` where they can change under the same id (a music cover, stems, a video's
  stream and poster, a narration line), so the phone keeps its copy and the check costs no body.
- **C2 — small versions. Built.** `api/small_versions.py`, `storage.FsDerivedStore`,
  `media.first_frame`, the three `/small/{w}` routes, and the PWA's chat card, dock, Kept shelf,
  linked-work list and TV previews switched to them; full files only on open.
- **C3 — the media cache.** The worker route, the byte-limited index, eviction, the Range slice,
  sign-out and delete clearing. Tests: a fake Cache Storage and IndexedDB, eviction order, the
  limit, never caching an error.
- **C4 — Settings → *This device*.** Used / limit, the limit picker, *Clear*. Three mocks first
  (`PROCESS.md`).
- **C5 — long chats.** `?after=` on the transcript route, the IndexedDB copy, the open-then-refresh
  path.

## 4. Open questions for the owner

1. ~~The default limit~~ — 2 GB per device, changeable in Settings (2026-12-23).
2. ~~Private domains~~ — health, finance and location files are cached like everything else;
   sign-out and unpairing wipe them with the rest (owner, 2026-12-23).
