# LAN P-384 — the last P-256 certificates and key exchanges leave the box

> **Status:** In progress · **Last verified:** 2026-12-30 · **Waves:** K0🟡 K1🟡 K2◻️ K3◻️ K4◻️

**Scheduled 2026-12-30 (owner: "Good to write the plan").** Revised the same day after two cold
reviews, one technical and one security (§8). The plan follows the US government's
[joint statement of December 30, 2026](https://www.cisa.gov/news-events/news/usg-follow-joint-statement-post-quantum-cryptography)
(NSA, CISA, NIST, ODNI, ONCD). That statement follows the NSA advisory of December 2, which
`OWNER_TUNNEL_PLAN.md` §3.1 already acted on. What the new statement says:

- **"Quickly":** move off P-256 (ECDH and ECDSA), Ed25519, and every prime-field curve other
  than P-384 and P-521, on an accelerated path to post-quantum cryptography.
- **"Immediately":** DSA, Diffie-Hellman IKE groups 22–24, and pairing-based crypto.
- **What comes first:** it sets no dates. It ranks keys that underpin trust and authentication,
  long-term confidentiality, and internet-facing exposure ahead of the rest.

## 1. Where the box stands

**Already on the approved side (no change here):**

- The owner site (`:8443`, `deploy/proxy-owner-conf.sh`) takes only `x25519mlkem768`, over TLS 1.3.
- These are all ECDSA P-384 with SHA-384/512 (`owner_tunnel/keys.py`, `owner_tunnel/apk.py`,
  `boxlink/DeviceKey.kt`):
  - the owner CA, the enrollment CA and the owner-site leaf;
  - every phone and watch key;
  - the device-hello signature and the APK signature.
- No DSA, finite-field DH, SSH or WireGuard configuration exists in the repo. P-256 and Ed25519
  appear only in test fixtures, most of them rejection tests (`test_owner_keys.py`,
  `test_owner_tunnel.py`, `test_owner_enrollment.py`, `test_growbot_provision.py`,
  `test_growbot_flash.py`, `test_jstream.py`).
- HMAC-SHA256 tokens (`enrollment.py`, `sdr/command.py`, `coder/secrets.py`) are symmetric, so the
  statement does not cover them.

**What is left:**

| Where | What | Why it matters |
|---|---|---|
| `jbrain.local` (`:443`) and GrowBot's `:8444` | Certificates from Caddy's `tls internal` CA. The published root is 627 bytes (`GET /api/debug/endpoint/address`, 2026-12-30). That is the size of a P-256 root, and Caddy's root, 7-day intermediate and 12-hour leaves are P-256 by default. K0 confirms it. | Panels and GrowBot pin this root. It is how they know the box is the box. |
| `jbrain.local` key exchange | `curves x25519mlkem768 x25519 secp256r1 secp384r1` (`proxy-lan-conf.sh`) | A client without ML-KEM can land on X25519 or P-256. |
| `:8444` key exchange | Caddy's defaults, the same set | GrowBot runs MicroPython 1.28.0, whose mbedTLS has TLS 1.2 and the NIST curves but no X25519 or ML-KEM, so with this order it lands on P-256 today (§3 K0 census). |
| `cloudflared` → Cloudflare | No post-quantum flag (`docker-compose.yml`, `command: ["tunnel", "--no-autoupdate", "run"]`) | This is the internet-facing path for everything the PWA carries, health and finance included. The box controls the flag. |
| Phone app `BoxTls.GROUPS` | Falls back to plain `X25519` | Dead code today, because the owner site refuses it. |
| Panel firmware `s_groups` (both trees) | P-384 first, then X25519, P-256, P-521, on both the pinned path and the public-bundle path | The pinned path only ever talks to the box, so it needs no fallback. |

**The two risks are different:**

- **Authentication (the LAN root).** Breaking it takes a quantum computer at the time of the
  attack, plus a foothold on the home network. Recordings made today do not help an attacker.
- **Confidentiality (recorded traffic).** Here P-384 ECDH is no safer than X25519, because both
  fall to the same quantum attack. After this plan, a panel's talk audio is still recordable on
  the LAN. The real fix is ML-KEM on the panels, which mbedTLS lacks (§6).
- **Order of work.** The `cloudflared` check in K0 and K1 is the biggest confidentiality win, and
  it costs one line.

Out of scope: the public site in direct mode, when `JBRAIN_SITE_ADDR` is a bare domain with its own Let's Encrypt certificate rather than the tunnel's `http://` address. It keeps Caddy's default curves, and this box doesn't run that way. Also out of scope: Cloudflare's edge certificate (Cloudflare's), and the GrowBot_Training and jcampaigns
repos. JStream is a client the box dials (`jstream/link.py`), so the box picks the groups there.
K0 records what JStream's certificate uses.

