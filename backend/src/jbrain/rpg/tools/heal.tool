---
name: heal
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: The Traveller being healed.
    why:
      type: string
      description: 'What heals them: first aid, surgery, a day of care, rest.'
    points:
      type: integer
      description: 'Points of wounds restored, spread over the hurt characteristics. First aid
        and surgery restore the Effect of a Medic check (call for it first); medical care and
        natural healing follow the rules.'
    rest:
      type: boolean
      description: 'Optional: an hour''s rest, which clears all stun damage.'
  required:
  - seat
  - why
---
Restore a Traveller's lost characteristic points or clear their stun. The engine applies it.
