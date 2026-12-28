# Home-network access via Cloudflare Tunnel

> **Status:** Living · **Last verified:** 2026-12-28

This is the recommended way to reach JBrain from outside your house when the box
sits on a home network with a **dynamic IP** and possibly **CGNAT** (carrier-grade
NAT). The tunnel solves both problems: a `cloudflared` connector on the box dials
*out* to Cloudflare and traffic for your domain flows back down that connection,
so you need **no static IP, no port-forwarding, and no inbound reachability**. It
works behind CGNAT precisely because nothing has to reach you from the internet.

You keep your domain registered wherever it is now (e.g. Namecheap) — only the
**DNS hosting** moves to Cloudflare.

## How it fits the stack

In tunnel mode the installer sets `JBRAIN_SITE_ADDR=http://<domain>`, so Caddy
serves the app as **plain HTTP on :80** and skips Let's Encrypt entirely. TLS
terminates at **Cloudflare's edge** (Cloudflare manages the public certificate for
your hostname), and the encrypted tunnel carries traffic to the box. The connector
reaches Caddy at **`http://proxy:80`** over the compose `edge` network. The browser
talks HTTPS to Cloudflare end-to-end, so the app's `Secure` session cookie works.

```
browser ──HTTPS──> Cloudflare edge ──encrypted tunnel──> cloudflared ──http──> proxy:80 (Caddy) ──> api
```

The connector is opt-in: it lives behind the `tunnel` compose profile and only
runs when `.env` has `TUNNEL_ENABLED=true`. A stock deploy never starts it.

The connector's version is pinned in `deploy/docker-compose.yml`, never `latest` (an
update does not re-pull a floating tag), and **Ops → Update** moves the box to whatever the
repo pins. The floor is **2026.10.2**: older releases still trust eight eMudhra (emSign)
intermediates with compromised keys (Cloudflare's notice of 2026-10-20), and a supervisor
test fails if the pin drops below it.

Every tunneled request reaches Caddy from the `cloudflared` container, so the api reads the
visitor's address from Cloudflare's `Cf-Connecting-IP` — but only when Caddy's `X-Real-IP` is
that container's address, so a LAN client sending the same header through the published port
is still keyed on its own address. Nothing to configure: the api resolves both service names
itself and the per-client rate limits follow (`backend/src/jbrain/api/client_ip.py`).

## One-time setup

### 1. Move your domain's DNS to Cloudflare
1. Create a free Cloudflare account and **Add a site** for your domain.
2. Cloudflare gives you two nameservers. At your registrar (Namecheap: *Domain →
   Nameservers → Custom DNS*) replace the existing nameservers with Cloudflare's.
3. Wait for Cloudflare to show the domain as **Active** (usually minutes to a few
   hours). The domain stays *registered* at Namecheap — only DNS hosting moved.

### 2. Create the tunnel and get a token
1. In the Cloudflare dashboard open **Zero Trust → Networks → Tunnels**.
2. **Create a tunnel → Cloudflared**, give it a name (e.g. `jbrain`), and save.
3. On the "Install connector" screen, copy the **token** — the long string that
   starts with `eyJ...`. You don't run the shown install command; the JBrain
   stack runs the connector for you. Just keep the token.

### 3. Add the public hostname
Still in the tunnel config, add a **Public hostname**:
- **Subdomain / domain**: the name you'll use, e.g. `brain.yourdomain.com`.
- **Service type**: `HTTP`
- **URL**: `proxy:80`

Cloudflare automatically creates the DNS record for that hostname. Make sure the
hostname here matches the **Domain** you give the installer.

### 4. Run the installer
```bash
curl -fsSL https://raw.githubusercontent.com/jeffmhopkins/JBrain2/main/deploy/install.sh | sudo bash
```
- **Domain**: `brain.yourdomain.com` (the public hostname from step 3).
- **Access mode**: choose **1) Cloudflare Tunnel** (the default).
- **Cloudflare Tunnel token**: paste the `eyJ...` token from step 2.

The installer writes `JBRAIN_SITE_ADDR`, `TUNNEL_ENABLED=true`, and
`CLOUDFLARE_TUNNEL_TOKEN` to `/opt/jbrain2/.env` and brings the stack up with the
connector. When it finishes, sign in with your owner key at `https://jbrain.local` from a
browser at home (`LOCAL_ACCESS.md`) and pair the Android app from Settings → Devices. The
public hostname takes no owner sign-in: through it the owner uses the app, and strangers
open share links.

## Adding the tunnel to an existing install