## 2. What pins the LAN root today

None of these can be changed over the network today. That is why this plan is staged.

| Device | How it got the root | Can it be changed remotely? |
|---|---|---|
| Room panels (`firmware/`, `firmware-c6/`) | NVS key `ca`, written by the USB flasher (`api/endpoint.py` `_panel_base`) | No. `cfg_load` opens NVS read-only (`cfg.c`). `tls_trust_init` runs once at boot, and nothing writes `ca` after flashing. |
| GrowBot (Pico 2 W, MicroPython) | `GROWBOT_CA` in `secrets.py`, written by the USB flasher (`api/growbot_flash.py`) | No. `relay_chip.py` loads it once, at import. GrowBot sends no telemetry. |
| Phone and watch | Nothing that lasts. The pairing QR carries the LAN root's pin (`owner_devices.py` `_qr`), but enrollment uses a trust-all client (`BoxClient.kt`) and relies on the HMAC and the P-384 owner-CA signature. | Not needed. Once paired, they use the owner site and the owner CA. |
| A robot's signed-out phone | `GET /internal/lan-root`, served on `:8444` (`api/growbot.py`) | It fetches the root fresh each time. |
| Browsers or phones where the owner installed `jbrain-box-root.crt` (`GET /api/lan/root.crt`, linked from `NetworkSettings.tsx` and `GrowbotAddSheet.tsx`) | By hand | The owner installs the new file once. Several roots can be trusted side by side. |

**Why one step won't work.** If the box switched its certificate in one step, every panel and
GrowBot would fail its handshake. They could then never reach the manifest that would fix them.

## 3. Waves

### K0 — Measure, and make it measurable (no behavior change)

**Census, 2026-12-30.** Caddy cannot log the negotiated group in any release: the
`{http.request.tls.curve}` placeholder is only on Caddy's master branch (it is in no tag up to
2.11.2, the latest), so the planned Caddy bump is dropped. The proxy's access log is also off (it logs
warnings only). The census is therefore taken from each client's TLS stack, read in code:

| Client | Stack | Groups it offers | Lands on after K1 |
|---|---|---|---|
| Room panels (both trees) | ESP-IDF mbedTLS, TLS 1.2 (sdkconfig leaves 1.3 off), `tls_trust.c` `s_groups` | P-384, X25519, P-256, P-521 | P-384 |
| GrowBot | MicroPython 1.28.0 mbedTLS (`extmod/mbedtls/mbedtls_config_common.h`), TLS 1.2 | P-192 to P-521 and the Koblitz curves; no X25519 | P-384 (P-256 today) |
| Owner's browsers, the GrowBot app page, a robot's signed-out phone | Chromium, Firefox, Safari | ML-KEM hybrid (current releases), always P-384 | `x25519mlkem768`, or P-384 on an older Safari |
| Phone and watch enrollment over `jbrain.local` | The platform's TLS (`BoxClient.kt`, `Joining.kt`), not `BoxTls` | X25519, P-256, P-384 | P-384 |
| A tablet or TV page on `jbrain.local` | Android WebView or Chromium | ML-KEM since Chromium 131, always P-384 | either |

Every listed client offers P-384 or ML-KEM, so K1's list refuses none of them. GrowBot's
P-384 handshake time on the RP2350 is measured during K1, right after the update, through
the robot's own reconnect timing on its Ops row.

**Tunnel, 2026-12-30.** `cloudflared` 2026.10.3 logs `Tunnel connection curve preferences:
[X25519MLKEM768 CurveID(65074) CurveP256]` on each connection (box log, read through the debug
API). Post-quantum is preferred but P-256 is still allowed, so K1 makes it required.

1. **Debug read (built).** `GET /api/debug/endpoint/address` reports the LAN root's key type
   (`ca_key`), SPKI pin (`ca_pin`) and notAfter (`ca_not_after`). That confirms the P-256 claim from
   the box itself after the next Ops → Update.
2. **Census (done).** See the census table above. Caddy 2.10.2 (`Dockerfile.proxy`) has no
   TLS-curve placeholder and no release does, so the census was read from each client's TLS stack.
   GrowBot's P-384 handshake time and heap on the RP2350 (no ECC accelerator) are checked during K1.
3. **Tunnel (done).** See the tunnel paragraph above. JStream's certificate key type is still to be
   recorded, because the box picks the groups when it dials JStream.
