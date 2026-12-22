---
name: camera_move
version: 1
permission: web
side_effecting: true
cost_class: standard
params:
  type: object
  properties:
    camera:
      type: string
      description: The camera, by the name the owner gave it in Settings. Omit it when there is only one; with several, omitting it lists them.
    action:
      type: string
      description: 'nudge: turn a little in `direction`. goto: point at pan_pct/tilt_pct. home: back to its home view. where: say where it points, without moving.'
    direction:
      type: string
      description: For nudge, which way to turn — left, right, up or down.
    amount_pct:
      type: number
      description: For nudge, how far, in percent of the camera's whole travel on that axis (1-100, default 10). About 3 is a small adjustment; 25 is a big swing.
    pan_pct:
      type: number
      description: For goto, the side-to-side position, 0 to 100 percent of the travel. Leave it out to keep the current pan.
    tilt_pct:
      type: number
      description: For goto, the up-and-down position, 0 to 100 percent of the travel. Leave it out to keep the current tilt.
    look_after:
      type: boolean
      description: Also take a still once the camera stops (default false), so you see the new view in the same call.
  required: [action]
---
Point one of the owner's pan/tilt cameras on the home network: nudge it left, right, up
or down, send it to a position, send it home, or ask where it points. Positions are
percent of each axis's travel, 0 to 100; the camera stops at its ends, so a nudge past
one says it is already as far as it goes.

Moving a camera only changes where it looks and the next move undoes it, so do it when
the owner asks you to look around ("pan left a bit", "look at the gate") without asking
first. Pass look_after=true to see the new view, or follow with camera_look.

Every answer says where the camera now points, as pan and tilt percent. If no cameras
are set up, say the owner adds them in Settings → Devices → Cameras.
