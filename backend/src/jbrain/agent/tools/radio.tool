---
name: radio
version: 1
permission: web
params:
  type: object
  properties:
    action:
      type: string
      enum: [listen, stop, aprs_on, aprs_off]
      description: listen tunes a radio for the owner to hear; stop releases the one they are listening on; aprs_on and aprs_off start and stop APRS packet logging.
    frequency_mhz:
      type: number
      description: For listen (required) and aprs_on (default 144.39, the North American APRS channel). In MHz — e.g. 99.3 FM, 162.55 NOAA weather, 146.94 a ham repeater.
    mode:
      type: string
      description: "For listen: wbfm | fm | nfm | am | usb | lsb. Omit it: broadcast FM (88-108) gets wbfm and everything else narrowband fm, right almost always."
  required: [action]
examples:
  - {action: listen, frequency_mhz: 99.3}
  - {action: aprs_on}
---
The owner's radio (an RX-only SDR on the box).

- **listen** — "put on 99.3", "listen to the weather radio". It puts a RADIO ICON in the
  owner's composer: their tuner to retune, hear it, see the signal and release it. Say what
  you tuned in one line and point at the icon; don't narrate settings or offer to retune in
  words. You cannot hear the audio and nothing is recorded or transcribed.
- **stop** — release the radio they are listening on. It stops listening only: APRS logging
  and the spectrum each have their own switch, so if nothing was listening it names what
  holds a radio; ask which to turn off. The icon disappears when it worked.
- **aprs_on / aprs_off** — APRS packet logging takes a radio until it is turned off (another
  radio, if any, stays free); off never stops a listening session. Safe to repeat. Report
  the state this returns, never assume it worked. What was heard is `aprs_recent`.

Each job holds its own radio. A refusal names the radio and the job holding it (listening,
logging APRS, or watching the spectrum): say which, since another radio may be free, and let
the owner decide. It is not an error to retry.