4. **Gate.** Write the census into this plan. **K1 does not ship until every listed client is
   shown to negotiate `x25519mlkem768` or `secp384r1`.**

### K1 — Trim key exchange (small, reversible)

Built 2026-12-30. It merges only while the owner is home, because a tunnel that refuses the edge
would cut off away access until an Ops → Update undoes it.

- `proxy-lan-conf.sh`: `curves x25519mlkem768 secp384r1` on `jbrain.local`, with the same block
  added to `:8444`. A browser without ML-KEM (older Safari) still has P-384.
- `cloudflared`: `TUNNEL_POST_QUANTUM: "true"` (its `--post-quantum` flag, which switches it from
  preferring a hybrid post-quantum group to requiring one: `X25519MLKEM768`, or the deprecated
  Kyber draft, on QUIC and on the HTTP/2 fallback).
- `BoxTls.GROUPS` = `X25519MLKEM768` alone. An installed app keeps its fallback until its next
  update, which does no harm, because the owner site never offered X25519.
- **Firmware moves to K2.** Under TLS 1.2 a client's groups also bound the certificate's curve.
  Caddy's internal leaf is P-256, so a pinned-path list of P-384 alone would refuse the box's own
  certificate. The pinned list can lose X25519 and P-521 in K2, since that wave updates panels
  anyway, and P-256 at K4, once the leaf is P-384. The `tls_trust.c` comment is corrected there
  too: Go picks the group, in its own order, from those the client sent a key share for.
- **Tests:**
  - `test_lan_proxy.py` asserts the curve line on both sites and the tunnel's setting.
  - `test_owner_site.py` runs the real Caddy (2.10.2) against OpenSSL clients shaped like a
    panel (TLS 1.3, P-384 first) and like GrowBot (TLS 1.2, P-256 first, no X25519). Both land on
    P-384 on both sites, and X25519 or P-256 alone is refused. On the old curve list, GrowBot
    landed on P-256.
  - `BoxTlsTest` asserts the single group.
- **GrowBot's watchdog.** Its handshake runs without a watchdog feed (`WDT_MS = 8000` in
  `relay_chip.py`), and P-384 in software on the RP2350 costs roughly two to three times P-256.
  If it came near 8 seconds the robot would reboot in a loop, so its Ops row is watched right
  after the update, and the rollback below is the fix.
- **Rollback:** one line per site, then an Ops → Update.
- **After the update:** `GET /api/debug/endpoint/reach` shows each panel still reporting,
  GrowBot's Ops row shows it reconnecting, and the `cloudflared` log shows its connections
  registering.

### K2 — Panels learn to hold a trust list

The box hands a panel its trust list over a connection the panel already trusts. No certificate
changes, so nothing can break.

- **Its own route.** `GET {api}/endpoint/trust` returns `{roots: [PEM...]}`. The firmware manifest
  stays byte-compatible: panels on today's firmware read it into a 1,024-byte buffer
  (`ota.c` `MANIFEST_MAX`), and so does the factory recovery app, which is never updated over the
  air. A test keeps the default manifest under 1,024 bytes.
- **What the box serves.** The list is built only from the key-store files (§4). No settings key,
  database row or agent tool can feed it. Tested.
- **What a panel accepts.** All of these must hold, or the panel keeps what it has:
  - fetched over the **pinned** path, never on a bundle (unpinned) panel;
  - 1 to 3 entries;
  - each one self-signed, `CA:TRUE`, ECDSA P-384 (no P-256 or RSA root can come back this way),
    and parsing in mbedTLS;
  - containing the root that verified *this* connection (the anchor invariant). That lets K4 shrink
    the list to the new root alone, once a panel connects through it.
- **How a panel saves it.**
  - A new read-write NVS path writes the list to `ca_next`.
  - `ESP_ERR_NVS_NOT_ENOUGH_SPACE` is handled: the partition is 24 KB, and NVS strings top out at
    4,000 bytes including the NUL.
  - The panel reboots. At boot, `ca_next` is tried first, and `ca` is the fallback if no handshake
    succeeds through it before the rollback deadline.
  - `ca` is replaced only after a successful handshake.
  - `s_root` is never swapped under a live TLS config: today `tls_trust_init` is boot-only and does
    not free `s_root`.
- **Telemetry and Ops.** Telemetry reports each held root's SPKI pin. Ops → Panels shows, per
  panel, which roots it holds, and flags any pin the box did not issue.
