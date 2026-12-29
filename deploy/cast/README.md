# cast — the house's Chromecast TVs

> **Status:** Living · **Last verified:** 2026-12-29

The `cast` sidecar is the first build of jpanel Cast (`docs/mocks/jpanel-cast/README.md`): a
spike that answers what each real TV reports before any notice is cast to one. It finds every
Cast device on the LAN by mDNS, holds a connection to each, and logs every status change, so
the owner can switch TVs between states and the timeline is read back afterwards. It casts two
things, and only to a TV that is idle or off: the spike's test card, and a notice's own frame,
which the api posts here as a PNG or a JPEG (`POST /tvs/<id>/cast`, plan K1,
`docs/plans/JPANEL_CAST_PLAN.md`). A notice with sound or motion comes as an MP4 instead
(`POST /tvs/<id>/play`, the clip itself as the body, K3): it is written to disk as it arrives
and served under a one-time `/media/<nonce>.mp4` with byte ranges, for as long as it plays.
A camera's live picture is relayed rather than stored (`POST /tvs/<id>/live`, the stream's
name alone, `docs/plans/LAN_CAMERAS_PLAN.md` W3d): the camera restream's HLS (go2rtc, on the
host's loopback, Basic auth from `camaudio_secrets`) is offered under a one-time
`/live/<nonce>/` and relayed segment by segment while the cast lasts.
A YouTube video is the one cast the box does not serve (`POST /tvs/<id>/youtube`, the video's
id alone): the TV's own YouTube app plays it, live streams included, launched through
PyChromecast's `YouTubeController` and YouTube's lounge API, so this sidecar reaches youtube.com.
Each is quit when its time is up, or on `POST /tvs/<id>/stop`, but only while it is still ours
on the screen. A cast opens its app (the Default Media Receiver, or YouTube) and waits up to
10 s for it to say it speaks what the cast needs before sending anything. Measured
2026-12-22 on the Parents set waking from off, each app was first reported up with only the
Cast framework's namespaces. The load sent at once failed, and the TV closed the app half a
second after it opened: the first cast failed and the second, to a warm app, worked. The TV
can also close the app with nothing sent to it yet (measured 2026-12-25 on the same set, lit
at its home screen: YouTube up, then the screen dark and back at home 2 s later), so an app the
box saw open that closes while it waits, with nothing else opened in its place, is launched
once more. The same set also closed a clip that had loaded and played for a second
(2026-12-25 19:31), so a cast answers only once its own media has stayed up 4 s: one the TV
closes first is sent again once, and the answer says `on_tv` (`playing`, `loading` when
nothing showed within 15 s, or `closed` when the TV closed the retry too, which the api
reports as a failure). Jerv says a cast is up only on `playing`. A launch can also be slow to answer: on 2026-12-29 the same set, lit but reading standby, opened the receiver 30 s after the launch, past its 20 s, and the box closed it when it came up empty, so the briefing cast needed a second press. A launch that times out is now waited on 30 s more (`LAUNCH_LATE_S`) without being asked for again, and nothing is sent until the app is up, so a slow start never plays twice. The api turns a launch the TV never finished into "the TV didn't open its player in time" and any other raised error into "the TV couldn't play it" (`jbrain.cast.screens`), never the exception's own text. The TV shows "JBrain" as who is casting YouTube (casttube's own name for itself was "Python").
Every cast also first asks the TV for its status and waits up to 3 s for the answer.
A TV left sitting on can hold a connection that is dead without either end knowing yet. A cast
sent into it used to be lost with no error, and the second try, after the reconnect, worked.
So a TV that doesn't answer is reconnected and waited on for up to 12 s, outside the TV's
lock so a take-down never queues behind it. Only then does the gate read it, and it is
refused as `unknown` if it never comes back. A TV whose connection has been down for over a
minute is not waited on, so a notice to every TV never stalls on one that is unplugged. A frame or clip that
never loaded is sent again once, 12 s in. That covers a cast that woke a set from off and
lost its connection as the receiver opened (measured 2026-12-22), and one that was lost
before any receiver opened while the TV still reads free. A cast the TV was ever seen to open
(then dismissed), one taken down, or one whose idle TV has since been turned off is never
resent. A receiver our cast left open
with nothing in it is closed at the end, rather than left reading busy. An update (`"replace": true` on `/cast`, `replace=1` on `/play`) is
let past the busy gate only while the screen still shows our own cast, and takes its place.
The TV's own volume is read and set over Cast (`POST /tvs/<id>/volume`, the cast's id and a
level 0..1, or no level to read it), only while that cast is still the one on its screen. The
volume is the set's, whatever app plays, so this reaches a YouTube video in the TV's own app
too, and the same rule as a quit keeps it from ever moving under somebody else's show. A set
that reports its volume `fixed` is refused, and setting a level above zero also unmutes.
A remote works that cast's player under the same rule (`POST /tvs/<id>/control`, the cast's
id and an `op`: play, pause, seek to `seconds`, jump by `seconds`, mute, unmute). A seek stops
5 s short of the end, since a video that ends is quit by the box's own watch. The reading
carries where the player is, how long it runs and whether it can pause and seek.
A YouTube video can loop: `"loop": true` on the cast, or the `loop` and `unloop` ops on one
already up (a live stream is refused). Its watch then looks every 3 s instead of every 30 s,
seeks it back to the start a second short of its end, so YouTube's end screen and autoplay never
show, and hands it to the app again if it ends anyway. It loops until it is stopped, somebody
else takes the TV, or its ceiling (12 h at most); the reading's `looping` says whether it is set.
A clip can loop too: `loop=1` on `/play` keeps its file on offer for up to 12 h, and the same
watch starts it over (the `loop` and `unloop` ops work on it; a clip not cast to loop can't be
looped later, since its file is gone when it ends).
A live stream (the receiver says `LIVE`; its place is past YouTube's 12 h upload cap or well
past its own duration; or, in the YouTube app, its first place sits exactly an hour short of
its duration) also carries `live`, `live_end` (where live is now) and `live_start` (how far
the remote offers to rewind: an hour back in the YouTube app, none for a camera, whose HLS
keeps seconds), and a seek on it stops at live instead. Its duration is no end: measured
2026-12-25 on the Big TV, the YouTube app reported a 24/7 stream's duration fixed at load, an
hour past where it started, and never moved it. So the box pins live where the stream was
first seen (YouTube starts a live cast at live) and runs it on at real time. A sidecar restart
mid-stream re-pins at the current place, so a stream that was behind reads live until a seek.
`GET /tvs` says, for each TV, which of our casts it shows now (`on_screen`: the cast id,
`"unknown"` while the TV can't be read, or null), so the api can tell the floating cast
button when the remote took one off. A cast still loading counts as up for 47 s, and
standby is never read for it: the house's Philips sets report standby while lit. A sidecar
restart forgets every cast, so for a TV found after a cast went up the api reads the TV
itself: another app, or nothing playing, ends the cast; something playing in YouTube or the
receiver reads `lost` (it may be ours, but nothing can take it down or turn it down, so the
floating button offers Dismiss).

| File | What it is |
| --- | --- |
| `gate.py` | The owner's rule as a pure function (`idle` / `standby` cast; `busy` / `unknown` never), and the per-TV timeline. |
| `frame.py` | The 1920×1080 test card, drawn with the stdlib. |
| `tvs.py` | The only module that imports PyChromecast: discovery, connections, readings, the test cast, a notice's cast, a YouTube video in the TV's app, and its stop. |
| `media.py` | A clip on disk by nonce, its upload written in chunks (the container has 128 MB), and the byte ranges the TV's player asks for. |
| `live.py` | A camera's live HLS on offer by nonce, the go2rtc leaves it relays, and the relay itself (capped, no proxy, no redirects). |
| `server.py` | The HTTP surface, bearer-gated except `/healthz` and the one-time `/frame/<nonce>.png`, `/media/<nonce>.mp4` and `/live/<nonce>/…` (at most 3 reads at once per nonce, 8 in all). |

**Host network**, like `minecraft`: mDNS never reaches a bridge network, and a TV fetches the
card from the box's own LAN address. The control port (`CAST_PORT`, default 19190) is therefore
on the LAN and takes `cast.token`, which the api mints into the `internal_secrets` volume this
container mounts read-only. The api reaches it through `host.docker.internal`; the routes are
`/api/debug/cast*` (`docs/runbooks/DEBUG_ACCESS.md`) and the owner's `/api/cast/*`.

Tested and typechecked by `supervisor` (its pytest loads these files by path, its pyright
includes this directory, and PyChromecast is in its dev extra at the image's pin). Nothing
lints this directory, so keep it to 88 columns by hand.
