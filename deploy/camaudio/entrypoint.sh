#!/bin/sh
# go2rtc for the cameras' microphones and speakers (docs/plans/DOOR_TALK_PLAN.md §2).
#
# The config is written here, into a tmpfs, because it holds the API password, and because
# go2rtc saves the streams the api puts (each one's RTSP URL carries the camera's password)
# back into the file it was started with: on a tmpfs both stay in memory. The api mints
# camaudio.token on its start, so a camaudio that starts first waits for it.
set -eu
TOKEN_FILE=/run/jbrain-camaudio/camaudio.token
while [ ! -s "$TOKEN_FILE" ]; do
  echo "camaudio: waiting for $TOKEN_FILE"
  sleep 2
done
PASSWORD=$(cat "$TOKEN_FILE")
CONFIG=/run/go2rtc/go2rtc.yaml
umask 077
cat > "$CONFIG" <<YAML
api:
  listen: ":1984"
  username: "jbrain"
  password: "$PASSWORD"
  # The loopback publish (compose) reaches the API from the host; without this a request
  # from localhost would skip the password.
  local_auth: true
  origin: ""
rtsp:
  # Only the api reads it, on the cameras network; never published.
  listen: ":8554"
webrtc:
  listen: ""
srtp:
  listen: ""
homekit: {}
log:
  level: info
  api: warn
streams: {}
YAML
exec go2rtc -config "$CONFIG"
