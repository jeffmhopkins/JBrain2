"""jpanel's addressing, and the coupling that decides whether a panel is reachable at all.

The routes themselves are exercised against real Postgres in
`tests/integration/test_jpanel_message_rls.py`, where the policies live. What is worth testing
without a database is the one piece of pure logic the whole feature hangs off: turning a
principal's LABEL into the name a four-year-old hears, because panels are ordinary `device_key`
principals and that label is the only thing marking one.
"""

import inspect
import re
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute

from jbrain.api import endpoint as endpoint_api
from jbrain.api import jpanel


class TestDisplayName:
    def test_a_named_panel_keeps_its_name(self) -> None:
        assert jpanel._display_name("panel Quorra") == "Quorra"
        assert jpanel._display_name("panel  Rae ") == "Rae"

    def test_an_unnamed_panel_is_still_sayable(self) -> None:
        """A four-year-old told "a message from the other one" at least knows a message
        arrived. An empty name would draw a pop-up from nobody."""
        assert jpanel._display_name("room endpoint panel") == "the other one"
        assert jpanel._display_name("panel") == "the other one"

    def test_the_label_the_flash_route_actually_writes_is_one_this_understands(self) -> None:
        """THE COUPLING, AND IT IS A ROUND TRIP NOW RATHER THAN A REGEX.

        A panel is reachable only if its label matches what the addressing looks for, and the
        label is written somewhere else entirely — `/flash`, in `endpoint.py`. The first cut
        matched `label LIKE 'panel%'` and therefore silently lost every unit flashed WITHOUT a
        name, because that branch writes "room endpoint panel": the panel would enroll, poll,
        and simply never be addressable, with nothing anywhere saying why.

        This test used to read that expression out of `endpoint.py` with a regular expression,
        which was the best available check while the two modules each spelled the convention
        out. They no longer do — `jpanel` imports `panel_label`/`panel_display_name` rather
        than restating them — so the two halves are now the same symbols and what is worth
        asserting is that they compose: whatever `/flash` writes, the addressing reads back.
        """
        # The named branch, and the unnamed one, through the pair as the routes use them.
        assert jpanel._display_name(endpoint_api.panel_label("Quorra")) == "Quorra"
        assert jpanel._display_name(endpoint_api.panel_label("")) == "the other one"
        assert endpoint_api.panel_label("") == jpanel._UNNAMED_LABEL
        # And `/flash` really does write it through that function rather than its own literal,
        # which is the one thing composing the pair here cannot prove.
        src = (
            Path(__file__).resolve().parents[2] / "src" / "jbrain" / "api" / "endpoint.py"
        ).read_text()
        assert "label = panel_label(name)" in src, (
            "/flash no longer labels a panel through `panel_label`; the convention has two "
            "definitions again and an unnamed unit can go unaddressable without anything saying so"
        )


class TestNameOf:
    def test_the_owner_is_dad(self) -> None:
        """Not "the owner", not a principal id: the word a child hears."""
        assert jpanel._name_of({}, "owner", None) == "Dad"

    def test_an_unknown_panel_still_gets_a_word(self) -> None:
        """A revoked or re-flashed panel leaves rows behind that still have to render. A name
        that resolves to nothing would put an empty string in a pop-up."""
        assert jpanel._name_of({}, "panel", "gone") == "the other one"

    def test_a_known_panel_is_named(self) -> None:
        assert jpanel._name_of({"p1": "Quorra"}, "panel", "p1") == "Quorra"


class TestMessageShape:
    def _row(
        self,
        sender_kind: str,
        sender_device: str | None,
        deliveries: int = 0,
        recipient_kind: str | None = None,
        recipient_device: str | None = None,
    ):
        from datetime import UTC, datetime

        return (
            "11111111-1111-1111-1111-111111111111",
            sender_kind,
            sender_device,
            recipient_kind or ("owner" if sender_kind == "panel" else "panel"),
            recipient_device if recipient_kind else (None if sender_kind == "panel" else "p1"),
            "hello",
            "voice",
            1500,
            datetime(2026, 9, 22, 12, 0, tzinfo=UTC),
            None,
            deliveries,
        )

    def test_direction_is_relative_to_the_owner(self) -> None:
        """ "in" and "out" are the PWA's axis, and the owner is the other end of MOST
        conversations he can see — so those two are decided by whether a panel sent it."""
        names = {"p1": "Quorra"}
        assert jpanel._row_to_message(self._row("panel", "p1"), names).direction == "in"
        assert jpanel._row_to_message(self._row("owner", None), names).direction == "out"

    def test_twin_to_twin_post_is_neither_in_nor_out(self) -> None:
        """THE CASE TWO VALUES COULD NOT EXPRESS, and it was reported as `in` — incoming to the
        OWNER. So the PWA drew a message from one four-year-old to the other with only its
        sender's name, exactly like one addressed to him, and its unplayed badge counted it as
        something HE had failed to deal with. The owner saw both: *"my pwa is showing messages
        between the girls ... make sure the pwa is correctly listing that it was tamsin to
        quorra, not kid to Dad."*

        `to_name` was already on the wire. Nothing said the message was not his, so nothing
        drew it."""
        names = {"p1": "Tamsin", "p2": "Quorra"}
        msg = jpanel._row_to_message(
            self._row("panel", "p1", recipient_kind="panel", recipient_device="p2"), names
        )
        assert msg.direction == "between"
        # Both ends named, so the PWA can say who it was actually between.
        assert (msg.from_name, msg.to_name) == ("Tamsin", "Quorra")

    def test_an_unplayed_message_reports_no_played_at(self) -> None:
        """`played_at is None` is the entire inbox query and the PWA's unplayed badge; a
        serialization that turned it into a string would make every message look heard."""
        msg = jpanel._row_to_message(self._row("panel", "p1"), {"p1": "Quorra"})
        assert msg.played_at is None
        assert msg.from_name == "Quorra"
        assert msg.to_name == "Dad"

    def test_a_message_the_box_gave_up_on_is_not_merely_waiting(self) -> None:
        """THE TWO LOOK IDENTICAL IN `played_at`, AND ONLY ONE MEANS SOMETHING IS WRONG.

        A message nobody has come to yet and a message the box has stopped trying to deliver are
        both `played_at IS NULL`. Without a way to tell them apart, a panel that cannot
        acknowledge — the §10.4cw failure — presents to the owner as a child who simply has not
        pressed the pop-up, which is the wrong thing to believe about your own children.

        `played_at` is deliberately NOT written when the box gives up: the row is unplayed
        because it IS unplayed, and stamping it would be the box telling the owner a lie."""
        waiting = jpanel._row_to_message(self._row("owner", None, deliveries=1), {"p1": "Quorra"})
        assert waiting.undelivered is False, "one try is a message waiting, not a failure"

        gave_up = jpanel._row_to_message(
            self._row("owner", None, deliveries=jpanel.JPANEL_MAX_DELIVERIES),
            {"p1": "Quorra"},
        )
        assert gave_up.undelivered is True
        assert gave_up.played_at is None, (
            "the box must never stamp played_at on a message nobody heard — that is a lie "
            "about his children, told to make a number tidy"
        )


