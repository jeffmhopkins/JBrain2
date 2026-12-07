---
name: house_sensors
version: 2
permission: web
params:
  type: object
  properties:
    sensor:
      type: string
      description: Which sensors to read — all, doors, windows, motion, air, temperature, power, water, radio (the rooftop antenna and magnetometer), or weather (the roof station's light level, wind speed and direction, and rain total).
    history:
      type: string
      description: Optional. How far back to read the logged readings, e.g. 1h or 6h. Without it, the current state.
  required: [sensor]
---
Read the house's own sensors: the door and window contacts, the motion sensors, indoor air
quality, temperatures, the power and water meters, the rooftop radio antenna and magnetometer,
and the roof weather station (light in lux, wind in mph, rain accumulated today in inches).
Every sensor logs its readings, so history returns them over the time asked for. Each reading
comes with when it last changed.
