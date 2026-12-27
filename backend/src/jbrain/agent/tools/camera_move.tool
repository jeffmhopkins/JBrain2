---
name: camera_move
version: 4
permission: web
side_effecting: true
cost_class: standard
params:
  type: object
  properties:
    show:
      type: boolean
      description: With look_after, default true posts the still; false keeps it out of the chat.
    camera:
      type: string
      description: The camera, by the name the owner gave it in Settings. Omit it when there is only one; with several, omitting it lists them.
    action:
      type: string
      description: 'nudge: turn a little in `direction`. goto: point at pan_pct/tilt_pct. view: point at a view the owner saved, by `view`. save_view: save where it points now as a view named `view`. home: back to its home position. where: say where it points, without moving.'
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
    view:
      type: string
      description: For action view, the saved view's name ("the gate", "driveway"); left out, or a wrong name, lists the camera's saved views. For save_view, the name to save it under.
    watch:
      type: boolean
      description: For save_view, also make it the camera's watch view, the one motion alerts are drawn against (default false).
    look_after:
      type: boolean
      description: Also take a still once the camera stops (default false), so you see the new view in the same call.
  required: [action]
---
Point one of the owner's pan/tilt cameras on the home network: nudge it left, right, up
or down, send it to a position or to a view the owner saved by name, send it home, or ask
where it points. Positions are percent of each axis's travel, 0 to 100; the camera stops
at its ends, so a nudge past one says it is already as far as it goes. When the owner
names a place the camera has a saved view for ("look at the gate"), use action view; when
the owner asks to remember where it points ("save this as the gate"), use save_view.

Moving a camera only changes where it looks and the next move undoes it, so do it when
the owner asks you to look around ("pan left a bit", "look at the gate") without asking
first. Pass look_after=true to see the new view, or follow with camera_look.

Every answer says where the camera now points, as pan and tilt percent, and the saved
view it is at, if any. Every look and move is kept in the owner's camera log. If no cameras
are set up, say the owner adds them in Device settings → Cameras.