- Both firmware trees get it, with one version bump each, through the normal OTA.
- **Tests:** accept and reject cases on the firmware host tests (`firmware/host`), and the route and
  its source on the backend, both at 100% (a security path).

### K3 — The P-384 LAN CA, published but not served

- **Where the key lives.** `owner-keys ensure` makes a **LAN CA** in its own volume, mounted only by
  the `owner-keys` one-shot, never by the long-running api. Today Caddy's root key is readable only
  by root inside the proxy container (`proxy-publish-ca.sh`), and the new key must not be easier to
  reach than that. The one-shot also signs a leaf, and copies only the leaf and its key into a
  proxy-readable mount, as `owner-tls` does.
- **The CA:**
  - ECDSA P-384, SHA-384;
  - a 5-year lifetime, not the owner CAs' 20 years. K2 makes rotation possible, and ML-DSA should
    replace it before then;
  - `path_length=0`;
  - a **non-critical** NameConstraints extension permitting only the LAN host. mbedTLS (ESP-IDF and
    MicroPython) refuses a certificate with an unsupported critical extension, so a critical one
    would brick every panel. Browsers and Android enforce the extension anyway, which is where a
    leaked LAN CA key would hurt most: a root installed by hand would otherwise vouch for every
    domain;
  - a host test parses the generated root and leaf with mbedTLS, and a browser test confirms the
    constraint is enforced.
- **The leaf:** P-384, serverAuth EKU, SANs for the LAN host. It lasts 90 days and is reissued 30
  days before expiry by the scheduler, through the one-shot, and whenever `JBRAIN_LAN_ADDR` changes.
- **Backup and restore.** `backup.sh` and `restore.sh` carry the LAN CA, because losing it on a
  restore strands every panel. A runbook covers a suspected leak of the LAN CA key: rotate through
  K2, then reflash GrowBot.
- **Multiple roots in the api.** `_lan_roots()` replaces `_lan_ca()`, and every caller moves to it:
  - `endpoint.py` (the panel flasher);
  - `growbot_flash.py`;
  - `growbot.py` `/internal/lan-root`;
  - `owner_devices.py`, whose QR pins the root that is served now;
  - `lan_ca.py` (the download offers both roots);
  - `debug.py` (`/endpoint/address` and the CA read checks).
- **The rollout list.** `/endpoint/trust` serves `[old Caddy root, new LAN CA]`.
- **GrowBot.**
  - The owner reflashes it once over USB, when convenient.
  - `GROWBOT_CA` becomes base64 of concatenated PEM. MicroPython's `cadata` reads only the first
    certificate of concatenated DER, but takes several PEM roots. So the flasher writes both roots.
  - The flasher records which root pins it wrote in a new `growbot_robots` column, with its
    migration and an RLS isolation test. GrowBot has no telemetry to report it.
- **Ops → Panels** shows every panel and GrowBot with the roots it holds and when it last reported.
  Nothing switches until every row holds the new root.

### K4 — Switch, then remove every trace of the old root

