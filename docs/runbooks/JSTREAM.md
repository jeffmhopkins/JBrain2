# JStream — Jerv driving the owner's live-video studio

> **Status:** Living · **Last verified:** 2026-12-06

JStream (the owner's separate project, `jeffmhopkins/JStream`) is a live-video studio with a
built-in MCP server. Jerv reaches it over that server with one tool, `jstream`, on request
only. There is no setting for it in JBrain: JBrain finds JStream on the house network, asks to
pair, and the owner presses Allow in JStream.

## Turning it on (once, in JStream)

1. In JStream, open **Settings › Devices** and turn on **Allow devices on my network**
   (the daemon's flag is `--lan`). Keep announcing on: that is how JBrain finds it.
2. In a Jerv chat, mention JStream ("show me my JStream scenes"). Jerv finds JStream and
   asks to pair; JStream shows **JBrain wants to connect** with the box's address.
3. Press **Allow** within two minutes, then tell Jerv to carry on.

JBrain is then listed under JStream's **Paired devices**. Revoking it there (or 30 days
unused) makes the next call drop the pairing and ask again. If a request is denied or
times out, Jerv doesn't ask again on its own; it asks only when told to (`action="pair"`).
Asking Jerv to forget the pairing takes two turns, like a step that can't be undone, and
drops it on JBrain's side only. Jerv's status answer gives the full certificate
fingerprint, which should match the one JStream shows.

## How it works

- **Discovery.** The api's bridge network can't hear multicast, so the host-networked
  `cast` sidecar sends one DNS-SD query for `_jstream._tcp.local` (`deploy/cast/mdns.py`,
  `GET /mdns/jstream`) and returns each JStream's name, address and port. JStream sends no
  address record; the address an answer came from is the one to use.
- **Pairing** (`backend/src/jbrain/jstream/link.py`). `POST /api/v1/pair/ask` on JStream's
  TLS network listener (port 4456 by default), held until the owner answers. The
  certificate seen at that moment is pinned (trust on first use, the trade JStream
  documents for asking instead of typing a code: the owner sees the address in the prompt).
  The pairing (address, pinned certificate, device token) is the `jstream_pairing` row of
  `app.settings`, a credential the debug console cannot read (migration `0276`). If JStream's
  address changes, the instance presenting the pinned certificate is found again by itself.
- **On request only** (`backend/src/jbrain/agent/jstreamtools.py`). `jstream` is in
  `toolregistry.ON_REQUEST`: every agent loop hides it unless the turn reveals it, and a chat
  turn reveals it only when the owner's own messages in that chat name JStream. Background
  runs and sub-agents never see it. Even then Jerv sees one small tool: `tools` lists
  JStream's tools by operation, `describe` returns an operation's schema with only the
  definitions it uses, `call` runs it. To keep a job to a few steps (one "hello world" scene
  took 20 round trips before), `describe` takes `ops`, a whole plan's operations across tools
  in one look-up, and `call` takes `calls`, up to 12 calls run in order in one step that stop
  at the first JStream refuses. Everything in a batch is checked before any of it runs, and a
  step that can't be undone never rides in one.
- **Guards.** A step JStream marks as one that can't be undone (an output going live, a
  show playing) takes two turns: the first call is refused and remembered, and the same
  call with `confirm` runs only in a later turn of the same chat, once, so the owner's
  message sits in between. Stream keys and pairing operations are
  refused outright: keys are set in JStream, never through an agent.
- **Pictures.** Snapshots and frame sheets are kept as chat images (provenance `jstream`)
  that Jerv looks at by id with `analyze_image`. They appear in the expanded tool step
  (the `step_images` view), not in the chat; Jerv puts one in the chat only with
  `show=true`, when the owner asked to see it.

## When it doesn't connect

- **"No JStream answered on the home network."** Network access is off in JStream, or
  announcing is off, or JStream runs on a network the box can't hear.
- **"Couldn't reach JStream."** JStream is closed, or network access was turned off. If
  JStream renewed its certificate (`--lan-renew`, or new addresses), ask Jerv to forget the
  pairing and pair again.
- **Pairing keeps timing out.** The Allow prompt shows in the JStream window; answer it
  within two minutes, then tell Jerv to ask JStream to pair again.
