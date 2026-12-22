"""Gate 1 of messaging another chat: only the owner's own words in this message can open it
(docs/archive/CROSS_CHAT_MESSAGES_PLAN.md §4)."""

import pytest

from jbrain.agent.chat_message_pass import MAX_SENDS_PER_TURN, ChatMessagePass, asks_to_message_chat

ASKS = [
    "Can you ask that chat to build me a new card for the launch?",
    # What "Ask this chat" puts in the composer, whatever the length of the title.
    "Ask that chat (“SpaceX Starship Launch Card For The Big Day Two”) to redo the card",
    "tell the launch card chat the time changed",
    "send the other conversation a note about it",
    "have the SpaceX chat build a new one",
    "ask the Starship Launch Card chat for a new card",
    "pass this along to that chat",
    "message that chat and ask for the photo",
    "Ok. Ask the other chat whether it kept the logo",
    "have that chat make it again",
    "message chat 7f0c2a about the photo",
    "let the other chat know the time moved",
    "get that chat to redo the card",
    "have the chat from yesterday redo it",
    "Are you able to message that session, and tell it to send you one reference image?",
    "reach out to the pig video session",
]

DOES_NOT = [
    "don't ask that chat anything",
    "did you ask that chat?",
    "how do I message another chat",
    "send me a chat summary",
    "tell this chat",
    "what did we say in that chat",
    "search my past chats for the launch",
    "make me a launch card",
    "Let's have a chat about the budget",
    "I want to have a conversation about taxes",
    "Let the conversation continue with the article",
    "send a chat summary to my email",
    "request a conversation transcript",
    "ask chat gpt what it thinks",
    "ask ChatGPT what it thinks",
    "get a chat going with the team",
    "have the conversation with your sister",
    "let the conversation continue",
    "get the conversation going",
    "send it to a chat app",
    "",
]


@pytest.mark.parametrize("said", ASKS)
def test_these_ask_to_message_a_chat(said: str) -> None:
    assert asks_to_message_chat([said])


@pytest.mark.parametrize("said", DOES_NOT)
def test_these_do_not(said: str) -> None:
    assert not asks_to_message_chat([said])


def test_a_long_paste_is_read_at_its_ends() -> None:
    filler = "lorem ipsum " * 2000
    assert asks_to_message_chat([f"{filler} ask that chat for the card"])
    assert not asks_to_message_chat([f"lorem {filler[:4000]} ask that chat for it {filler}"])


def test_a_pass_is_spent_after_two_sends() -> None:
    granted = ChatMessagePass()
    for _ in range(MAX_SENDS_PER_TURN):
        assert not granted.spent
        granted.sends += 1
    assert granted.spent
