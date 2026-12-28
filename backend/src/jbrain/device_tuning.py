"""The numbers the phone and watch apps are tuned by, sent by the box
(docs/plans/ANDROID_APP_PLAN.md design change 10; owner 2026-12-24: "I really don't want to be
sitting here updating the Android app every single time"). Each app holds the same names with the
same values built in, and bounds of its own, so this module only ever changes how an app behaves
within limits the app accepts: a value out of bounds, of the wrong kind or missing falls back to
the app's own. Changing one is a server change, shipped by Ops → Update with no new app build.

A value is a number or a list of words. Names are `area.what_unit`."""

from typing import Final

Value = int | float | list[str]

PHONE: Final[dict[str, Value]] = {
    # Location (android SamplingPolicy, FixGate, LocationService).
    "location.moving_interval_ms": 5_000,
    "location.still_interval_ms": 15 * 60_000,
    "location.enter_moving_m": 30.0,
    "location.still_radius_m": 20.0,
    "location.still_after_ms": 5 * 60_000,
    "location.wake_settle_ms": 60_000,
    "location.max_accuracy_m": 50,
    "location.flush_ms": 60_000,
    "location.retry_ms": 2 * 60_000,
    "location.drain_ms": 100_000,
    "location.heartbeat_ms": 15 * 60_000,
}

WATCH: Final[dict[str, Value]] = {
    # A talk (android/watch Talking, Endpointer, WatchSettings.Mic).
    "talk.quiet_ms": 20_000,
    "talk.thanks": [
        "thanks",
        "thank you",
        "cheers",
        "bye",
        "goodbye",
        "thats all",
        "thats it",
        "thanks thats all",
        "thank you thats all",
        "thats all thanks",
        "thats all thank you",
    ],
    "talk.hold_frames": 40,
    "talk.hold_max_frames": 140,
    # The speech bars for each Mic setting: times the room's level to begin and to keep going, the
    # least each may be, and the gain on what is sent.
    "mic.low.begin": 3.2,
    "mic.low.keep": 1.8,
    "mic.low.min_begin": 180.0,
    "mic.low.min_keep": 110.0,
    "mic.low.gain": 1,
    "mic.medium.begin": 2.0,
    "mic.medium.keep": 1.4,
    "mic.medium.min_begin": 150.0,
    "mic.medium.min_keep": 100.0,
    "mic.medium.gain": 2,
    "mic.high.begin": 1.6,
    "mic.high.keep": 1.25,
    "mic.high.min_begin": 120.0,
    "mic.high.min_keep": 85.0,
    "mic.high.gain": 3,
}
