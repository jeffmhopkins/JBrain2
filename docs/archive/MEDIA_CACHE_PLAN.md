# Keep images, artifacts and long chats on the phone, inside a size limit

> **Status:** Shipped 2026-12 · no migrations · C1 #2633, C2 #2640, C3 #2661, C4 and C5 in one PR after them; 2 GB per device by default, changeable in Settings → Devices → *This device* (owner, 2026-12-23); health, finance and location files are cached like the rest (owner, 2026-12-23)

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

- **What goes in.** Only responses whose URL names one set of bytes forever (C1's `immutable`
  routes): generated images and their sources, chat attachments, kept files, a music track's
  audio, and every small version and frame thumb. A `200` only, never a `404`/`206`/error, and
  never a response marked `no-store`. A cover, stems, a video's stream and poster can change
  under their id, so they stay with the HTTP cache and its 304s.
- **The limit.** Owner-set in Settings → *This device*, 2 GB by default. The worker also
  never uses more than half of what `navigator.storage.estimate()` says the origin may hold, so a
  nearly full phone gets a smaller cache rather than an eviction storm.
- **What is cleared first.** Least recently *opened*, not least recently cached: a photo looked at
  yesterday outlives a video fetched once a month ago. Small versions sit in their own cache
  (`jbrain-small-v1`) and are cleared only after every full file is gone: they cost almost
  nothing and are what every list and chat shows. Over the limit, the worker drops the oldest until it is back
  under 90%, so it is not trimming on every save.
- **Big files.** A single file over 100 MB is not kept (a long video): one would push out hundreds
  of photos. A player asks by Range: a ranged fetch is never kept (it is a part, not the file), but
  once the whole file is held (a waveform reads it whole) the worker answers the range from it.
  So a track or clip only ever played in a player is not kept: Chrome's players always ask by
  range. A file past a tenth of the budget is never kept either.
- **Fresh opens.** A hit is answered from the phone with no network round trip. A miss fetches,
  shows, and stores in the background.
- **Clearing.** Signing out of the PWA deletes `jbrain-media-v1`, `jbrain-small-v1` and the index
  (`mediaCacheClient.ts`, from the page: Cache Storage and IndexedDB are shared with the worker),
  and the sign-out reply sends `Clear-Site-Data: "cache"` so the HTTP cache's year-long copies
  (C1) go too. Health, finance and location files are cached like the rest (owner, 2026-12-23):
  sign-out and unpairing wipe them with everything else. Unpairing the
  Android app already wipes the WebView's HTTP cache, service worker and Cache Storage
  (`MainActivity.forget`, `WebStorageCompat.deleteBrowsingData`), so the app shell needs no change.
  Deleting a kept file, a generated image or a track drops its entries on that device;
  another device is answered from its copy and never asks the box, so it keeps it until it is
  cleared to make room or that device signs out. Settings shows what is used
  and has *Clear this device's cache*.

**Long chats.** The phone keeps its last copy of each chat it opened (IndexedDB,
`agent/transcriptCache.ts`: the 40 most recently opened, 50 MB at most, one chat past half that is
never kept) and draws it the moment the chat opens; the box's answer replaces it a moment later.
That answer is tagged by a hash of itself, so when nothing changed it is an empty 304 and the
browser hands back its own copy: a long chat costs one round trip, not the whole transcript. (An
`?after=` delta was the first idea; a tag needs no notion of which earlier turn changed, and a
settled turn or a label rewrites earlier ones.) Deleting a chat drops its copy; sign-out and any
401 clear every copy with the media cache.

## 3. Waves

- **C1 — headers. Built.** `api/blob_cache.py` `blob_file`: the blob's sha as the ETag, a 304 with
  no body when the phone already has it, nosniff. `private, max-age=1y, immutable` where an id
  names its bytes forever (chat attachments, kept files, a music track's audio);
  `private, no-cache` where they can change under the same id (a music cover, stems, a video's
  stream and poster, a narration line), so the phone keeps its copy and the check costs no body.
- **C2 — small versions. Built.** `api/small_versions.py`, `storage.FsDerivedStore`,
  `media.first_frame`, the three `/small/{w}` routes, and the PWA's chat card, dock, Kept shelf,
  linked-work list and TV previews switched to them; full files only on open.
- **C3 — the media cache. Built.** Hardened from its review: nothing in the worker can throw at
  load (a throw inside Workbox's `importScripts` installs a worker with no precache, so the build
  checks every imported script exists); a broken cache falls through to the box; a save still in
  flight at sign-out keeps nothing (a clear generation), the cache is cleared again after the
  sign-out reply and on any 401, and a different principal on the browser starts it empty; a
  JShare `/s/` page on the same origin is never answered from it; stored copies carry only
  honest headers. `src/sw/mediaCache.ts` (routes, the byte-limited IndexedDB
  index, trimming, range answers, forget and clear) and `src/sw/worker.ts`, built by
  `vite.sw.config.ts` into `media-cache-sw.js` and loaded by Workbox's `importScripts`; sign-out
  and delete clearing from the page; `Clear-Site-Data` on sign-out. Checked in Chromium: the
  second open of a tile is answered by the worker with no request to the box.
- **C4 — Settings → *This device*. Built.** The owner picked mock A of three
  (`../mocks/media-cache-settings/`, 2026-12-23): one card at the top of Settings → Devices with
  the bytes kept against the limit, the limit as a segmented row (500 MB to 10 GB, applied and
  trimmed at once), and *Clear this device* behind a confirm sheet
  (`src/screens/ThisDeviceCard.tsx`, `deviceStorage` / `setDeviceLimit` / `clearDevice` in
  `src/mediaCacheClient.ts`). It says so when the browser allows less than the pick.
- **C5 — long chats. Built.** The transcript route's tag and 304 (`api/sessions.py`), the saved
  copy and its bounds, the open-from-copy path in `useFullBrain`, delete and sign-out clearing.
  The copy is kept as the reply's own text under the signed-in principal's id, so a different
  one never reads it; an unchanged answer writes nothing and draws nothing twice. A send while
  the chat still shows the copy waits up to 3 s for the box, and otherwise stays in the box with
  a reason rather than building on a copy that may be turns behind. A chat the box answers 404
  or 403 for drops its copy. The browser's own HTTP cache answers the 304 (the page always sees
  a body).

## 4. Open questions for the owner

1. ~~The default limit~~ — 2 GB per device, changeable in Settings (2026-12-23).
2. ~~Private domains~~ — health, finance and location files are cached like everything else;
   sign-out and unpairing wipe them with the rest (owner, 2026-12-23).
