#!/usr/bin/env bash
# Run a built coder-egress image the way compose does and assert its refusals
# (docs/plans/CODER_SESSIONS_PLAN.md §3 Egress, C1). CI runs it after building the image;
# it needs docker and network access, nothing else.
#
#   deploy/coder-egress/fence-check.sh jbrain2-coder-egress:ci
#
# It builds its own copy of coder_core (internal, 10.230.0.0/24, gateways from .32/27) and
# coder_out, with a FRESH ACL volume, and checks: the volume starts in deny; a gateway
# address is refused everything while denied; the api address reaches only the
# public-address lookup while denied; and once opened, the owner's names, IP literals, an
# owner SNI and the cache manager are still refused while a public site works, for a
# gateway and for the api (Coder's web_fetch, C3).
# Then the network modes (C2b): a Web gateway reaches any public site, a Code gateway only
# its own hosts (by name and by SNI), an Off gateway and one in no list nothing.
# CODER_FENCE_CA, if set, is a CA bundle path on the host for a TLS-intercepting network.
set -u
IMAGE="${1:?usage: fence-check.sh <coder-egress image>}"
CURL_IMAGE="curlimages/curl:8.11.1@sha256:c1fe1679c34d9784c1b0d1e5f62ac0a79fca01fb6377cdd33e90473c6f9f9a69"
TAG="cefc$$"
CORE="${TAG}_core"
OUT="${TAG}_out"
VOL="${TAG}_acl"
EGRESS="${TAG}-egress"
GW_IP=10.230.0.40
CODE_IP=10.230.0.41
OFF_IP=10.230.0.42
NONE_IP=10.230.0.43
API_IP=10.230.0.3
fail=0

cleanup() {
  docker rm -f "$EGRESS" >/dev/null 2>&1
  docker network rm "$CORE" "$OUT" >/dev/null 2>&1
  docker volume rm "$VOL" >/dev/null 2>&1
}
trap cleanup EXIT

ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; fail=1; }

docker network create --internal --subnet 10.230.0.0/24 --ip-range 10.230.0.32/27 \
  --gateway 10.230.0.1 "$CORE" >/dev/null || exit 1
docker network create "$OUT" >/dev/null || exit 1
docker volume create "$VOL" >/dev/null || exit 1
docker run -d --name "$EGRESS" --network "$OUT" --memory 256m --cap-drop ALL \
  --cap-add SETUID --cap-add SETGID --security-opt no-new-privileges:true \
  -v "$VOL:/etc/squid/coder-acl" "$IMAGE" >/dev/null || exit 1
docker network connect --ip 10.230.0.2 "$CORE" "$EGRESS" || exit 1

ca_args=()
[ -n "${CODER_FENCE_CA:-}" ] && ca_args=(-v "$CODER_FENCE_CA:/ca.crt:ro")

# curl from a client at $1 through the proxy; prints the HTTP code (000 for a refused
# tunnel: with ssl-bump on the port, Squid answers a denied CONNECT 200 and then closes
# the TLS it peeked, so a CONNECT refusal shows as a failed handshake, not a 403).
via() {
  local ip="$1"; shift
  local ca=()
  [ -n "${CODER_FENCE_CA:-}" ] && ca=(--cacert /ca.crt)
  docker run --rm --network "$CORE" --ip "$ip" "${ca_args[@]}" "$CURL_IMAGE" \
    -s -o /dev/null -m 20 -w '%{http_code}' "${ca[@]}" -x http://10.230.0.2:3128 "$@"
}

# Whether the access log shows a tunnel/fetch that actually reached a server for $1 $2.
reached() {
  docker exec "$EGRESS" cat /var/log/squid/access.log \
    | grep -F " $1 " | grep -F "$2" | grep -vq -e TCP_DENIED -e NONE_NONE -e 'dst=-'
}

# How many tunnels/fetches for $1 $2 reached a server, for a client that reached it before.
reach_count() {
  docker exec "$EGRESS" cat /var/log/squid/access.log \
    | grep -F " $1 " | grep -F "$2" | grep -v -e TCP_DENIED -e NONE_NONE -e 'dst=-' | wc -l
}

acl() { docker exec -i "$EGRESS" coder-acl set "$1"; }

for _ in $(seq 1 30); do
  docker exec "$EGRESS" test -f /run/squid/squid.pid && break
  sleep 1
done
sleep 2

# --- A fresh volume is deny ------------------------------------------------------------
[ "$(docker exec "$EGRESS" cat /etc/squid/coder-acl/state)" = deny ] \
  && ok "fresh volume state is deny" || bad "fresh volume state is not deny"

