#!/bin/sh
# Render the owner site (docs/plans/OWNER_TUNNEL_PLAN.md §3.2): the owner app's private
# origin, https://owner.jbrain.home.arpa on :8443, served with the box's owner-CA leaf and
# requiring a client certificate from the enrollment CA. No request reaches it
# without an enrolled phone's key, which is the gate: the port is published on the
# LAN and open on the `edge` network, which cloudflared shares.
#
# The files come from the api's `owner-keys ensure` one-shot. Until all three exist no
# site is written, so Caddy's `import /etc/caddy/owner/*.caddy` matches nothing and the
# public and LAN sites run exactly as before: a missing key can never take them down (and
# the entrypoint drops a site whose files are present but do not load).
#
# Key exchange is hybrid post-quantum only (X25519MLKEM768): a client that cannot do it is
# refused rather than downgraded, so owner traffic recorded today cannot be decrypted later
# by an attack on 256-bit curves alone (NSA PQC advisory, December 2026).
#
# Split out from the entrypoint so it can be exercised against a throwaway output dir.
set -eu

dir="${1:-/etc/caddy/owner}"
tls="${2:-/etc/caddy/owner-tls}"
mkdir -p "$dir"
rm -f "$dir"/*.caddy

for f in site.crt site.key enroll-ca.crt; do
	[ -s "$tls/$f" ] || exit 0
done

cat > "$dir/owner.caddy" <<CADDY
https://owner.jbrain.home.arpa:8443 {
	tls $tls/site.crt $tls/site.key {
		protocols tls1.3
		curves x25519mlkem768
		client_auth {
			mode require_and_verify
			trust_pool file $tls/enroll-ca.crt
		}
	}
	import app owner-tunnel {http.request.tls.client.public_key_sha256}
}
CADDY
