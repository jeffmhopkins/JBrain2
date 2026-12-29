#!/usr/bin/env python3
"""Builds the keyboard's word-to-emoji list (app/src/main/assets/jbrain/emoji_en.tsv).

The source is emojibase-data's English data.json (MIT; its labels and tags come from
Unicode CLDR's annotations), fetched by the caller:

    npm pack emojibase-data@18.0.0 && tar xzf emojibase-data-18.0.0.tgz
    python3 emoji/build_emoji_words.py package/en/data.json

Each line is a lowercase word, a tab, and up to four emoji, best first. The keyboard
looks a typed word up here and offers the first emoji in the strip, the rest under the
long press.
"""

import json
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "app/src/main/assets/jbrain/emoji_en.tsv"
PER_WORD = 4
# Newer emoji draw as boxes on a phone whose font lacks them; the keyboard also drops any
# its phone can't draw, but leaving these out keeps the list's first choice drawable.
MAX_VERSION = 15.1
COMPONENT_GROUP = 2

# Unicode's published emoji frequency, roughly: a tie between emoji that share a tag goes
# to the one people send most.
POPULAR = (
    "😂❤️🤣👍😭🙏😘🥰😍😊🎉😁💕🥺😅🔥☺️🤦🙄😆🤗😉🎂🤔👏🙂😳🥳😎👌💜😔💪✨💖👀😋😏😢"
    "👉💗😩💯🌹💞🎈💙😃😡💐😜🙈🤞😄🤤🙌🤪❣️😀💋💀👇💔😌💓🤩🙃😬😱😴🤭😐🌞😒😇🌸😈🎶✌️"
    "🎊🥵😞💚☀️🖤💰😚👑🎁💥🙋☹️😑🥴👈💩✅👋🤮😤🤢🌟❗😥🌈💛😝😫😲‼️🔴🌻🤯💃👊🤬🏃😕"
    "⚡☕🍀💦⭐🦋🤨🌺😹🤘🌷💝💤🤝🐰😓💘🍻😟😣🧐😠🤠😻🌙😛🙊🐶🐱🍕🍺🍷🎄🥶🤒😮🤷"
    # Not in that table, but what a common word most likely means.
    "🚗🏠🍔🍟🍩🍪🍰🍎🍌🍓🍦🍿🌮🍣🥗🥩🍗🥚🧀🍞⚽🏀🏈⚾🎾🎮🎵🎸📱💻📷📚✏️🚀✈️🚌🚲🌊🌲🌳🌵"
    "🌍🌧️❄️⛄🎃🦃🐟🐦🐴🐮🐷🐔🐻🐼🦁🐯🐸🐍🐝🕷️🌼💡🔑🛏️🚿🧹🛒💊🩺🏥🏫🏢⛪⏰📅📞✉️💵💳🎓👶👧👦👩👨👵👴"
)

# Where the tags alone would lead with the wrong face (😂 is tagged "happy").
FIRST = {
    "happy": "😊😄😁",
    "sad": "😢😞😔",
    "love": "❤️🥰😍",
    "thanks": "🙏😊",
    "thank": "🙏😊",
    "ok": "👌👍",
    "okay": "👌👍",
    "yes": "👍✅",
    "lol": "😂🤣😆",
    "haha": "😂😆😄",
    "hi": "👋",
    "hello": "👋",
    "bye": "👋",
    "party": "🎉🥳",
    "congrats": "🎉🥳",
    "birthday": "🎂🎉🥳",
    "sorry": "😔🙏",
    "angry": "😠😡",
    "cry": "😭😢",
    "crying": "😭😢",
    "think": "🤔",
    "thinking": "🤔",
    "cool": "😎",
    "kiss": "😘😗",
    "tired": "😴😩",
    "good": "👍👌",
    "work": "💼👷",
    "dinner": "🍽️🍴",
    "lunch": "🥪🍴",
    "car": "🚗🚙",
    "time": "⏰⌚⌛",
    "call": "📞🤙📲",
    "morning": "🌅☀️☕",
    "night": "🌙🌃😴",
    "day": "☀️🌞",
    "cold": "🥶❄️",
    "white": "⚪🤍",
    "people": "🧑‍🤝‍🧑👥",
}