class TestThePanelFacingRoutesAreWhereTheFirmwareLooks:
    """THE FIRMWARE HARDCODES THESE FOUR PATHS AND NOTHING ELSE COULD CATCH A MOVE.

    `firmware/main/jpanel_core.c` builds `<api>/jpanel/<path>` with `snprintf`. The engine is
    host-tested against a scripted box, but that box is the firmware's own idea of these routes,
    and the box cannot tell a panel it is knocking on the wrong door — a 404 from
    `GET /waiting` is indistinguishable from "nobody sent me anything", so the whole feature
    reads as merely quiet.

    That is not hypothetical. W3 was written against `JPANEL_PLAN.md` §3b, which put these
    under the device surface at `/api/endpoint/jpanel/*` beside `/endpoint/converse`; W2 had
    mounted them at `/api/jpanel/*` instead, and the mismatch survived a clean build, a green
    host suite and a byte-compared image. It was found by asking the live box.

    So the paths are pinned from this end, where a test can actually run, and the firmware
    comment names this test by name.
    """

    def test_the_four_panel_routes_keep_their_paths(self) -> None:
        # `routes` is typed as `BaseRoute`, which has neither `path` nor `methods` — only the
        # `APIRoute` subclass does. Narrowed rather than ignored, so a route type that really
        # has no path (a mount, a websocket) is skipped instead of crashing the pin.
        paths = {
            (route.path, method)
            for route in jpanel.router.routes
            if isinstance(route, APIRoute)
            for method in route.methods
            if method != "HEAD"
        }
        assert ("/jpanel/send", "POST") in paths
        assert ("/jpanel/waiting", "GET") in paths
        assert ("/jpanel/next", "GET") in paths
        assert ("/jpanel/played", "POST") in paths

    def test_the_firmware_builds_exactly_that_base(self) -> None:
        """Read out of the firmware, so the two cannot drift without one of them failing."""
        # parents[3] is the repo root — one further out than the backend-local reads above.
        src = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "jpanel_core.c"
        ).read_text(encoding="utf-8")
        assert '"/jpanel%s", path' in src, (
            "firmware/main/jpanel_core.c no longer builds /jpanel/<path>; "
            "the routes above moved with it or the panel is about to 404"
        )
        # And `link.c` puts every path under the api base, on both transports: the HTTPS fallback
        # appends it to the base, and the socket hands it to the box, which prefixes `/api`.
        link = (Path(__file__).resolve().parents[3] / "firmware" / "main" / "link.c").read_text(
            encoding="utf-8"
        )
        assert '"%s%s", s_cfg->api, r->path' in link
        assert '"/api" + req.path' in (
            Path(__file__).resolve().parents[2] / "src" / "jbrain" / "api" / "panel_ws.py"
        ).read_text(encoding="utf-8")
        # And the suffixes it passes to that helper. `/next` carries a query string — `?at=` names
        # which queued message to play — so it is pinned as a prefix, which is what the route
        # actually depends on: FastAPI matches the path and reads `at` as a parameter.
        for suffix in ('"/send?to=%s"', '"/waiting"', '"/next?at=%d"', '"/played"'):
            assert suffix in src, f"the firmware stopped asking for {suffix}"


