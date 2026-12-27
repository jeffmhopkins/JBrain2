---
name: camera_look
version: 3
permission: web
cost_class: standard
params:
  type: object
  properties:
    show:
      type: boolean
      description: Default true posts the still; false keeps it out of the chat.
    camera:
      type: string
      description: The camera, by the name the owner gave it in Settings ("Porch", "Garage"). Omit it when there is only one; with several, omitting it lists them.
  required: []
---
Take a still from one of the owner's pan/tilt cameras on the home network, right now,
and keep it as a chat image. Use it when the owner asks what a camera sees ("look out
the porch camera", "is the car in the driveway?").

When you can see pictures the still comes back attached; otherwise hand its image_id to
analyze_image. The owner sees the still as a card, unless you pass `show: false`. To point
the camera somewhere else first, use camera_move (with look_after to get a still in the
same call).

If no cameras are set up, say the owner adds them in Device settings → Cameras. An
unknown or missing name lists the cameras that are set up.