If you already installed in direct mode, edit `/opt/jbrain2/.env`:
```
JBRAIN_SITE_ADDR=http://brain.yourdomain.com
TUNNEL_ENABLED=true
CLOUDFLARE_TUNNEL_TOKEN=eyJ...
```
then `sudo jbrain up` (the helper picks up the `tunnel` profile from
`TUNNEL_ENABLED`; use `up`, not `restart` — `restart` reuses the old container
env and never creates the `cloudflared` container or re-reads the changed
`JBRAIN_SITE_ADDR`). Complete the Cloudflare dashboard steps above first.

> ⚠️ This `.env` edit + `jbrain up` is a **host-shell step** the owner cannot run
> remotely (CLAUDE.md non-negotiable #10) — as is setting the wildcard's base host below.
> Access-mode changes are first-time/host-migration work by nature, but the
> terminal dependency is still a gap to design out, not a workflow to hand the
> owner.

## Verify and troubleshoot

- `jbrain status` should list **cloudflared** as running.
- `jbrain logs cloudflared` should show registered connections to Cloudflare
  ("Registered tunnel connection"). Auth errors usually mean a bad/rotated token.
- A **502** at the edge means the connector can't reach the origin — confirm the
  public hostname's service is exactly `http://proxy:80` and `jbrain status` shows
  `proxy` healthy.
- If the page loads but you can't sign in, confirm the URL is **https://** (the
  `Secure` cookie is only sent over HTTPS — Cloudflare provides this).

## Notes

- **SSL/TLS mode**: the tunnel is encrypted regardless of the dashboard's
  edge↔origin mode, so the default works. Optionally turn on *Always Use HTTPS*
  so plain-HTTP requests to your hostname are upgraded.
- **No ports exposed**: the connector needs only outbound 443 to Cloudflare. You
  do not (and should not) port-forward 80/443 on your router in tunnel mode.
- The `cloudflared` image is pulled at runtime; nothing extra is built.
- **The tunnel depends on the internet.** A WAN outage (even with the box and LAN
  on battery) takes the tunnel down with it. To keep signing in from devices on
  the same network during an outage, also enable LAN access — see
  `docs/runbooks/LOCAL_ACCESS.md`.

## The wildcard route (GrowBot away from home)

One wildcard published hostname, `*.<host>`, lets the box serve names of its own under this
same tunnel. Today it carries one: the GrowBot creature's away-from-home site,
`growbot.<host>` (`growbot/README.md` "Away from home"). It was first built for jcode's
per-session previews (`docs/archive/JCODE_PREVIEW_HOST_PLAN.md`), which retired with jcode in
`docs/plans/CODER_SESSIONS_PLAN.md` C5, so the `.env` key that names `<host>` is still
`JBRAIN_JCODE_PREVIEW_BASE_HOST`.

1. **One wildcard published hostname.** In **Networks → Connectors → your tunnel →
   Published application routes**, add **Subdomain `*`, Domain `<your-host>`**, Service
   **`http://proxy:80`** (the same origin as the main app), Path empty. *Cloudflare wildcards
   are full-label only* (`*.<host>`). If your main app is at the **apex** (`<host>`), the
   wildcard sits cleanly beside it; if it's a subdomain, its exact route still wins.

   > **Two gotchas that cost real time** — both about *this* screen:
   > - **A wildcard route does NOT auto-create its DNS record** (you'll see a yellow
   >   "this domain contains a wildcard, so no DNS record will be created" warning). So add
   >   it by hand: **DNS → Records → Add record → CNAME, Name `*`, Target
   >   `<tunnel-id>.cfargotunnel.com` (copy it from your apex record), Proxied.** Until that
   >   exists, `*.<host>` is NXDOMAIN.
   > - **Keep `*` in the *Subdomain* field.** Re-saving this route can silently clear the
   >   `*`, turning it into a second `<host>` (apex) route — then every subdomain falls
   >   through to the connector's `http_status:404` catch-all (a `cf-ray` 404 that never
   >   reaches the box).
2. **TLS — free, one label deep.** `growbot.<host>` is a single label under the zone, so
   Cloudflare's free **Universal SSL `*.<host>`** covers it.
3. **Caddy — automatic.** With `JBRAIN_JCODE_PREVIEW_BASE_HOST` set, the proxy entrypoint
   renders `growbot.<host>` and a `http://*.<host>` site that 404s every other subdomain
   (`deploy/proxy-preview-conf.sh`). Unset the var to tear both down. They assume tunnel mode
   (TLS at the Cloudflare edge), so they are plain HTTP on `:80` like the main site, and are
   skipped in direct mode.
4. **Set the base host.** The key lives in `/opt/jbrain2/.env` and is read when the stack is
   recreated (`jbrain up`, or the next Ops → Update). This is a **host-shell step** the owner
   cannot run remotely (CLAUDE.md #10): the shell helper that set it,
   `jbrain enable-jcode-preview`, went with jcode, and a PWA setting for it is an open
   `docs/ROADMAP.md` item.
