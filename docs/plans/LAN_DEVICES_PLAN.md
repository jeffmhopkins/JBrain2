# Home network devices — watch chosen devices come and go on the Wi-Fi

> **Status:** In progress · **Last verified:** 2026-12-29 · **Waves:** L1✅ L2a🟡 L2b✅ L3✅ L4🟡 L5🟡 L6🟡 L7🟡 L8🟡

The owner, 2026-12-29: "set up a way to monitor specific devices on my home network … so
if something goes offline or when something goes back online", first with their own phone
("I can turn the Wi-Fi on and off and make sure everything works"), then a phone on the
edge of the Wi-Fi ("log it over time … how much uptime she has on the network while
home").

## What the box can see, and what it can't

- **The router can't help.** The house runs Spectrum's SAX2V1R with mesh extenders. It has
  no local admin page or API: its device list (with IP and MAC) is in the My Spectrum app
  only, with no signal strength. So the box must find devices by itself.
- **The home DNS sees nobody yet.** AdGuard answered zero lookups on 2026-12-29: the
  router does not hand out the box as DNS (`../runbooks/HOME_DNS.md`), so it cannot name
  devices by their lookups either.
- **Only the host's network namespace sees the LAN.** A container on a docker bridge sees
  its own bridge. A device is found where the kernel keeps its table of who answers on
  the LAN, which only a host-networked container can read.
- **Phones keep one private Wi-Fi address per network** (Android's default, iPhone's
  "Fixed"), so a MAC names a phone on this network. A phone's Bluetooth address rotates
  about every 15 minutes, so Bluetooth is not part of this plan; nothing here tries to
  follow an address that rotates.

## The design

**`lanwatch`, a sidecar on the host network** (`deploy/lanwatch`), kept small and alone
because it is the one container whose job is to look at the LAN: our own stdlib code, no
capability once it is serving (L5's listener child holds one socket, below), read-only, no
data, its port on the docker bridge gateway only with its own
token (`lanwatch.token`, in a volume holding nothing else). A check nudges every address
on the LAN's subnet with an empty UDP datagram, which makes the kernel ARP for it (a
sleeping phone's Wi-Fi chip still answers ARP, where it ignores a ping), waits ~10 s for
the kernel's probes to finish, and reads the neighbor table over netlink. Only an entry the
kernel just confirmed (`reachable`) counts. It answers only for the MACs asked about;
every other device is a count. Matching by MAC survives a new DHCP lease.

**What a gap means.** A phone on the edge of the Wi-Fi and a phone in deep sleep can both
miss a check. Each watched device has its own wait before it counts as offline (a phone a
few minutes, an always-on device one), so a missed check or two is not a departure. The
other way round, a device that just left still reads `reachable` for the kernel's 15-45 s
until its entry ages, so "offline" always lags by at least that plus the wait. Only
an access point the owner controls could tell weak signal from sleep for sure; that is out
of scope until the owner has one.

**Privacy.** Only devices the owner deliberately adds are checked or kept. The watch's checks
let nothing about any other device leave the sidecar. The one exception is *On the network
now* (L3), which the owner opens by hand to pick a device: it lists who answered, shown once,
and the box keeps no list of it; its reverse lookups go through the home DNS, so they may show
in AdGuard's query log. It and the debug presence check are refused while location sharing is
off.

**Privacy and threat model of the listener (L5).** The sidecar holds CAP_NET_RAW at start-up.
In the host's network namespace, that capability lets a process open a packet socket and
read every frame on every interface (anyone's web, DNS and mail traffic that crosses the
box's link), and send forged frames. The code limits it like this, and no further:

- **The capability is held for milliseconds.** Docker gives a non-root user no capability
  (it sets no ambient capabilities, and with `no-new-privileges` the kernel ignores a file
  capability), so the container starts as root with exactly `NET_RAW`, `SETUID` and
  `SETGID` (no `DAC_OVERRIDE`: that root can't read the token; `test_lanwatch_hear.py`
  pins the grant). `server.py` opens one packet socket, attaches the filter and locks it,
  and forks. Each side then gives up root for good, which clears every capability, and
  refuses to go on if it didn't (`drop_privileges`: no permitted, effective or ambient
  capability, every real, effective and saved uid and gid the new one, no groups).
- **The server answering requests holds no raw socket.** It closes its copy before it
  drops to uid 1000 (the api's, for the token), and hears the listener only over a
  socketpair, checking each message again (a MAC, an address, a kind it knows). An exploit
  of it gets uid 1000 with nothing on the LAN it didn't already have.
- **The listener child is uid 1001 with one socket.** It can't open a raw socket, read the
  token (0600, uid 1000), or signal or trace the server (another uid; `drop_privileges`
  refuses to go on if the child's uid is the server's, if any id is 0, or if any
  capability is left, whoever the process started as). Its filter is locked
  (`SO_LOCK_FILTER`), so it can't widen what the socket passes. What it can still do: send
  frames on the LAN with that socket, open ordinary (unprivileged) sockets like any uid
  can, and set unprivileged options on the packet socket (its buffer, its timeout), none
  of which changes what the locked filter passes. It takes no input from the network but
  the frames the filter passes, and parses those with short, bounded code (fixed offsets,
  length-checked, a frame that won't parse skipped).
- **A listener that stops stays stopped until the container restarts.** Opening its socket
  needs the root the process gave up, so it can't be started again in place. `/seen` then
  answers 503 and the watch is on its 2 s probes; `/healthz` stays 200 (the probes work)
  and says `"listener": "deaf"`, and the container's health log says so on Ops →
  Services. Restarting `lanwatch` there (*Restart lanwatch*) brings it back.
- **The kernel filters before any process sees anything.** The filter (`hear.BPF_PROGRAM`,
  tested byte for byte) passes only ARP and unfragmented IPv4 UDP to port 67 (DHCP
  requests). Web, DNS and everything else a device says never reaches the listener. The
  socket is bound to every interface under it, and a frame counts only if it came in on
  the LAN interface as it is now (looked up again every minute), so the docker bridges'
  own ARP never counts.
- **Only a device's own frame counts.** An ARP frame counts only if its Ethernet source is
  the sender it names, a DHCP request only if its Ethernet source is its client (unless a
  relay sent it on). An access point answering ARP for a dozing client (proxy ARP) does it
  from its own MAC, which is not the client arriving. An address off the LAN's subnet (a
  phone asking for its last network's address) is dropped; the sighting still counts.
- **Only watched MACs are kept.** A sighting of a MAC the backend hasn't registered is
  dropped, unlogged. The backend registers only its offline devices, and the debug twin
  only a MAC the owner watches; at most 256 are registered at once. For a registered MAC
  only its latest sighting (MAC, address, the frame's kind, when) is kept, in memory, and
  dropped a minute after the backend stops renewing it (location sharing off, the api
  down). Nothing is written or logged.
- **What it can't stop.** Anyone on the LAN can send ARP or DHCP from a watched phone's MAC,
  Ethernet source included, and the box would record that phone as home. That is equally
  true of the probes, which trust an ARP answer from that MAC, so it is no new weakness; the
  watch was never an authentication.

## Waves

- **L1 — the proof (✅).** The sidecar and `POST /api/debug/lan/presence`, so a session
  with the debug token can confirm on the real box that it sees the owner's phone, before
  anything is built on it.
- **L2a — watched devices, history and a push (🟡).** `app.lan_devices` (name, MAC, last
  address, its own wait before offline, a push switch (two since L6), its state) and `app.lan_device_spans`
  (one row per stretch online), both behind the location firewall with an isolation test.
  The api starts a check every 30 s (`jbrain.lanwatch.watch`): each device's last address
  only (unicast), and a subnet sweep only for one that was online and missed it, or was
  never checked; a device already offline is swept for every 5 minutes, so a phone away
  all day doesn't broadcast across the house twice a minute. A check the sidecar couldn't
  run changes nothing, and nothing is checked while the owner's location sharing is off.
  A wait before offline is at least 60 s (two checks). A
  device whose switch is on pushes when it leaves ("Last seen at …, the box noticed at …")
  and when it comes back. Debug routes add, change, remove and read devices, so the first
  test (the owner's phone, Wi-Fi off and on) needs no screen.
- **L2b — task triggers (✅).** `schedule_kind = "on_device"` (migration 0424,
  `tasks/device_trigger.py`): a task names a watched device (`device_id`, set to NULL when
  the device is removed, which leaves the task but never fires it) and `offline` or `online`.
  The tasks tick reads the device's history by the task's own cursor (`device_seen_at`): a
  stretch opened past it is "online", one closed past it is "offline", so a change made
  while the api restarted is still read after. The LAN watch wakes the tick when it records a
  change, so the run starts within seconds. It runs when the box noticed the change under 15
  minutes ago, for "offline" only when that was within 3 minutes past the device's own wait
  of when it was last seen (a box back from an outage closes a stretch hours late), and only
  when the task may follow location, as a place task: a Jerv task's *My location
  history*, a Brain task's location scope; the API refuses it otherwise, and refuses a device
  that isn't watched (a task whose device was removed stays editable and never fires).
  There is no cooldown: the cursor reads each change once, the device's own wait rides out a
  flaky phone, and the owner's test is the Wi-Fi off and on a few times, each of which should
  run. Arming, re-aiming or re-enabling one starts its cursor then. The run
  is told the device, which way, and when the box noticed and last saw it, on the task's
  clock. The Tasks list heads one "When a device goes offline" / "comes back online"; the
  editor for it is L3's.
- **L3 — the screens (✅).** The owner chose direction C, timeline lanes (2026-12-29); binding
  mock `../mocks/lan-devices/c-timeline-lanes.html`, settled rules in
  `../reference/DESIGN.md` "Home network — watched devices". Built at the top of the Home
  network screen (`frontend/src/screens/LanDevices.tsx`): every watched device a lane on one
  24 h / 7 day axis with a now line and each one's state and share, then the comings and
  goings; a device's page with its week as day lanes, the picked day's stretches, its wait
  before offline (1-15 min), its push switch, rename, the tasks that use it, and a two-tap Stop
  watching that deletes its history (a task that named it stays, and never runs until given
  another device). Adding one is a sheet: *On the network now*, a sweep shown once (the box
  keeps no list of it, though its reverse lookups go through the home DNS and may show in
  AdGuard's query log; refused while location sharing is off), or a typed MAC. The task editor's Device kind (`frontend/src/tasks/DeviceTrigger.tsx`,
  Jerv or Curator only) reads as a sentence and counts how often it would have run over the
  device's past week. The owner's routes are `/api/lan-devices` (`api/lan_devices.py`: list
  with state, the last day's and week's time online and the range's stretches; add, change,
  remove; a device's stretches since a time; and `POST /discover`, the one route that names
  devices nobody chose, behind the sidecar's new `/discover`, with a debug twin
  `POST /api/debug/lan/discover`). The sidecar runs one check at a time, and a check that meets
  another waits its turn (up to 25 s) instead of failing; a watch round that still finds it
  busy is skipped, not counted as failed. The watch reports how each round went, so the screen
  says when the box can't look (or the report has gone stale) or location sharing is off, grays
  the lanes from the last good check, and leaves that gap out of the shares.
- **L4 — back within seconds, live screens, pinch and pan (🟡).** The owner's first test on the
  real box (2026-12-29) had the offline push 2 min 10 s after last seen, as designed, and the
  online push about 30 s after the Wi-Fi came back; they asked for it "within a couple
  seconds of a device coming back online". A fast lane (`watch.run_fast_loop`) looks every
  2 s at the devices that are offline, at their last address only, with no sweep and a
  1.5 s settle (the sidecar's `/presence` takes `settle`, held to 0.5-10 s, and `wait:
  false`, which is a 429 at once rather than queued, and gives way to any request waiting
  its turn, so the 30 s round and the owner's discover are never starved). A device that
  answers goes through the round's own `_apply`, push and task wake. The round and the
  fast lane share one lock and each re-reads the devices under it, so a return is applied
  once; the round lets the lock go between its unicast and its sweep, so the fast lane is
  never blind for a whole round, and its ticks start 2 s apart however long a look takes.
  A return is typically pushed 2-4 s after the device rejoins (longer when the kernel still
  holds a stale entry for its address, which it waits ~5 s to re-probe). A fast tick that
  finds the lock or the sidecar busy is skipped, never reported, and the lane rests while
  location sharing is off like the round. Each device away costs the house's Wi-Fi about
  one ARP broadcast a second while it is away (the kernel asking for its last address).
  Going offline stays slow on purpose (a dozing phone misses checks). A device back on a new
  address is still found by the 5-minute sweep, which stays slow: a /24 sweep is ~250
  broadcasts, and a phone's address on the house's network rarely changes. A round skipped busy keeps an "ok"
  watch fresh, so the screen's 150 s staleness rule never fires during a long discover. The
  screens re-read every 5 s while visible and at once on `visibilitychange` or focus: the
  owner's page still said *Offline since 9:28 AM* and the overview *Missed a check* after
  the online push, which is a hidden PWA's frozen 30 s timer showing the read it made
  while the Wi-Fi was off. Both graphs pinch and pan (DESIGN.md "Home network — watched
  devices"), and the device page's cards no longer shrink to fit the screen.
- **L5 — push to the screens, and hearing a device arrive (🟡).** The owner: "instead of
  doing fast polling every two seconds … do this via push, at least for the pushing out to
  the UI aspect", and "when a network device goes online, it starts broadcasting a bunch of
  stuff … that should just be scriptable". *Push to the screens:* `GET
  /api/lan-devices/events` (owner only) streams each applied change, from any path, and each
  change of the watch's status (`lanwatch/events.py`: in process, a queue of 16 per screen,
  a screen that falls behind is dropped and reconnects, a heartbeat every 25 s for Caddy and
  the tunnel). The screens hold it open while visible, re-read on each event, read once a
  minute behind it, and fall back to the 5 s poll while it is down (reopened on a backoff
  from 1 s to a minute). *Hearing a device arrive:* the sidecar's listener (`hear.py`,
  threat model above) hears a watched device's DHCP DISCOVER or REQUEST and its ARP
  (gratuitous, probe, or a request for the gateway). `POST /seen {macs, since, timeout}` is a
  long poll of up to 25 s that answers as soon as one is heard, outside the one-check lock,
  and registers the MACs asked about. The api long-polls it for the offline devices
  (`watch.run_seen_loop`) and applies a fresh sighting directly, through the same `_apply`
  under the shared lock, with the devices read again there. No confirming probe: a frame
  the device itself put on the house's network (its own Ethernet source, above) is the
  device present a second or so after it joined, which a probe would only confirm later
  and in the sidecar's queue behind the round. A sighting from before the box decided the
  device was offline is never news, and a device newly offline asks from the start (the
  cursor counts every device's sightings). Location sharing off, it asks nothing and
  applies nothing. The 2 s fast lane stays as the backup, and backs off to every 15 s only
  while the listener has delivered a sighting in the last day and reports hearing some
  frame in the last 10 minutes (each `/seen` answer carries `{frames_seen,
  last_frame_ago_s}`; a mesh access point may not pass a phone's broadcasts on, to be
  checked on the real box with `POST /api/debug/lan/seen`). Without CAP_NET_RAW, or with
  the listener process gone, `/seen` is a 503 and the api asks again a minute later, on
  the 2 s fast lane meanwhile. The screens' stream ends after 30 minutes and reopens, and at
  most 16 are open at once (then a 429); a burst of events is one re-read (250 ms), and the
  reopening backoff resets only after a stream has stayed up 30 s.
- **L6 — a push switch each way (🟡).** The owner, having tried it ("It's working"): "I want
  options for push on off and on network separate." A device's one `notify` becomes
  `notify_offline` (*Left the Wi-Fi*) and `notify_online` (*Back on the Wi-Fi*), each copied
  from `notify` by the migration, so every device pushes as it did until the owner changes
  one. `watch.announce` pushes a change only when its own direction's switch is on; the
  screen's event stream and the history are kept either way. New devices start with both on
  (the add sheet shows both switches, on). The owner and debug routes take and return the
  two switches; a POST or PATCH that sends only the old `notify` (an older PWA still
  cached) sets both, and a named switch wins over it.
- **L7 — the Brain chat reads the watch (🟡).** The owner: "Brain conversations should be able
  to query the Wi-Fi devices status and logs." Two read-only tools (`agent/lantools.py`):
  `wifi_devices`, every watched device's state now (online, offline, not seen yet, or not
  checked), since when, last seen, its 24 h and 7 day shares, and whether the watch is ok,
  failing or paused; and `wifi_device_history`, one device picked by name (exact, then whole
  words, so "Pixel 8" never finds "Pi"; a near spelling is only offered as "Did you mean", never
  picked, and several or none answers with the watched names) over hours or local
  days, up to 31: its share, its comings and goings and its stretches online, in the owner's time
  zone. They read the stored rows only, never the sidecar: no sweep, no device nobody chose, no
  write. Location data, so the location tools' owner gate holds them: a chat without `location`,
  a device key or a guest is refused before any read. Brain (the curator) holds them by scope;
  Jerv doesn't, as it doesn't hold `home_status` (its pass covers the owner's own device). While
  sharing is off or paused, or the watch can't look, the present is hidden and the past kept,
  with the screen's rules (75 s for a missed check, 150 s for a stale report, the first check not
  a return, the shares ending at the last check that looked; with no report from the watch at
  all, nobody's state now is known and an open stretch ends where it was last seen). A past
  window reads only to its own end (`SqlLanDevices.spans(until=)`), and never starts after now. Text only, like `home_status`.
- **L8 — downtime in hours (🟡).** The owner: "Wi-Fi devices should also show the amount of
  downtime in hours too." Frontend only. Beside each share the screens now show the watched
  time the device wasn't online: on the overview lanes (*· 43% · 2h 35m off*), under each day's
  share in *Each day* (a dash for a day it wasn't watched), and in full in the picked day's
  header (*1 h 58 min online · 2 h 35 min offline*), whose list interleaves each gap of a minute
  or more as an *offline* row. Time before the device was added, and time the box couldn't look
  (the gray), is neither, as the shares already count it: one function (`lanTime.watchedTime`,
  with `gaps` for the rows) gives the share and the downtime both.
