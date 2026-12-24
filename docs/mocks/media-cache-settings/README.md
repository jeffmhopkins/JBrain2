# Phone storage settings: GUI gate

> **Status:** Living · **Last verified:** 2026-12-24 — the owner picked A (2026-12-23); built as `frontend/src/screens/ThisDeviceCard.tsx`, since 2026-12-24 the Storage line of Device settings → This phone (`frontend/src/screens/StorageLine.tsx`)

The mocks for `docs/archive/MEDIA_CACHE_PLAN.md` C4: how Settings shows what this phone keeps of
what was opened, the limit, and Clear.

- **A, chosen** (`a-one-card.html`): one *This device* card at the top of Settings → Devices. The
  bytes kept against the limit with one bar, *Keep up to* as a segmented row (500 MB, 1, 2, 5,
  10 GB), and *Clear this device* behind a confirm sheet that says nothing is lost.
- B (`b-storage-page.html`): a Storage tile with its own page, split by small versions, full files
  and chats, each clearable on its own. Not chosen.
- C (`c-phone-row-sheet.html`): one line on this phone's row in *Your phones*, opening a sheet.
  Not chosen.