dyn=$(docker run --rm --network "$CORE" --entrypoint hostname "$CURL_IMAGE" -i | tr -d ' ')
octet="${dyn##*.}"
if [ "${dyn%.*}" = 10.230.0 ] && [ "$octet" -ge 32 ] && [ "$octet" -le 63 ]; then
  ok "a dynamic coder_core address comes from .32/27 ($dyn)"
else
  bad "a dynamic coder_core address is outside .32/27 ($dyn)"
fi

code=$(via "$GW_IP" http://example.com/)
[ "$code" = 403 ] && ok "deny: gateway plain http refused" || bad "deny: gateway http got $code"
code=$(via "$GW_IP" https://github.com/)
reached "$GW_IP" "github.com:443" && bad "deny: gateway reached github ($code)" \
  || ok "deny: gateway CONNECT refused"

# --- While denied, the api reaches only the lookup -----------------------------------------
check_api() {
  local code
  code=$(via "$API_IP" https://cloudflare.com/cdn-cgi/trace)
  [ "$code" = 200 ] && ok "$1: api lookup works" || bad "$1: api lookup got $code"
  via "$API_IP" https://github.com/ >/dev/null
  reached "$API_IP" "github.com:443" && bad "$1: api reached github" || ok "$1: api github refused"
  code=$(via "$API_IP" http://cloudflare.com/cdn-cgi/trace)
  [ "$code" = 403 ] && ok "$1: api plain-http lookup refused" || bad "$1: api http got $code"
  via "$API_IP" --connect-to cloudflare.com:443:github.com:443 https://github.com/ >/dev/null
  reached "$API_IP" "sni=github.com" && bad "$1: api reached another SNI" \
    || ok "$1: api other SNI refused"
}
check_api deny

# --- Input is validated ---------------------------------------------------------------
printf 'http_access allow all\n' | acl public_ips 2>/dev/null
[ $? = 2 ] && ok "a non-address line is refused" || bad "a non-address line was taken"
printf 'example.com\n' | acl owner_suffixes 2>/dev/null
[ $? = 2 ] && ok "a suffix without a leading dot is refused" || bad "a bare suffix was taken"
printf 'opened\n' | acl state 2>/dev/null
[ $? = 2 ] && ok "an unknown state is refused" || bad "an unknown state was taken"
printf '10.230.0.3 web\n' | acl modes 2>/dev/null
[ $? = 2 ] && ok "a mode for an address outside the gateways is refused" \
  || bad "a mode for the api's address was taken"
printf '10.230.0.41 code github.com\nhttp_access allow all\n' | acl modes 2>/dev/null
[ $? = 2 ] && ok "a mode line that is Squid syntax is refused" || bad "an injected line was taken"

# --- Open: public reach, owner refusals ------------------------------------------------
printf '.example.org\n' | acl owner_suffixes || bad "owner_suffixes write failed"
printf '93.184.215.14\n' | acl public_ips || bad "public_ips write failed"
printf 'open\n' | acl state || bad "state write failed"
printf '%s web\n%s code github.com .githubusercontent.com\n%s off\n' \
  "$GW_IP" "$CODE_IP" "$OFF_IP" | acl modes || bad "modes write failed"
sleep 1

code=$(via "$GW_IP" https://github.com/)
[ "$code" = 200 ] && ok "open: gateway reaches github" || bad "open: gateway github got $code"
code=$(via "$GW_IP" http://www.example.org/)
[ "$code" = 403 ] && ok "open: owner name (http) refused" || bad "open: owner http got $code"
via "$GW_IP" https://example.org/ >/dev/null
reached "$GW_IP" "example.org:443" && bad "open: owner name reached" || ok "open: owner CONNECT refused"
via "$GW_IP" --connect-to www.example.org:443:github.com:443 https://www.example.org/ >/dev/null
reached "$GW_IP" "sni=www.example.org" && bad "open: owner SNI reached" || ok "open: owner SNI refused"
via "$GW_IP" https://cloudflare-ech.com/ >/dev/null
reached "$GW_IP" "sni=cloudflare-ech.com" && bad "open: ECH outer reached" || ok "open: ECH outer refused"
via "$GW_IP" https://1.1.1.1/ >/dev/null
reached "$GW_IP" "1.1.1.1:443" && bad "open: IP literal reached" || ok "open: IP-literal CONNECT refused"
code=$(via "$GW_IP" http://1.1.1.1/)
[ "$code" = 403 ] && ok "open: IP-literal http refused" || bad "open: IP literal http got $code"
code=$(via "$GW_IP" http://10.0.0.1/)
[ "$code" = 403 ] && ok "open: non-public refused" || bad "open: non-public got $code"
code=$(via "$GW_IP" http://api:8000/)
[ "$code" = 403 ] && ok "open: compose name refused" || bad "open: compose name got $code"
code=$(via "$GW_IP" http://10.230.0.2:3128/squid-internal-mgr/info)
[ "$code" = 403 ] && ok "open: cache manager refused" || bad "open: cache manager got $code"
line=$(docker run --rm --network "$CORE" --ip "$GW_IP" --entrypoint sh "$CURL_IMAGE" -c \
  'printf "GET cache_object://coder-egress/info HTTP/1.0\r\n\r\n" | nc -w 5 10.230.0.2 3128 | head -n 1')
case "$line" in
  *" 403 "*) ok "open: cache_object refused" ;;
  *) bad "open: cache_object got: ${line:-nothing}" ;;
esac
# The api once open (Coder's web_fetch leaves from it, C3): a public site, never the owner's.
code=$(via "$API_IP" https://cloudflare.com/cdn-cgi/trace)
[ "$code" = 200 ] && ok "open: api lookup works" || bad "open: api lookup got $code"
code=$(via "$API_IP" https://github.com/)
[ "$code" = 200 ] && ok "open: api reaches github" || bad "open: api github got $code"
code=$(via "$API_IP" http://www.example.org/)
[ "$code" = 403 ] && ok "open: api owner name refused" || bad "open: api owner name got $code"
via "$API_IP" --connect-to www.example.org:443:github.com:443 https://www.example.org/ >/dev/null
reached "$API_IP" "sni=www.example.org" && bad "open: api owner SNI reached" \
  || ok "open: api owner SNI refused"
code=$(via "$API_IP" http://1.1.1.1/)
[ "$code" = 403 ] && ok "open: api IP literal refused" || bad "open: api IP literal got $code"
code=$(via "$API_IP" http://api:8000/)
[ "$code" = 403 ] && ok "open: api compose name refused" || bad "open: api compose name got $code"

# --- Modes ---------------------------------------------------------------------------------
code=$(via "$CODE_IP" https://github.com/)
[ "$code" = 200 ] && ok "code: github reached" || bad "code: github got $code"
code=$(via "$CODE_IP" http://example.com/)
[ "$code" = 403 ] && ok "code: a host off the list (http) refused" || bad "code: example.com got $code"
via "$CODE_IP" https://example.com/ >/dev/null
reached "$CODE_IP" "example.com:443" && bad "code: a host off the list reached" \
  || ok "code: a host off the list (CONNECT) refused"
via "$CODE_IP" --connect-to example.com:443:github.com:443 https://example.com/ >/dev/null
reached "$CODE_IP" "sni=example.com" && bad "code: an SNI off the list reached" \
  || ok "code: an SNI off the list refused"
via "$CODE_IP" https://www.example.org/ >/dev/null
reached "$CODE_IP" "example.org:443" && bad "code: owner name reached" || ok "code: owner still refused"
for ip in "$OFF_IP" "$NONE_IP"; do
  code=$(via "$ip" http://example.com/)
  [ "$code" = 403 ] && ok "$ip: http refused" || bad "$ip: http got $code"
  via "$ip" https://github.com/ >/dev/null
  reached "$ip" "github.com:443" && bad "$ip: reached github" || ok "$ip: CONNECT refused"
done
# The gate still wins over every list.
printf 'deny\n' | acl state || bad "state write failed"
sleep 1
code=$(via "$GW_IP" http://neverssl.com/)
[ "$code" = 403 ] && ok "deny: a Web gateway is refused" || bad "deny: Web gateway got $code"
before=$(reach_count "$CODE_IP" "github.com:443")
via "$CODE_IP" https://github.com/ >/dev/null
[ "$(reach_count "$CODE_IP" "github.com:443")" = "$before" ] \
  && ok "deny: a Code gateway is refused" || bad "deny: a Code gateway reached github"
before=$(reach_count "$API_IP" "github.com:443")
via "$API_IP" https://github.com/ >/dev/null
[ "$(reach_count "$API_IP" "github.com:443")" = "$before" ] \
  && ok "deny: the api is refused again" || bad "deny: the api reached github"
printf 'open\n' | acl state || bad "state write failed"
printf '%s web\n' "$GW_IP" | acl modes || bad "modes write failed"
sleep 1
code=$(via "$CODE_IP" http://github.com/)
[ "$code" = 403 ] && ok "a gateway dropped from the lists is refused" \
  || bad "a dropped gateway got $code"

# --- Back to deny ------------------------------------------------------------------------
printf 'deny\n' | acl state || bad "state write failed"
sleep 1
code=$(via "$GW_IP" http://neverssl.com/)
[ "$code" = 403 ] && ok "deny again: gateway refused" || bad "deny again: gateway got $code"

exit "$fail"
