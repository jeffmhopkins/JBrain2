---
name: read_appointment
version: 2
permission: read
params:
  type: object
  properties:
    show:
      type: boolean
      description: Default true posts the appointment card; false returns only the text to you.
    appointment_id:
      type: string
      description: The id of the appointment to read (from read_appointments).
  required: [appointment_id]
---
Read one of the owner's appointments by id, in full — its time, status, location,
recurrence, and attendees. Returns a not-in-scope message if no such appointment
is visible in this session. Read-only: an appointment is projected from the
owner's notes (the sole source of truth), so changes are proposed, not written
here.