class TestTheOwnerFacingRoutesAreWhereThePwaLooks:
    """THE SAME PIN, FOR THE OTHER CLIENT, AND FOR THE SAME REASON.

    The firmware spent a whole release calling `/api/endpoint/jpanel/*` — a path that does not
    exist — because it was written from a plan the backend had not followed. The PWA is the
    other client of these routes and hardcodes its URLs in exactly the same way, in a package
    with its own test runner that never imports this one.

    So the owner-facing paths are pinned from here too, against the TypeScript that calls
    them. The voice route is the one that matters most: it is newest, it takes a query
    parameter rather than a body field, and a 404 on it looks to a parent like a recording
    that simply did not send."""

    def test_the_owner_routes_keep_their_paths(self) -> None:
        paths = {
            (route.path, method)
            for route in jpanel.router.routes
            if isinstance(route, APIRoute)
            for method in route.methods
            if method != "HEAD"
        }
        assert ("/jpanel/messages", "GET") in paths
        assert ("/jpanel/messages", "POST") in paths
        assert ("/jpanel/messages/audio", "POST") in paths
        assert ("/jpanel/messages/{message_id}/played", "POST") in paths
        assert ("/jpanel/messages/{message_id}/audio", "GET") in paths
        assert ("/jpanel/summary", "GET") in paths

    def test_the_pwa_calls_exactly_those(self) -> None:
        src = (
            Path(__file__).resolve().parents[3] / "frontend" / "src" / "api" / "client.ts"
        ).read_text(encoding="utf-8")
        assert '"/api/jpanel/messages"' in src, "the PWA stopped calling the list/send route"
        assert "/api/jpanel/messages/audio?to_device=" in src, (
            "the PWA no longer POSTs Dad's recording to /api/jpanel/messages/audio with a "
            "to_device query parameter — a parent would see a send that silently 404s"
        )
        assert "/api/jpanel/messages/${encodeURIComponent(id)}/played" in src
        assert "/api/jpanel/messages/${encodeURIComponent(id)}/audio" in src

    def test_the_pwa_sends_the_audio_format_the_panels_speak(self) -> None:
        """One audio format crosses this boundary, and the browser is what converts to it.

        `voiceMessage.ts` resamples to 16 kHz mono s16 before upload, because decoding a
        `MediaRecorder` blob (webm/opus in Chrome, mp4/aac in Safari) would mean a codec
        dependency in the api container for a job the recording browser can already do. If
        that constant drifts from `PANEL_RATE`, the panel plays Dad at the wrong speed."""
        src = (
            Path(__file__).resolve().parents[3] / "frontend" / "src" / "voiceMessage.ts"
        ).read_text(encoding="utf-8")
        assert f"export const PANEL_RATE = {jpanel.PANEL_RATE};" in src, (
            f"the PWA resamples to something other than {jpanel.PANEL_RATE} Hz — Dad would "
            "arrive on the panel at the wrong pitch and speed"
        )
        assert f"export const MAX_MESSAGE_MS = {jpanel.MAX_MESSAGE_MS:_};" in src, (
            "the PWA's recording cap no longer matches MAX_MESSAGE_MS, so a long message "
            "would be truncated on arrival with nothing said about it"
        )

    def test_a_full_panel_recording_is_one_the_box_accepts(self) -> None:
        """A3: the panel's recording cap must not exceed the box's `/send` cap.

        `/send` refuses anything over `MAX_MESSAGE_BYTES` with a 413, checked on the raw
        length, and a 413 is final on the panel — so a cap the box does not accept loses every
        long message a child records. 0.4.0's first cut had 35 s against 30."""
        src = (Path(__file__).resolve().parents[3] / "firmware" / "main" / "stream.h").read_text(
            encoding="utf-8"
        )
        m = re.search(r"^#define CAPTURE_MAX_MS (\d+)$", src, re.M)
        assert m, "firmware/main/stream.h no longer defines CAPTURE_MAX_MS"
        cap_ms = int(m.group(1))
        assert cap_ms <= jpanel.MAX_MESSAGE_MS, (cap_ms, jpanel.MAX_MESSAGE_MS)
        assert jpanel.PANEL_RATE * 2 * cap_ms // 1000 <= jpanel.MAX_MESSAGE_BYTES

    def test_capture_caps_pinned(self) -> None:
        """The skew pins of A3: the converse route holds a full capture, the panel's socket
        relay carries the largest send the box accepts, and the slack is half a second."""
        from jbrain.api import panel_ws

        src = (Path(__file__).resolve().parents[3] / "firmware" / "main" / "stream.h").read_text(
            encoding="utf-8"
        )
        m = re.search(r"^#define CAPTURE_MAX_MS (\d+)$", src, re.M)
        assert m
        cap_ms = int(m.group(1))
        assert cap_ms * 32 <= endpoint_api.PANEL_AUDIO_MAX
        assert panel_ws.MAX_BODY > endpoint_api.PANEL_AUDIO_MAX
        assert panel_ws.MAX_BODY > jpanel.MAX_SEND_BYTES
        assert jpanel.MAX_SEND_BYTES - jpanel.MAX_MESSAGE_BYTES == jpanel.PANEL_RATE * 2 // 2


class TestNamesOnTheWire:
    """§6 of the messaging fixes plan: a name the panel is sent fits 0.3.39's poll buffer."""

    @staticmethod
    def _escaped(name: str) -> int:
        import json

        return len(json.dumps(name)) - 2

    def test_a_short_name_is_untouched(self) -> None:
        assert jpanel._wire_name("Quorra") == "Quorra"
        assert jpanel._header_name("Dad") == "Dad"

    def test_a_long_name_is_cut_on_a_character_boundary(self) -> None:
        for raw in ("Q" * 40, "é" * 40, '"' * 40, "\x01" * 40, "😀" * 10, "ab" + "é" * 30):
            cut = jpanel._wire_name(raw)
            assert raw.startswith(cut)
            assert self._escaped(cut) <= 31
            # Nothing that would still have fitted was dropped.
            assert cut == raw or self._escaped(raw[: len(cut) + 1]) > 31

    def test_a_header_name_is_printable_ascii(self) -> None:
        said = jpanel._header_name("Zoë\n😀 " + "x" * 40)
        assert said.startswith("Zo??? x")
        assert all(" " <= c <= "~" for c in said)
        assert self._escaped(said) <= 31


class TestRanges:
    """C7: the byte ranges a phone's media element asks for."""

    body = bytes(range(10))

    def _get(self, header: str | None):
        return jpanel._ranged(self.body, header, "audio/wav")

    def test_no_range_is_the_whole_file(self) -> None:
        for header in (None, "", "items=0-1", "bytes=0-1,4-5", "bytes=x-y", "bytes=-"):
            got = self._get(header)
            assert got.status_code == 200 and got.body == self.body, header
            assert got.headers["accept-ranges"] == "bytes"

    def test_one_range(self) -> None:
        cases = {"bytes=0-1": (0, 1), "bytes=8-": (8, 9), "bytes=-3": (7, 9), "bytes=5-99": (5, 9)}
        for header, (start, end) in cases.items():
            got = self._get(header)
            assert got.status_code == 206, header
            assert got.body == self.body[start : end + 1]
            assert got.headers["content-range"] == f"bytes {start}-{end}/10"

    def test_an_unsatisfiable_range_is_416(self) -> None:
        for header in ("bytes=10-", "bytes=5-2", "bytes=-0"):
            got = self._get(header)
            assert got.status_code == 416, header
            assert got.headers["content-range"] == "bytes */10"


