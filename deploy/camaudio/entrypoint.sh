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
# Only what door talk and the cast live view use. go2rtc's README: whoever holds the API can
# add a source, and exec/echo/expr sources run anything, so those modules are left out and
# exec (which ffmpeg sources run through) may start ffmpeg alone.
app:
  modules: [api, ws, http, rtsp, mp4, mjpeg, hls, exec, ffmpeg]
exec:
  allow_paths: [ffmpeg]
api:
  listen: ":1984"
  username: "jbrain"
  password: "$PASSWORD"
  # The loopback publish (compose) reaches the API from the host; without this a request
  # from localhost would skip the password.
  local_auth: true
  origin: ""
  # No web UI, /api/config (which shows the password), restart, exit or log.
  allow_paths:
    - /api
    - /api/streams
    - /api/ws
    - /api/frame.jpeg
    - /api/frame.mp4
    - /api/stream.mp4
    - /api/stream.mjpeg
    # HLS, the one format a Chromecast's Default Media Receiver plays (cast's live view).
    - /api/stream.m3u8
    - /api/hls/playlist.m3u8
    - /api/hls/segment.ts
    - /api/hls/init.mp4
    - /api/hls/segment.m4s
rtsp:
  # Unpublished, but the host reaches a container's bridge address, and every camera
  # (indoor ones too) is restreamed here: the same password as the API.
  listen: ":8554"
  username: "jbrain"
  password: "$PASSWORD"
webrtc:
  listen: ""
srtp:
  listen: ""
log:
  # Higher levels print sources, which carry the cameras' passwords, into the logs a debug
  # token can read.
  level: error
streams: {}
YAML
exec go2rtc -config "$CONFIG"
