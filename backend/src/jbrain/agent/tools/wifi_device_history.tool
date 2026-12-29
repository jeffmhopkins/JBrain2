---
name: wifi_device_history
version: 1
permission: read
domains: [location]
params:
  type: object
  properties:
    device:
      type: string
      description: The watched device, by its name or part of it (e.g. "Pixel", "living room TV"). Optional when only one device is watched.
    hours:
      type: number
      description: How far back to look, in hours (default 24, max 744 ≈ 31 days).
    from:
      type: string
      description: ISO date (YYYY-MM-DD), the first local day to read. With from or to, the window is those whole days (up to 31) instead of `hours`.
    to:
      type: string
      description: ISO date (YYYY-MM-DD), the last local day to read. Optional; defaults to today. With `to` alone, the window is that one day.
  required: []
---
One watched home Wi-Fi device's log over a window: its share of the window online, each
coming and going (back on the Wi-Fi, and left: when it was last seen and when the box
noticed, a wait later), and its stretches online, newest first, in the owner's time zone.
OWNER-ONLY: location data, and a chat without the location domain is refused. A name that
fits no watched device, or several, is answered with the watched names: ask the owner which.
A window never starts later than now. While the watch is paused (location sharing off) or failing, the log stops at the last check
that looked. Read only, and only devices the owner chose to watch.