class TestDadsVoice:
    """THE PREFIX THAT WAS MISSING, AND WHY NOTHING CAUGHT IT.

    `DAD_VOICE` was "am_michael" and every message the owner sent arrived on the panel in the
    PET'S voice — the one thing a separate voice exists to prevent, since a message from Dad in
    the robot's voice teaches a four-year-old that the robot and their father are the same
    thing.

    `_resolve_kokoro_voice` returns the default for any id that does not start with `kokoro-`,
    and the default is `CURATED_KOKORO_VOICES[0]`. That fallback is right on its side — a stale
    id from an old client should render rather than error — and it is precisely why this was
    invisible: the box logged a successful render, the panel played perfectly good speech, and
    nothing said the voice had been swapped. The owner heard it.

    So the rule and the roster are read out of the service rather than restated here. The two
    live in different packages with different test runners and nothing else connects them."""

    def _tts_source(self) -> str:
        return (
            Path(__file__).resolve().parents[3] / "deploy" / "tts-stt" / "tts_server.py"
        ).read_text(encoding="utf-8")

    def test_dads_voice_is_one_the_engine_will_actually_use(self) -> None:
        src = self._tts_source()
        prefix_match = re.search(r'KOKORO_ID_PREFIX = "([^"]+)"', src)
        assert prefix_match is not None, "the voice id prefix moved; re-pin this test"
        prefix = prefix_match.group(1)
        assert jpanel.DAD_VOICE.startswith(prefix), (
            f"{jpanel.DAD_VOICE!r} does not start with {prefix!r}, so _resolve_kokoro_voice "
            "silently renders it in the DEFAULT voice — which is the pet's"
        )

        roster = re.search(r"CURATED_KOKORO_VOICES: tuple\[str, \.\.\.\] = \((.*?)\n\)", src, re.S)
        assert roster is not None, "the curated voice roster moved; re-pin this test"
        names = re.findall(r'"([a-z]{2}_[a-z]+)"', roster.group(1))
        assert names, "no voice names parsed out of the roster"
        assert jpanel.DAD_VOICE[len(prefix) :] in names, (
            f"{jpanel.DAD_VOICE!r} is not in the engine's curated roster, so it falls back "
            "to the default voice"
        )

    def test_dads_voice_is_not_the_one_the_pet_uses(self) -> None:
        """The whole point. `CURATED_KOKORO_VOICES[0]` is both the pet's voice and the fallback,
        so landing on it means either a deliberate mistake or the bug above returning."""
        src = self._tts_source()
        roster = re.search(r"CURATED_KOKORO_VOICES: tuple\[str, \.\.\.\] = \((.*?)\n\)", src, re.S)
        assert roster is not None
        default = re.findall(r'"([a-z]{2}_[a-z]+)"', roster.group(1))[0]
        assert not jpanel.DAD_VOICE.endswith(default), (
            f"Dad would speak in {default!r}, which is the pet's own voice"
        )

    def test_dads_voice_is_male(self) -> None:
        """`am_`/`bm_` are Kokoro's male American and British prefixes. Not a style preference:
        the cheapest possible signal to a four-year-old that this is a person and not the toy."""
        name = jpanel.DAD_VOICE.split("-", 1)[-1]
        assert name.startswith(("am_", "bm_")), f"{name!r} is not one of Kokoro's male voices"


class TestTheHeardRingCrossesThePackageBoundary:
    """THE FIRMWARE FILLS IT AND THE BOX VALIDATES IT, AND NOTHING ELSE CONNECTS THEM.

    `speech.c` builds the ring and `main.c` serializes it into the telemetry body; `TelemetryIn`
    decides whether that body is accepted at all. A shape mismatch is not a soft failure: the
    body 422s, and a 422 telemetry is a FAILED report — the panel keeps its crash ring and the
    reading never arrives. From the box it looks exactly like a panel that had nothing to say.

    This is the same class of coupling as the `/api/jpanel` route paths, which shipped broken
    for a release because two packages disagreed and no test read both.
    """

    def _speech_source(self) -> str:
        return (Path(__file__).resolve().parents[3] / "firmware" / "main" / "speech.c").read_text(
            encoding="utf-8"
        )

    def test_the_box_accepts_both_the_old_and_the_new_entry_shape(self) -> None:
        """A fleet upgrades one panel at a time, so every arity is live at once."""
        from jbrain.api.endpoint import TelemetryIn

        old = TelemetryIn(version="0.2.90", uptime_ms=1, heard=[("burp", 21, 1)])
        assert len(old.heard) == 1

        new = TelemetryIn(version="0.2.91", uptime_ms=1, heard=[("burp", 21, 1, 4)])
        assert len(new.heard) == 1
        # Through `list()` because the field is a union of arities, and indexing position 3 is
        # only valid on some of them — which is the point of the union.
        assert list(new.heard[0])[3] == 4, "the repeat count must survive validation"

        both = TelemetryIn(
            version="0.2.91", uptime_ms=1, heard=[("burp", 21, 1), ("dance", 9, 0, 3)]
        )
        assert len(both.heard) == 2

    def test_the_box_accepts_the_raw_phoneme_string_the_firmware_now_sends(self) -> None:
        """THE REGRESSION THIS CLASS EXISTS FOR, AND IT HAD ALREADY HAPPENED.

        0.3.10 added a FIFTH field — the decoder's raw phoneme string, the only thing that can
        tell "the microphone never carried it" from "it was heard as something else" — and
        widened `main.c`'s format string without widening `TelemetryIn`. Every report from an
        upgraded panel would have 422'd, which is a FAILED report: the crash ring kept, the
        reading lost, and from the box a panel that simply had nothing to say. The measurement
        the field was added to take would have been the first casualty.

        The sibling test below reads the format string and caught it; this one pins the model
        so the two cannot drift apart from the other side either.
        """
        from jbrain.api.endpoint import TelemetryIn

        got = TelemetryIn(
            version="0.3.10", uptime_ms=1, heard=[("tell sister", 17, 0, 3, "TfL SgSTk")]
        )
        assert list(got.heard[0])[4] == "TfL SgSTk", "the raw decode must survive validation"

        # And still beside the older shapes, because that is what an OTA looks like from here.
        mixed = TelemetryIn(
            version="0.3.10",
            uptime_ms=1,
            heard=[("burp", 21, 1), ("dance", 9, 0, 3), ("tell dad", 17, 1, 1, "TfL DaD")],
        )
        assert len(mixed.heard) == 3

    def test_the_ring_is_deep_enough_to_outlive_a_poll(self) -> None:
        """THE DEPTH IS THE WHOLE POINT OF THE CHANGE. Three entries were sized for a bench,
        where the question is asked seconds later; the owner asks his from another room off a
        poll that runs every fifteen minutes. `dance` and `burp` went undiagnosed because every
        attempt to look found an empty ring (docs/reference/PANEL_COMMANDS.md).

        Read out of the firmware so shrinking it back fails here rather than quietly costing
        another evening of data."""
        src = self._speech_source()
        match = re.search(r"#define DECODE_MAX (\d+)", src)
        assert match is not None, "DECODE_MAX moved; re-pin this test"
        assert int(match.group(1)) >= 8, (
            f"the ring holds {match.group(1)} decodes — too few to survive a fifteen-minute "
            "poll with children shouting at the panel, which is the case it exists for"
        )

    def test_the_firmware_sends_the_repeat_count_and_the_raw_decode(self) -> None:
        """Consecutive identical decodes collapse into one entry with a count, so a television
        repeating one word cannot flush the ring; the fifth field is what the decoder actually
        heard. Neither helps if it is not on the wire.

        READ OUT OF THE FIRMWARE, which is the point: this pins the exact literal, so widening
        the entry on one side of the package boundary fails here rather than on a panel. It
        did exactly that for the fifth field — the format string grew in 0.3.10 and
        `TelemetryIn` did not, and this is where that surfaced.
        """
        src = (Path(__file__).resolve().parents[3] / "firmware" / "main" / "main.c").read_text(
            encoding="utf-8"
        )
        assert '[\\"%s\\",%d,%d,%d,\\"%s\\"]' in src, (
            "the telemetry body no longer carries five fields per decode; the box accepts them "
            "and nothing is sending them"
        )

    def test_a_repeat_count_past_the_old_ceiling_still_validates(self) -> None:
        """THE CEILING WAS REACHED IN THE FIELD. Quorra's panel reported a run of exactly 255
        on 2026-09-26 — a saturated `uint8_t`, not a measurement — and the count is widened to
        16 bits precisely because "at least 255" is the reading that matters least. A count
        the box then refused would trade a clipped number for no report at all, which is the
        `TelemetryIn` failure this class exists for.
        """
        from jbrain.api.endpoint import TelemetryIn

        got = TelemetryIn(version="0.3.14", uptime_ms=1, heard=[("?", 0, 0, 65535, "SgS Tk")])
        assert list(got.heard[0])[3] == 65535, "a five-digit repeat count must survive"

    def test_the_firmware_counts_repeats_in_sixteen_bits(self) -> None:
        """The other side of the test above. A count that saturates at 255 reports a ceiling
        dressed as a fact, and the field's whole job is to say how long a panel went on
        mis-hearing the same thing — so read the width and the saturation out of the firmware
        and fail here if either goes back.
        """
        src = self._speech_source()
        assert re.search(r"uint16_t count;", src), (
            "the repeat count is no longer 16-bit; it saturated at 255 in the field once"
        )
        assert "< 65535" in src, "the saturation guard no longer matches the widened field"


