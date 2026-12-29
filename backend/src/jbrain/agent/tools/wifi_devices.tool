---
name: wifi_devices
version: 1
permission: read
domains: [location]
params:
  type: object
  properties: {}
---
The devices the owner watches on the home Wi-Fi, now: each one's state (online, offline, not
seen yet, or not checked), since when, when it was last seen, and its share of the last 24 h
and 7 days online, plus whether the watch itself is ok, failing or paused. OWNER-ONLY:
whether the household is home is location data, and a chat without the location domain is
refused. While location sharing is off or paused, nobody's state now is told: the watch
isn't checking, and the shares stop at the last check that looked. Read only: it never looks
at the network itself, names only the devices the owner chose to watch, and can't add,
change or remove one (the owner does that on the Home network screen). For one device's
stretches and comings and goings over a window, use wifi_device_history.