# Words too common to carry an emoji: one would sit in the strip after nearly every
# sentence. A word in FIRST is offered anyway.
STOP_WORDS = (
    "a an and are as at be but by do for from go he her him his i if in is it its me my no"
    " not of off on one or our out she so than that the their them then there they this to"
    " too up us was we what when who will with you your can all just have has had get got"
    " over under down left right top new old more most other some any each every way"
    " two long mean know"
)
STOP = set(STOP_WORDS.split())
# Label words that name a kind of emoji rather than mean something on their own.
GENERIC_WORDS = "face button sign symbol mark person with without keycap flag"
GENERIC = set(GENERIC_WORDS.split())

GENDERED = re.compile("\u200d[\u2640\u2642]")
WORD = re.compile(r"^[a-z][a-z']*$")


def graphemes(text: str) -> list[str]:
    """Splits a run of emoji into single emoji (each with its variation selector)."""
    out: list[str] = []
    for ch in text:
        if out and ch in "\ufe0f\u200d" or (out and out[-1].endswith("\u200d")):
            out[-1] += ch
        else:
            out.append(ch)
    return out


def main(data_path: str) -> None:
    entries = json.loads(Path(data_path).read_text(encoding="utf-8"))
    popular = {e: i for i, e in enumerate(graphemes(POPULAR))}
    # word -> {emoji: (tier, popularity, version, order)}: the older of two emoji is
    # the plainer one (🏠 house before 🪹 empty nest for "home").
    ranks: dict[str, dict[str, tuple[int, int, float, int]]] = {}

    def offer(word: str, emoji: str, tier: int, version: float, order: int) -> None:
        if not WORD.match(word) or len(word) < 2 or word in STOP:
            return
        rank = (tier, popular.get(emoji, len(popular)), version, order)
        best = ranks.setdefault(word, {})
        if emoji not in best or rank < best[emoji]:
            best[emoji] = rank

    for e in entries:
        if e.get("group") == COMPONENT_GROUP or e.get("version", 0) > MAX_VERSION:
            continue
        emoji, label = e["emoji"], e["label"].lower()
        version, order = e.get("version", 0), e.get("order", 1 << 20)
        offer(label, emoji, 0, version, order)
        # A man's or a woman's take on an emoji is offered for its own name only, or "know"
        # and "people" fill their long press with three of the same shrug.
        if GENDERED.search(emoji):
            continue
        tokens = {t for t in re.split(r"[\s:,]+", label) if len(t) >= 3}
        for tag in e.get("tags", []):
            # An all-capitals tag is a country code: "US" would become the word "us".
            if not tag.isupper():
                # A tag the name also says is what the emoji is about ("night" for 🌃
                # night with stars), ahead of one it merely touches (💖 for "night").
                offer(
                    tag.lower(),
                    emoji,
                    1 if tag.lower() in tokens else 2,
                    version,
                    order,
                )
        for token in tokens - GENERIC:
            offer(token, emoji, 3, version, order)

    for word, run in FIRST.items():
        best = ranks.setdefault(word, {})
        for i, emoji in enumerate(graphemes(run)):
            best[emoji] = (-1, i, 0, 0)

    # Plurals are listed under their own spelling, so the keyboard needn't guess at
    # endings ("his" is not "hi" + s).
    for word in list(ranks):
        plural = word + ("es" if re.search(r"(s|x|z|ch|sh)$", word) else "s")
        if "'" not in word and plural not in ranks and plural not in STOP:
            ranks[plural] = ranks[word]

    lines = []
    for word in sorted(ranks):
        chosen = sorted(ranks[word], key=ranks[word].__getitem__)[:PER_WORD]
        lines.append(f"{word}\t{' '.join(chosen)}\n")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(lines), encoding="utf-8")
    print(f"{len(lines)} words -> {OUT}")


if __name__ == "__main__":
    main(sys.argv[1])