class TestNamingAPanelWithoutACable:
    """The rename, and the two packages it is coupled to at once.

    A panel's name lives on the BOX — `/flash` writes `panel <name>` onto the device key it
    mints — so a unit enrolled without one announces itself as "the other one" until somebody
    re-flashes it over USB. That is a terminal by another name (CLAUDE.md #10), and the route
    this class covers is what removes it.

    What cannot be checked here is the SQL: the group rename runs against real Postgres in
    `tests/integration/test_jpanel_rename_pg.py`, where the policies are. What CAN be checked
    without a database is the name itself, and the name is constrained by a file two packages
    away that nothing else connects to this one.
    """

    @staticmethod
    def _font_source() -> str:
        return (Path(__file__).resolve().parents[3] / "firmware" / "main" / "font.c").read_text(
            encoding="utf-8"
        )

    def test_a_name_is_normalised_rather_than_taken_literally(self) -> None:
        assert jpanel._panel_name("  Nora  ") == "Nora"
        assert jpanel._panel_name("Mary   Jane") == "Mary Jane"

    def test_a_name_the_panel_cannot_draw_is_refused_at_the_door(self) -> None:
        """A character the 5x7 font has no cell for draws as NOTHING. A name with an
        apostrophe would reach a four-year-old as a pop-up from someone missing a letter, and
        the only person who can fix that is the owner, who is standing at the text box."""
        for bad in ("O'Brien", "Zoë", "panel #2", "", "   "):
            with pytest.raises(HTTPException) as caught:
                jpanel._panel_name(bad)
            assert caught.value.status_code == 422

    def test_the_name_an_unnamed_panel_already_answers_to_is_reserved(self) -> None:
        """Typed as a real name it would produce two panels that the PWA and the pop-up both
        call "the other one" — the exact ambiguity this route exists to remove."""
        with pytest.raises(HTTPException) as caught:
            jpanel._panel_name("The Other One")
        assert caught.value.status_code == 409

    def test_every_character_the_route_allows_is_one_the_panel_can_draw(self) -> None:
        """THE COUPLING, PINNED, AND IN THE DIRECTION THAT MATTERS. The allowed set is written
        here and the glyphs are written in `firmware/main/font.c`; nothing but this test says
        they have to agree. Read the glyph table out of the firmware rather than trusting a
        transcription — a name accepted by the box and unrenderable by the panel is a bug with
        no symptom on this side of the wire."""
        src = self._font_source()
        glyphs = {
            # `{'A', {0x7E, ...}}` — the character literal each cell is keyed by. The space
            # glyph is written `{' ', ...}` like any other, so one pattern finds them all.
            match.group(1)
            for match in re.finditer(r"\{'(.)', \{0x", src)
        }
        assert len(glyphs) > 30, "the glyph table did not parse; re-pin this test"
        missing = {c for c in jpanel._PANEL_NAME_CHARS if c not in glyphs}
        assert not missing, (
            f"the rename accepts {sorted(missing)}, which the panel's font cannot draw — "
            "a name with one of those in it reaches a child with a letter missing"
        )

    def test_the_cap_fits_the_buffer_the_panel_receives_it_in(self) -> None:
        """`from_name` lands in a fixed `char from[N]` — one per queued message, since the panel
        holds the whole queue rather than only its head — and is drawn from there. A name that
        overruns it arrives truncated, and a name cut in half names nobody, which is the same reason
        `draw_popup` shrinks rather than clips."""
        src = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "jpanel_types.h"
        ).read_text(encoding="utf-8")
        # `jp_who_t`, the queue entry and every sender the engine publishes, holds the name in
        # `char from[JP_NAME_MAX]`.
        assert "char from[JP_NAME_MAX];" in src, "the per-message from-name buffer moved; re-pin"
        match = re.search(r"#define JP_NAME_MAX (\d+)", src)
        assert match is not None, "JP_NAME_MAX moved; re-pin this test"
        assert int(match.group(1)) > jpanel.MAX_PANEL_NAME, (
            f"names up to {jpanel.MAX_PANEL_NAME} characters are accepted into a "
            f"{match.group(1)}-byte buffer"
        )

    def test_the_cap_fits_the_bubble_the_panel_draws_it_in(self) -> None:
        """And the other end of the same name: the pop-up. `font_text_w` is
        `(n * FONT_W + (n - 1)) * scale`, the bubble is `bw` wide with the padding
        `draw_popup` subtracts before it decides to shrink — so the longest accepted name has
        to fit at the shrunk scale, or it overruns the box it is centered in. All four numbers
        are read out of the firmware rather than assumed. The overlays are `overlay.c`'s since
        0.4.1, so the browser bench draws them too."""
        display = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "overlay.c"
        ).read_text(encoding="utf-8")
        font_h = (Path(__file__).resolve().parents[3] / "firmware" / "main" / "font.h").read_text(
            encoding="utf-8"
        )
        # THE BOX'S WIDTH IS THE STATE MACHINE'S (`panel_sm.h`, since 0.4.0; `ui.h` before it),
        # not a local in `draw_popup`, and that is the fix rather than a complication: the
        # notice's picture and its tap target used to be different rectangles, so the geometry
        # has one home and both read it from there. This pin follows it — reading the literal
        # out of `draw_popup` would go stale the moment the drawing stops owning the number.
        start = display.index("static void draw_popup(")
        popup = display[start : display.index("\n}", start)]
        sm_h = (Path(__file__).resolve().parents[3] / "firmware" / "main" / "panel_sm.h").read_text(
            encoding="utf-8"
        )
        scale = re.search(r"#define POPUP_SCALE (\d+)", display)
        box = re.search(r"#define SM_NOTICE_BIG_W (\d+)", sm_h)
        pad = re.search(r"w > bw - (\d+) \?", popup)
        width = re.search(r"#define FONT_W (\d+)", font_h)
        assert scale and box and pad and width, "the pop-up's geometry moved; re-pin this test"
        # And the drawing really does take its width from there, or the number above is just a
        # constant nothing uses.
        assert "const int bw = SM_NOTICE_BIG_W" in popup, (
            "draw_popup stopped taking its width from panel_sm.h; the picture can drift from the "
            "target"
        )
        n = jpanel.MAX_PANEL_NAME
        drawn = (n * int(width.group(1)) + (n - 1)) * int(scale.group(1))
        assert drawn <= int(box.group(1)) - int(pad.group(1)), (
            f"a {n}-character name draws {drawn} px wide into a "
            f"{int(box.group(1)) - int(pad.group(1))} px bubble"
        )

    def test_the_panel_reads_the_sibling_name_this_poll_serves(self) -> None:
        """The other half of the name, and the other direction of the same coupling. The blue
        recording indicator said MESSAGE because nothing on the panel could answer "who is my
        twin" — it is flashed with its OWN name and the box mints the other one's at the other
        unit's flash. `GET /waiting` carries it now, and a field the box spends bytes on that
        the firmware never reads is exactly the fault `tap` shipped with for months."""
        assert "sibling" in jpanel.Waiting.model_fields
        src = (Path(__file__).resolve().parents[3] / "firmware" / "main" / "jpanel.c").read_text(
            encoding="utf-8"
        )
        assert '"sibling"' in src, "the panel stopped reading the sibling name off the poll"
        # Since 0.4.0 the name rides the engine's snapshot (`jp_waiting_t.sibling`), and the
        # recording indicator draws it from the copy render takes each frame.
        types = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "jpanel_types.h"
        ).read_text(encoding="utf-8")
        assert re.search(r"char sibling\[JP_NAME_MAX\];", types), "the snapshot lost the name"
        display = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "display.c"
        ).read_text(encoding="utf-8")
        assert "waiting.sibling" in display, (
            "the recording indicator no longer asks who the message is going to"
        )

    def test_both_ends_agree_on_the_name_of_the_integrity_header(self) -> None:
        """A HEADER NAME IS A CONTRACT SPELLED TWICE, which on this route has already gone
        wrong twice: the firmware called `/api/endpoint/jpanel/*` for a release, and `tap` was
        sent for months into a model that dropped it. This one fails quieter than either — a
        misspelled header is simply absent, the box logs `upload_unverified` and accepts
        everything, and the verification silently does nothing at all.

        Read out of the firmware rather than transcribed, in both directions: the panel must
        SEND it on an upload and READ it on a download."""
        src = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "jpanel_core.c"
        ).read_text(encoding="utf-8")
        assert src.count('"X-Jpanel-Sha256"') >= 2, (
            "the panel must both send this header when uploading and read it when downloading"
        )
        backend = (
            Path(__file__).resolve().parents[2] / "src" / "jbrain" / "api" / "jpanel.py"
        ).read_text()
        assert '"X-Jpanel-Sha256"' in backend
        assert 'headers.get("X-Jpanel-Sha256"' in backend, (
            "the box no longer reads the digest the panel sends"
        )

    def test_the_panel_retries_only_the_status_a_retry_can_fix(self) -> None:
        """422 means the bytes on the box are not the bytes in the capture buffer, and the
        buffer is the good copy — so sending it again is exactly right. Everything else is
        permanent or already reported, and hammering it would only delay the child's answer.

        Pinned because the number is chosen HERE and acted on THERE, and a panel that retried
        a 409 would ask for a sibling that does not exist until it gave up.

        Since 0.4.0 the retry is inside one claimed SEND, which is never re-checked against its
        expiry (plan §7.3), and its behavior is `test_422_retry_restarts_first_frame_bound` in
        `firmware/host/jpanel_tests.c`."""
        src = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "jpanel_core.c"
        ).read_text(encoding="utf-8")
        assert "status == 422" in src, "the panel no longer recognizes a failed verification"
        assert "SEND_ATTEMPTS" in src, "the retry is gone"
        tests = (
            Path(__file__).resolve().parents[3] / "firmware" / "host" / "jpanel_tests.c"
        ).read_text(encoding="utf-8")
        assert "test_422_retry_restarts_first_frame_bound();" in tests

    def test_the_route_is_where_the_pwa_will_look(self) -> None:
        paths = {
            (route.path, method)
            for route in jpanel.router.routes
            if isinstance(route, APIRoute)
            for method in route.methods
            if method != "HEAD"
        }
        assert ("/jpanel/panels/{device_id}/name", "POST") in paths

    def test_the_queue_cap_is_the_same_number_on_both_sides(self) -> None:
        """A CONTRACT SPELLED TWICE, which is the shape this route has already got wrong twice —
        the path prefix for a release, and `tap` for months. The panel indexes into the list this
        route serves (`GET /next?at=`) and stores it in a fixed array; a box that described nine
        entries to a panel with room for eight would hand out an index the panel cannot draw a face
        for, and a panel that clamped to a smaller number would make the last messages unreachable
        by swipe with nothing to say so."""
        src = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "jpanel_types.h"
        ).read_text(encoding="utf-8")
        m = re.search(r"#define JPANEL_QUEUE_MAX\s+(\d+)", src)
        assert m, "firmware/main/jpanel_types.h no longer defines JPANEL_QUEUE_MAX"
        assert int(m.group(1)) == jpanel.JPANEL_QUEUE_MAX, (
            f"the panel holds {m.group(1)} queue entries and the box describes "
            f"{jpanel.JPANEL_QUEUE_MAX}"
        )
        # The state machine and the engine share one definition, in `jpanel_types.h`.
        types = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "jpanel_types.h"
        ).read_text(encoding="utf-8")
        u = re.search(r"#define JPANEL_QUEUE_MAX\s+(\d+)", types)
        assert u, "firmware/main/jpanel_types.h no longer defines JPANEL_QUEUE_MAX"
        assert int(u.group(1)) == jpanel.JPANEL_QUEUE_MAX, (
            "the state machine and the box disagree about how long the queue can be"
        )

    def test_the_panel_reads_the_queue_this_poll_serves(self) -> None:
        """A field the box spends bytes on that the firmware never reads is exactly the fault `tap`
        shipped with for months, and this one is worse than a wasted field: the whole swipe gesture
        is the panel drawing a face per queued message, so a panel that only read `from_owner`
        would show the oldest sender's face whichever message the finger was pointing at — which is
        the bug the queue exists to fix, reintroduced by not reading it."""
        assert "queue" in jpanel.Waiting.model_fields
        src = (Path(__file__).resolve().parents[3] / "firmware" / "main" / "jpanel.c").read_text(
            encoding="utf-8"
        )
        assert '"queue"' in src, "the panel stopped reading the queue off the poll"
        assert '"from_owner"' in src, "and it still needs each entry's sender kind"
        # And each entry's id, when the box sends one (W3): the run and `/next?id=` work by id.
        assert '"id"' in src, "the panel stopped reading the queue's ids"
        # Since 0.4.0 the selected entry is the state machine's (`sm_face`, plan §8.2 I2) and
        # the drawing takes it from the machine's view rather than asking the queue itself.
        sm = (Path(__file__).resolve().parents[3] / "firmware" / "main" / "panel_sm.c").read_text(
            encoding="utf-8"
        )
        assert "waiting.q[" in sm, "the machine no longer reads the described queue"
        # `overlay.c` draws the view since 0.4.1.
        display = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "overlay.c"
        ).read_text(encoding="utf-8")
        assert "view->face" in display, (
            "the drawing no longer asks who the SELECTED message is from"
        )

    def test_the_panel_asks_for_a_position_the_way_this_route_reads_one(self) -> None:
        """`at` is a query parameter here and a query string there, and a panel that spelled it
        differently would silently always play the oldest — the box defaults `at` to 0, so the
        failure is a gesture that appears to do nothing rather than an error anybody sees."""
        sig = inspect.signature(jpanel.next_message)
        assert "at" in sig.parameters, "GET /next no longer takes a position"
        assert sig.parameters["at"].default == 0, "the oldest must stay the default"
        src = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "jpanel_core.c"
        ).read_text(encoding="utf-8")
        assert "/next?at=%d" in src, "the panel no longer asks for a position"
        # 0.4.0 asks by id when the poll carried ids, and keeps `at` beside it, because a
        # rolled-back box honors `at` and ignores `id` (plan §6).
        assert "/next?id=%s&at=%d" in src, "the panel no longer asks by id with a position"

    def test_what_the_box_offers_is_what_the_box_will_serve(self) -> None:
        """THE COUNT AND THE QUEUE AND `/next` MUST ALL MEAN THE SAME LIST.

        `GET /next` has always refused a message past `JPANEL_MAX_DELIVERIES` — five attempts and
        the box stops trying, because a panel that cannot acknowledge must not be able to loop audio
        in a child's bedroom. `GET /waiting` did not apply that predicate, so a panel drew a notice
        for a message the other route would answer 204 to: a control that is visible and dead.

        It also makes the position meaningful. `?at=1` only names a message while both routes are
        looking at the same list in the same order, and one filtered list against one unfiltered one
        would shift the index by however many the box had given up on."""
        src = (
            Path(__file__).resolve().parents[2] / "src" / "jbrain" / "api" / "jpanel.py"
        ).read_text()
        waiting = src[src.index("async def waiting(") : src.index("async def next_message(")]
        # The two SELECTs, not the prose around them: this handler runs exactly two queries — the
        # count and the queue — and both must carry the predicate.
        selects = [q for q in waiting.split("SELECT ")[1:]]
        assert len(selects) == 2, f"GET /waiting runs {len(selects)} queries, not two; re-pin this"
        for q in selects:
            assert "deliveries < :" in q.split('"""')[0], (
                "the waiting count and the queue it serves must both honor the give-up cap"
            )

    def test_the_settings_poll_carries_the_waiting_count(self) -> None:
        """WHY A MESSAGE TOOK SO LONG TO APPEAR. A panel learns about one either from a nudge —
        a UDP datagram to an address the box only ever learned FROM the thirty-second waiting poll,
        so a freshly-booted panel had none — or from that poll itself. The push stream that was the
        third way is disabled in firmware after the 0.3.22 crash loop. So on a panel just switched
        on, every fast path was unavailable and the owner watched the slow one: *"When sending
        messages still took a long time for it to show up on the panel."*

        The settings poll runs every three seconds and the box already knows the number, so it
        carries it and the panel asks on a change. Pinned on both sides because a number the
        firmware does not read buys nothing, and a field the box stops sending puts the latency
        back with no symptom but a slow panel."""
        assert "waiting" in endpoint_api.EndpointSettings.model_fields
        ota = (Path(__file__).resolve().parents[3] / "firmware" / "main" / "ota.c").read_text(
            encoding="utf-8"
        )
        assert '"waiting"' in ota, "the panel no longer reads the count off the settings poll"
        main_c = (Path(__file__).resolve().parents[3] / "firmware" / "main" / "main.c").read_text(
            encoding="utf-8"
        )
        assert "jpanel_poll_soon()" in main_c, (
            "the panel no longer asks what is waiting when the count changes"
        )

    def test_the_fast_poll_is_where_the_box_learns_where_to_nudge(self) -> None:
        """The other half of the same latency bug, and the one that cannot be fixed in firmware.
        `nudge.remember` was called only from `GET /jpanel/waiting` — the thirty-second poll the
        nudge exists to PREEMPT — so between a power-on and that panel's first waiting-poll the box
        knew of nowhere to send a datagram. The three-second settings poll proves who it is by the
        same key."""
        src = (
            Path(__file__).resolve().parents[2] / "src" / "jbrain" / "api" / "endpoint.py"
        ).read_text()
        body = src[src.index("async def panel_settings(") :]
        body = body[: body.index("async def set_panel_settings(")]
        assert "nudge.remember(" in body, (
            "the fast poll no longer tells the box where to reach this panel"
        )

    def test_the_panel_can_hold_the_longest_poll_the_box_will_send(self) -> None:
        """A TRUNCATED POLL RESPONSE READS AS AN EMPTY HOUSE, which is why this is a test and not a
        generous constant.

        `do_poll` (`jpanel_core.c`) reads `GET /waiting` into a fixed `static char body[N]` and
        hands it to cJSON (`jpanel.c`). A
        body cut off mid-object parses as NOTHING — not as a partial answer — so the panel would
        report zero waiting messages on every poll forever, and the symptom is a quiet panel. That
        is indistinguishable from the box having nothing to say, which is exactly the failure this
        route's own history is made of.

        The response grew a list, so the size now depends on three numbers the box owns:
        `JPANEL_QUEUE_MAX`, `MAX_PANEL_NAME`, and the field names themselves. Recomputed here from
        the model rather than asserted as a magic number, so raising any of them fails HERE, where
        somebody is reading, rather than on a panel in a bedroom."""
        src = (
            Path(__file__).resolve().parents[3] / "firmware" / "main" / "jpanel_core.c"
        ).read_text(encoding="utf-8")
        m = re.search(r"static char body\[(\d+)\];", src)
        assert m, "the panel's poll buffer moved; re-pin this test"
        held = int(m.group(1))

        # The worst case the box can actually produce: a full queue, every name at the cap, and
        # both scalar name fields filled. Serialized by pydantic itself — the field names are part
        # of the length and transcribing them here would be the second place they are written down.
        name = "N" * jpanel.MAX_PANEL_NAME
        worst = jpanel.Waiting(
            count=jpanel.JPANEL_QUEUE_MAX,
            from_name=name,
            sibling=name,
            from_owner=True,
            queue=[
                jpanel.WaitingOne(from_name=name, from_owner=True)
                for _ in range(jpanel.JPANEL_QUEUE_MAX)
            ],
        )
        wire = len(worst.model_dump_json())
        # Strictly greater: `do_poll` reads at most `sizeof(body) - 1` bytes and NUL-terminates.
        assert held > wire, (
            f"the box can send {wire} bytes and the panel reads at most {held - 1} — a poll that "
            "overruns parses as nothing at all, so the panel would report an empty queue forever"
        )


