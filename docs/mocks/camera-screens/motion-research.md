# Motion alerts and zones: what the camera and the box can do

> **Status:** Research for the motion mocks (`motion-*.html`) · **Last verified:** 2026-12-22

The ask: jerv should not stare at every frame. Something cheap should notice motion, something
small should say what moved and where, and only the events that match a rule should wake jerv
with the still. This note keeps to the facts that decide how to build it.

## What Thingino gives us on a T31 Pan v3

1. **Motion detection runs on the camera, but it is coarse.** Thingino's stable builds use the
   Prudynt streamer, whose `motion` block has `sensitivity`, `cooldown_time` (default 5 s),
   `debounce_time`, `min_time`, `monitor_stream` (0 or 1), `skip_frame_count`, and **rectangle
   ROIs** (`roi_0_x/y`, `roi_1_x/y`, `roi_count`). It is the Ingenic IVS motion grid: it says
   "something changed", never what. No polygons, no ignore areas, no object classes.
   [prudynt.cfg.example](https://raw.githubusercontent.com/gtxaspec/prudynt-t/master/prudynt.cfg.example),
   [Features wiki](https://github-wiki-see.page/m/themactep/thingino-firmware/wiki/Features)
2. **On motion it runs a script that can tell the box.** `/sbin/motion` dispatches to the
   enabled `send2*` targets: webhook (raw JSON POST for text, multipart with a snapshot),
   MQTT (`/usr/sbin/send2mqtt`, topics under `cameras/<hostname>/`), ntfy, Telegram, email,
   FTP. "Motion Guard" must be on. A June 2025 fix was needed for the default MQTT payload,
   and the webhook's multipart upload needed hand edits for ntfy, so the exact wire is a
   W2 check on the real camera, like the motor CGI.
   [MQTT wiki](https://github-wiki-see.page/m/themactep/thingino-firmware/wiki/MQTT),
   [users manual](https://github.com/WLTB-Gino/thingino-users-manual/blob/main/manual.md),
   [send2webhook and ntfy](https://blog.chobble.com/blog/24-12-05-thingino-camera-send-to-ntfy/)
3. **Motion is muted while the motors move.** The motors daemon publishes
   `/run/motors-active` and motion events are suppressed during a move, so jerv turning the
   camera does not set off an alert by itself. (Community manual; verify in W2.)
   [users manual](https://github.com/WLTB-Gino/thingino-users-manual/blob/main/manual.md)
4. **Two RTSP streams.** `rtsp://<ip>:554/ch0` (main, 1920x1080 default) and `/ch1`
   (sub, **640x360** default, up to 25 fps). The sub stream is what a box-side detector
   should read: small enough to decode continuously for two cameras on the CPU.
   [prudynt.cfg.example](https://raw.githubusercontent.com/gtxaspec/prudynt-t/master/prudynt.cfg.example)
5. **ONVIF has motion events and PTZ presets.** Thingino's ONVIF server offers motion event
   notifications (PullPoint, digest auth required) and maps the camera's saved positions
   (`motors.presets` in `/etc/thingino.json`, the first one being where it parks on boot) to
   ONVIF `PresetToken_<id>`. ONVIF events from cheap cameras are often flaky in practice
   (Home Assistant reports for other brands), so treat them as a fallback, not the spine.
   [users manual](https://github.com/WLTB-Gino/thingino-users-manual/blob/main/manual.md),
   [HA forum](https://community.home-assistant.io/t/onvif-camera-motion-detection-for-automation/647118)
6. **No object detection on a T31.** On-camera YOLO exists only in the next-gen Raptor
   streamer (dev builds) on chips with a neural unit (T40/T41); the T31 has a SIMD unit,
   not an NNA. Person/vehicle/animal/package has to happen on the box.
   [Raptor](https://github.com/gtxaspec/raptor),
   [thingino-accel (T41)](https://awesome.ecosyste.ms/projects/github.com%2Fopensensor%2Fthingino-accel)

## What the box should do (the Frigate pattern)

7. **Motion first, objects only where it moved.** Frigate decodes the low-res sub stream,
   finds motion boxes by frame differencing, and runs the object model only on those regions.
   That is the cheap first stage with no model at all.
   [Frigate pipeline](https://docs.frigate.video/frigate/video_pipeline)
8. **Zones are polygons tested at the object's feet.** A zone hit is the bottom-center of the
   box, held for a few frames (`inertia`), optionally for a minimum time (`loitering_time`);
   each zone lists which objects count; alerts can require a zone. Frigate warns against
   over-masking: "ignore" should mostly be motion masks (sky, timestamp, a road) and object
   filters, while "only tell me about this spot" is a required zone.
   [zones](https://docs.frigate.video/configuration/zones),
   [masks](https://docs.frigate.video/configuration/masks)
9. **PTZ: zones are per-position, with a return-home.** Frigate's autotracker returns the
   camera to a firmware preset (`return_preset`, default home) after a timeout, pauses
   detection while the scene shifts, and keeps zones in frame coordinates. So zones only mean
   something at the position they were drawn at.
   [autotracking](https://docs.frigate.video/configuration/autotracking)
10. **Detector size on this box.** The box is an AMD Strix Halo; the iGPU belongs to Gufo
    and ComfyUI. Frigate recommends YOLOv9 (ONNX/OpenVINO/ROCm) and calls its plain CPU
    detector "not recommended"; users report ~18-30 ms per 320x320 frame for YOLOv9-t /
    YOLO-NAS on small iGPUs, and an AMD user advises OpenVINO on the CPU rather than the GPU.
    Only motion regions go to the model, a few frames per event, so a 320-px tiny model on
    the CPU (OpenVINO or ONNX Runtime) fits without touching the GPU. COCO covers person,
    car/truck/motorbike/bicycle, cat/dog/bird; **package is not a COCO class** (Frigate+ adds
    it with its own model), so "package" needs a second small model or a jerv look.
    Check licences when picking weights: Ultralytics YOLOv8/11 are AGPL, YOLOv9 is GPL-3,
    YOLOX and D-FINE are Apache-2.0.
    [detectors](https://docs.frigate.video/configuration/object_detectors),
    [YOLOv9t on N97](https://yanghu.github.io/posts/frigate-yolov9t-openvino/),
    [AMD discussion](https://github.com/blakeblackshear/frigate/discussions/19181)

## What that means for the design

- **Thingino's motion events are usable only as a doorbell**, not as the filter: rectangles,
  no classes, a wire still to verify. The plan's spine is box-side: read `ch1`, difference
  frames inside the watch zones minus the ignore zones, run a tiny CPU detector on motion
  regions, apply each zone's rules, and only then wake jerv with one still. A camera-side
  webhook can stay an optional "low power" trigger to start reading the stream.
- **Ignore zones are motion masks; watch zones are required zones** with per-zone objects,
  hours, linger time and action (wake jerv / notify only / log).
- **Zones belong to a saved view.** Each camera gets a *watch view* (a saved view, mapped to
  the camera's preset 1 so it also parks there on boot). Detection runs only while the
  camera sits within a small tolerance of a view that has zones; when jerv or the owner aims
  it away, alerts pause with a visible banner and the camera returns to the watch view after
  N idle minutes. Motion is already muted during moves on the camera side.
- **Package** gets a jerv look (one still, one question) rather than a second model until one
  proves worth it; every other class is the detector's.
- The owner's phone already gets self-hosted notifications (`jbrain.notify`, SSE to the
  native app, no FCM). It carries title/body/ref only, so a thumbnail on the lock screen
  needs an image ref added.
