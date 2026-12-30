#!/bin/sh
# Generate Caddy's optional LAN site config from JBRAIN_LAN_ADDR.
#
# When set (e.g. https://jbrain.local) we write a site that serves the same app
# over HTTPS using Caddy's internal CA, so the Secure session cookie works on
# the local network even when the Cloudflare tunnel / internet is down. Unset ->
# no file, so Caddy's `import /etc/caddy/lan/*.caddy` glob matches nothing and
# only the public site is served (no behavior change for stock deploys). The same address
# also gets the GrowBot site on :8444 (growbot.caddy, below).
#
# Split out from the entrypoint so it can be exercised directly in tests against
# a throwaway output dir. See docs/runbooks/LOCAL_ACCESS.md.
set -eu

dir="${1:-/etc/caddy/lan}"
mkdir -p "$dir"
# Start clean so a removed/blanked JBRAIN_LAN_ADDR tears the site back down.
rm -f "$dir"/*.caddy
[ -n "${JBRAIN_LAN_ADDR:-}" ] || exit 0

# Key exchange is the hybrid post-quantum group or P-384, nothing on a 256-bit curve (the
# 2026-12-30 PQC statement names P-256 and X25519 among the curves to leave). Every known LAN
# client offers one of the two (docs/plans/LAN_P384_PLAN.md K0 census): browsers ML-KEM, the
# room panels and GrowBot P-384, which their mbedTLS has and ML-KEM it does not.
curves="x25519mlkem768 secp384r1"
cat > "$dir/lan.caddy" <<EOF
${JBRAIN_LAN_ADDR} {
	tls internal {
		curves ${curves}
	}
	import app lan ""
}
EOF

# The GrowBot site (docs/plans/GROWBOT_PLAN.md §2): the desk robot's creature app, on its own
# origin because its root-absolute paths (/api/..., /v3/...) collide with the PWA's. Same name
# and same internal CA as the LAN site, so it needs no new mDNS alias; a different port is a
# different origin for script and storage. Browsers do not scope cookies by port, though, so
# the owner's `__Host-` session would be sent here too: the Cookie header is rebuilt to hold
# growbot's own cookie alone (or dropped), so the api session never reaches vendored
# code. growbot's /internal routes are the api's (bearer growbot.token); the prefix is
# refused here so none is ever reachable from the LAN.
# X-Growbot-Away is the away site's mark (proxy-preview-conf.sh); it is stripped here so
# nothing on the LAN arrives wearing it.
host="${JBRAIN_LAN_ADDR#*://}"
host="${host%%/*}"
host="${host%%:*}"
cat > "$dir/growbot.caddy" <<EOF
https://${host}:8444 {
	tls internal {
		curves ${curves}
	}
	handle /internal* {
		respond 404
	}
	request_body {
		max_size 16MB
	}
	@session header_regexp Cookie (^|;)\s*gb_session=
	handle @session {
		reverse_proxy growbot:8810 {
			flush_interval -1
			header_up Cookie "gb_session={http.request.cookie.gb_session}"
			header_up X-Real-IP {remote_host}
			header_up -X-Growbot-Away
		}
	}
	handle {
		reverse_proxy growbot:8810 {
			flush_interval -1
			header_up -Cookie
			header_up X-Real-IP {remote_host}
			header_up -X-Growbot-Away
		}
	}
}
EOF