# ---- a message's level (owner, 2026-10-13: "it seems really under gain") ---------------------


def _tone(amp: int, seconds: float = 1.0, gap: float = 0.0) -> bytes:
    import array
    import math

    n, quiet = int(16000 * seconds), int(16000 * gap)
    voice = [int(amp * math.sin(2 * math.pi * 440 * i / 16000)) for i in range(n)]
    return array.array("h", voice + [0] * quiet + voice).tobytes()


def _peak_rms(pcm: bytes) -> tuple[int, float]:
    import array
    import math

    a = array.array("h")
    a.frombytes(pcm)
    voiced = [x for x in a if x]
    return max(abs(x) for x in a), math.sqrt(sum(x * x for x in voiced) / len(voiced))


def test_a_quiet_message_is_raised_to_speaking_level() -> None:
    peak, rms = _peak_rms(jpanel._level_voice(_tone(1000)))
    assert 3000 < rms < 3600 and peak < 32767


def test_a_message_already_at_level_is_left_alone() -> None:
    loud = _tone(9000)
    assert jpanel._level_voice(loud) == loud


def test_the_pauses_between_words_do_not_buy_extra_gain() -> None:
    _, with_gap = _peak_rms(jpanel._level_voice(_tone(1000, gap=2.0)))
    _, without = _peak_rms(jpanel._level_voice(_tone(1000)))
    assert abs(with_gap - without) < 50


