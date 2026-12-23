# Camera screens: where the LAN cameras live in the PWA

> **Status:** Decided: A, Camera wall (owner, 2026-12-22; two cameras, always) · **Last verified:** 2026-12-22

Mocks for W3 of `../../plans/LAN_CAMERAS_PLAN.md`: seeing, aiming and casting the cameras, and
what jerv looked at. `gen_images.py` draws the placeholder stills (no real photos), `gen.py` builds
the pages over `tokens.css` (lifted from `frontend/src/styles/tokens.css`) and `cameras.css`, and
`node render.js` renders each page to a 2x PNG.

| File | Direction |
|---|---|
| `a-camera-wall.html` | **A · Camera wall. Picked.** A Cameras launcher tile opening on every camera's still, Aim in a sheet, an Activity tab. |
| `live-cast.html` | **Live cast (W3d). Approved 2026-12-22.** Cast opens on Live, a LIVE ON TV card with +5 min and Stop, jerv casting a camera on its card, and the door-visit switch (W3e). |
| `b-viewfinder.html` | **B · Viewfinder.** One camera full width, tap-to-aim on the picture or a range strip, history drawer, landscape live view. Was recommended; not picked. |
| `c-folded-in.html` | **C · Folded in.** No new screen: the chat card is the remote; Settings and Cast gain camera bits. |
| `overview.html` | The first screen of each, side by side. |

## Motion alerts and zones

Built to fit direction B; approved by the owner and built fitted to A, the wall (B's ⋯ menu is a ⋯ on each camera card, its history drawer is Activity; `../../plans/LAN_CAMERAS_PLAN.md` W3c). `motion_images.py` adds stills with a person, a box, a car, a cat and the
dog over `gen_images.py`'s panoramas; `gen_motion.py` builds the pages over `motion.css` (reusing
`gen.py`'s helpers); `node render-motion.js` renders them. Research behind it:
`motion-research.md`.

| File | Screens |
|---|---|
| `motion-zones.html` | Drawing a watch zone and an ignore box, a zone's rules, and the camera aimed off its watch view. |
| `motion-alert.html` | The lock-screen alert, the event it opens, "ignore things like this", and the Camera alerts chat. |
| `motion-events.html` | The Events tab in the history drawer, and dropped motion opened up. |
| `motion-settings.html` | One camera's detection settings, top and scrolled. |
| `motion-overview.html` | The pipeline and the key screens side by side. |
