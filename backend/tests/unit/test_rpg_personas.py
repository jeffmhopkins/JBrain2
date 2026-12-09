from jbrain.rpg.personas import (
    CREW_PERSONA,
    GAME_MASTER,
    GM_PERSONA,
    at_table,
    can_gm,
    can_play,
    voice_text,
)


def test_only_the_table_s_gm_runs_a_game_and_only_allowed_players_sit() -> None:
    assert can_gm(GM_PERSONA)
    assert not can_gm("jerv") and not can_gm(CREW_PERSONA)
    assert can_play("jerv") and can_play("minecraft_dave") and can_play(CREW_PERSONA)
    assert not can_play(GM_PERSONA) and not can_play("archivist") and not can_play("research")
    assert at_table(GM_PERSONA) and at_table("jerv") and not at_table("curator")
    assert not at_table(CREW_PERSONA)


def test_a_voice_is_the_table_persona_s_own_or_an_agent_s_opening_only() -> None:
    assert voice_text(GM_PERSONA) == GAME_MASTER.voice
    assert GAME_MASTER.voice.startswith("You are Vesper, a calm")
    # A game saved with Jerv as its GM keeps Jerv's voice: only new seats are refused.
    jerv = voice_text("jerv")
    assert jerv.startswith("You are jerv") and "\n\n" not in jerv
    assert voice_text(CREW_PERSONA) == "" and voice_text(None) == ""
    assert voice_text("nobody") == ""
