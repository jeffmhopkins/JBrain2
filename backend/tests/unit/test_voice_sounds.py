"""Each voice's stored sound: what is kept, what is dropped, and where a voice's sound lives."""

from jbrain.voice_sounds import VOICE_SOUNDS_MAX, VoiceSound, sanitize, sound_key


def test_a_qwen3_voice_shares_its_sound_across_chips_and_the_phone_has_its_own() -> None:
    assert sound_key("qwen3-npu-ryan") == "qwen3-ryan"
    assert sound_key("qwen3-npu-clone-0b1c") == "qwen3-clone-0b1c"
    assert sound_key("kokoro-bm_lewis") == "kokoro-bm_lewis"
    assert sound_key("kokoro-bm_lewis", "native") == "native"


def test_a_malformed_store_is_dropped_and_values_are_clamped() -> None:
    raw = {
        "kokoro-af_heart": {"speed": 9, "pitch": -40, "chorus": "yes", "robot": True},
        "kokoro-af_bella": {"speed": True, "pitch": "high"},
        "Bad Key": {"pitch": 1},
        "kokoro-af_nicole": "loud",
        7: {"pitch": 1},
    }
    assert sanitize(raw) == {"kokoro-af_heart": VoiceSound(speed=2.0, pitch=-12.0, robot=True)}
    assert sanitize(["not", "a", "map"]) == {}


def test_the_map_is_bounded() -> None:
    raw = {f"kokoro-v{i}": {"pitch": 1} for i in range(VOICE_SOUNDS_MAX + 20)}
    assert len(sanitize(raw)) == VOICE_SOUNDS_MAX


def test_params_leave_out_the_default() -> None:
    assert VoiceSound().params() == {}
    assert VoiceSound(speed=1.2, pitch=-1.5, chorus=True, robot=True).params() == {
        "speed": "1.2",
        "pitch": "-1.5",
        "chorus": "1",
        "robot": "1",
    }