1. **Switch.** `proxy-lan-conf.sh` serves `jbrain.local` and `:8444` from the K3 files
   (`tls <crt> <key>`, K1's curve list) instead of `tls internal`.
2. **Drop the old root from panels.** `/endpoint/trust` becomes the new LAN CA alone. Each panel
   accepts it under the anchor invariant once it has connected through the new root, and drops the
   old one. **The switch is not done until no device trusts the old root**, because a device that
   still trusts a P-256 root can be fooled by whoever breaks it.
3. **GrowBot.** Already reflashed in K3. A later flash writes the new root alone.
4. **Hand-installed copies.** The owner removes the old `jbrain-box-root.crt` from any browser or
   Android user CA store where it was installed. The PWA's Network settings says so, with the old
   root's fingerprint.
5. **Destroy the old key.** The old root's private key is deleted from `caddy_data`
   (`/data/caddy/pki/authorities/local/`) and left out of every later backup.
   `proxy-publish-ca.sh`, the `tls internal` path, `endpoint.py`'s `CADDY_ROOT_*` constants and the
   api's `caddy_data:ro` mount are all removed.
6. **Docs.** `docs/runbooks/LOCAL_ACCESS.md`, `GROWBOT_PLAN.md`, `growbot/README.md` and
   `firmware/README.md` are updated in the same PR.

**A device that missed the rollout** knows only the old root, so it cannot connect after step 1.
There are two ways to recover it (owner decision, §5):

- **USB reflash (recommended).** The flasher writes the new root, and nothing P-256 stays in use.
- **Bridge certificate (not the default).** The new LAN CA, cross-signed by the old root: same
  subject and key, the same NameConstraints, and a notAfter at the end of the grace period. It is
  sent after the leaf. mbedTLS checks its trusted list first, so a device holding the new root
  stops there, while an old-root device follows the cross-certificate, connects, and takes K2.
  - Making it needs the old root's key, as a one-shot in the proxy container, and that key is
    destroyed right after.
  - The cost: a P-256 signature stays valid until the grace period ends, and GrowBot's clock comes
    from unauthenticated SNTP, so its expiry check is soft.

## 4. What does not change

- **Pairing.** Enrolled phones and the watch keep working through every wave.
- **The owner site and the public site.** No change, apart from K1's tunnel flag.
- **Dependencies.** None are new: `cryptography` is already a backend dependency, so
  `scripts/dev-setup.sh` is untouched.
- **Database.** One migration (K3's `growbot_robots` column), with its RLS test.

## 5. Owner decisions

| Decision | Options | Recommendation |
|---|---|---|
| A device that missed the rollout at K4 | USB reflash, or a bridge certificate for a grace period | USB reflash. A bridge keeps P-256 in use, and only GrowBot is certain to need a cable. |
| When to reflash GrowBot | Any time during K3 | When convenient. K4 waits for it. |

## 6. Risks

| Risk | Mitigation |
|---|---|
| K1 refuses a client nobody listed (an old TV WebView, a script) | K0's census gates K1. The rollback is one line. |
| A panel on old firmware chokes on a larger manifest | Roots go on their own route, and a test keeps the manifest under 1,024 bytes |
| A bad trust list locks a panel out | K2's acceptance rules, the anchor invariant, `ca_next` with fallback to `ca`, and a reboot rather than a live swap |
| An attacker adds a root through K2 | Accepted only over the pinned path, built only from the key store, P-384 CA certificates only, 3 at most. Ops flags an unexpected pin. |
| The LAN CA key leaks | Its own volume, read only by the one-shot. Non-critical name constraints, `path_length=0`, 5 years. A rotation runbook. |
| A panel is offline from K2 to K4 | Ops → Panels shows it before K4. §5 decides between a reflash and a bridge. |
| P-384 is slow on GrowBot | K0 measures the handshake time and heap on the robot |
| LAN traffic recorded now is decrypted later | Not fixed here: P-384 ECDH is no better than X25519 against it. It needs ML-KEM in mbedTLS (ESP-IDF and MicroPython), which this plan tracks and does not build. |
| ML-DSA arrives | Out of scope. P-384 is the interim the statement allows. The LAN CA follows the owner CAs when Go, Caddy and mbedTLS support ML-DSA. |

## 7. Tests by wave

- **K0:** the debug route reports the key type and pin.
- **K1:**
  - `test_lan_proxy.py`: the curve lines on both sites, and the tunnel flag;
  - `BoxTlsTest`;
  - firmware host tests: the group list on each path.
- **K2:** at 100%, as a security path:
  - firmware host tests: accept and reject cases, and fallback from `ca_next`;
  - backend: the route, its source (key store only), and the manifest size;
  - Ops → Panels: the roots view.
- **K3:**
  - key-file modes and volumes;
  - the CA's extensions;
  - mbedTLS parses the generated certificates (host test);
  - `_lan_roots()` and every caller;
  - `test_growbot_flash` with several PEM roots;
  - the migration's RLS isolation test;
  - backup and restore include the LAN CA.
- **K4:**
  - the site config serves the K3 files;
  - `/endpoint/trust` serves the new root alone;
  - the old root's key is absent after the switch.

## 8. Review record (2026-12-30)

Two cold reviewers read the first draft against the code: one technical and one security-only.
The changes from that draft:

- **Roots moved to their own route.** Putting them in the manifest would have stranded every
  current panel, because of the 1,024-byte buffer.
- **Rewritten:**
  - the acceptance rule, which could never let K4 drop the old root;
  - the live `tls_trust_init` swap, which risked a use-after-free;
  - the NVS write path, which did not exist.
- **The LAN CA key moved to its own volume.** It is kept out of the api.
- **Name constraints made non-critical.** Critical ones would have bricked mbedTLS clients, and none
  at all would have let a leaked key vouch for every domain.
- **GrowBot facts corrected:** it has X25519, and `cadata` takes several roots only as PEM. Its
  root state needs a column.
- **Added:**
  - the `cloudflared` post-quantum check;
  - the honest scope of what P-384 ECDH buys;
  - every `_lan_ca()` caller;
  - deleting the old root's key;
  - backups;
  - shorter lifetimes;
  - the named tests.
