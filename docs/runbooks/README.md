# Runbooks — how to operate the box

> **Status:** Living · **Last verified:** 2026-12-30

Operational runbooks: setup, access, and recovery procedures for a running
JBrain2 box. `Living` docs (per `../DOC_LIFECYCLE.md`) — kept true as the ops
surface changes.

| Doc | What it covers |
|---|---|
| `OPERATIONS.md` | Phone location operations: revoking a phone, the encryption-at-rest compensating control, what to back up. |
| `BACKUP_DRIVE.md` | Moving the backups onto a second drive: mount by UUID, bind over `backups/`, and why a missing drive makes `backup.sh` refuse rather than fill the main drive. |
| `STRIX_HALO_SETUP.md` | End-to-end runbook for self-hosting the optional local models on an AMD Strix Halo box: distro → kernel → Vulkan → install → routing. |
| `CLOUDFLARE_TUNNEL.md` | Reaching a home-network box from outside via Cloudflare Tunnel — the dynamic-IP / CGNAT path. |
| `HOME_DNS.md` | The house's DNS on the box (AdGuard Home): pointing the router at it, what it blocks, reading which device asked for what. |
| `LOCAL_ACCESS.md` | Signing in on the LAN when the internet/tunnel is down: mDNS `<name>.local` + Caddy local HTTPS. |
| `CORPUS_RESET.md` | Wiping the notes, the graph, the wiki and the fact projections while keeping what notes did not derive — the scope, the backup, and why a reset is a migration. |
| `ENDPOINT_RECOVERY.md` | Recovering a room-endpoint panel, in the order to try it: automatic OTA rollback, the factory app, and the ROM download mode that makes the chip unbrickable by software (BOOT + reset). Also what is *not* recoverable — an NVS erase loses a unit's provisioning and needs the cable. |
| `DEBUG_ACCESS.md` | The owner debug console: a revocable, time-boxed `capability_token` for external assistant iteration. Off by default. |
| `DEBUG_ACCESS_SESSION_GUIDE.md` | Assistant-facing runbook for the debug console: requesting a token and driving the box via `scripts/debug-connect.sh`. |
| `MINECRAFT_HOME_TEST.md` | The at-home Minecraft checks in one sitting: the test kit (custom items, recipe, a resource pack the server pushes on join), the eight checks on Windows and Xbox, and how the assistant reads each answer off the server log. |
| `EXTERNAL_VIDEO_WATCH.md` | Auto-ingesting a YouTube channel's new videos into the search corpus via a recurring Jerv Task (`external_video` channel → `analyze_stream` → `external_video` search). |
| `JSTREAM.md` | Jerv driving the owner's JStream studio over MCP: turning on network access in JStream, pairing by Allow, the on-request tool and its guards. |
| `JCONTROL.md` | Jerv looking at the owner's PCs through JControl's network agent: the per-PC switches, pairing in Device settings → PCs, the sidecar, and why a pairing is stuck. |
| `LAN_CAMERAS.md` | jerv looking through and turning the house's pan/tilt cameras (Wyze Cam Pan v3 on Thingino): adding one in Device settings → Cameras, Test, and what each error means. |
| `JSHARE.md` | Publishing pictures, audio, video, HTML and zipped sites at their own public links from the PWA, and why shared code can't reach the app. |
