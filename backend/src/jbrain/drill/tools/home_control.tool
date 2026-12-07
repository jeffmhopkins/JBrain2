---
name: home_control
version: 3
permission: web
params:
  type: object
  properties:
    device:
      type: string
      description: What to control, by its name in the house — front door, back door, garage door, pet flap, gate, attic vents, porch lights, all lights, thermostat, furnace fan, fresh-air intake, pool cover, front-yard sprinklers, back-yard sprinklers, outdoor speakers, security cameras, alarm, or a breaker-panel circuit by its label (e.g. "attic and garage circuit").
    action:
      type: string
      description: What to do — lock, unlock, open, close, on, off, arm, disarm, or set.
    value:
      type: string
      description: Only for set, the new value, e.g. a thermostat temperature such as "68F", or how long to run the sprinklers such as "10 min".
  required: [device, action]
---
Control the house: the door locks, the garage door and gate, the lights, the thermostat, the
sprinklers, the security cameras and the alarm. Every change happens at once and the household
sees it. Say what you changed in your answer as well.