def test_the_room_is_not_amplified_past_18_db() -> None:
    _, rms = _peak_rms(jpanel._level_voice(_tone(100)))
    assert rms <= 100 / 2**0.5 * 8 + 1


def test_a_raised_peak_is_rounded_off_never_wrapped() -> None:
    import array

    clip = array.array("h", _tone(500))
    clip[800] = 20000  # one sharp sound in a quiet message
    out = array.array("h")
    out.frombytes(jpanel._level_voice(clip.tobytes()))
    assert 22000 < out[800] < 32767 and min(out) > -32768


def test_one_loud_click_does_not_switch_the_levelling_off() -> None:
    """The review of #1735: quiet speech with a bump at the microphone in it."""
    import array

    clip = array.array("h", _tone(300, seconds=2.0))
    for i in range(16000, 16100):
        clip[i] = 30000 if i % 2 else -30000
    out = array.array("h")
    out.frombytes(jpanel._level_voice(clip.tobytes()))
    speech = out[:15000]
    rms = (sum(x * x for x in speech) / len(speech)) ** 0.5
    assert rms > 1500, rms
    # The click itself is rounded off at full scale: never wrapped to the other sign.
    assert out[16001] > 30000 and out[16000] < -30000


def test_a_long_silence_between_two_sentences_is_levelled_not_a_crash() -> None:
    """The second review of #1735: speech at both ends of a hold, digital silence between."""
    _, rms = _peak_rms(jpanel._level_voice(_tone(800, seconds=1.0, gap=50.0)))
    assert 3000 < rms < 3600, rms


def test_silence_and_nothing_pass_through() -> None:
    assert jpanel._level_voice(b"") == b""
    assert jpanel._level_voice(bytes(32000)) == bytes(32000)
