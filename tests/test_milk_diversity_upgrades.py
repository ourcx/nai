from __future__ import annotations

import asyncio
import json
from pathlib import Path

from PIL import Image

from nailong_classifier.application import bot
from nailong_classifier.domain.group_banter import ONLY_KNOW_LINES, TOPICS
from nailong_classifier.domain.meme_remix import remix_fortune
from nailong_classifier.domain.milk_family import (
    COLD_REPLIES,
    FAMILY_CHARACTER_PROFILES,
    FAMILY_CHARACTERS,
    REPEAT_PHRASES,
    describe_family_character,
)
from nailong_classifier.domain.milk_fortune import (
    FORTUNE_CHARACTERS,
    FORTUNE_FACES,
    LUCKY_COLORS,
    MilkFortune,
    make_milk_fortune,
)
from nailong_classifier.domain.milk_fortune_memes import MEME_HEADLINES, MEME_SCENES, MEME_TITLES
from nailong_classifier.integrations import mention_chat


def test_expanded_milk_family_has_complete_profiles_and_valid_assets() -> None:
    assert len(FAMILY_CHARACTERS) >= 60
    assert len(FAMILY_CHARACTERS) == len(set(FAMILY_CHARACTERS))
    asset_dir = Path("src/nailong_classifier/assets/milk-family")
    for character in FAMILY_CHARACTERS:
        assert character in FAMILY_CHARACTER_PROFILES
        assert describe_family_character(character)
        asset_path = asset_dir / f"{character}.png"
        assert asset_path.is_file(), f"Missing milk-family asset for {character}"
        with Image.open(asset_path) as image:
            assert image.width >= 256 and image.height >= 256


def test_mention_chat_randomness_multi_topic_and_general_variety(monkeypatch) -> None:
    monkeypatch.delenv("NAILONG_QWEN_URL", raising=False)

    # 同时命中多个话题时，不应总是锁定第一个话题，而应在匹配的话题间随机切换。
    mixed_message = "今天周一加班好困，还下雨了好冷"
    matching_topics = [t for t in TOPICS if any(cue in mixed_message for cue in t.cues)]
    assert len(matching_topics) >= 3
    seen_topics: set[int] = set()
    for _ in range(60):
        reply = asyncio.run(mention_chat.mention_chat_reply(mixed_message, ""))
        for idx, topic in enumerate(matching_topics):
            if reply in topic.replies:
                seen_topics.add(idx)
    assert len(seen_topics) >= 2

    # 连续多轮闲聊时应持续产出不重复的高多样性回复（包含问句与奶家族客串等）。
    history: list[str] = []
    for _ in range(40):
        reply = asyncio.run(
            mention_chat.mention_chat_reply("今天怎么感觉有点神奇呢？", "", tuple(history))
        )
        assert mention_chat.plain_line(reply)
        assert reply not in history
        history.append(reply)
    assert len(set(history)) == 40


def test_expanded_reply_pools_respect_role_and_format_invariants() -> None:
    assert len(REPEAT_PHRASES) >= 20
    assert len(COLD_REPLIES) >= 24
    assert len(ONLY_KNOW_LINES) >= 12
    assert len(bot.OTHER_REACTIONS) >= 18
    assert len(bot.OTHER_MILKY_REACTIONS) >= 24
    assert len(bot.ZERO_ARG_SPEECH_SAMPLES["nailong"]) >= 8
    assert len(bot.ZERO_ARG_SPEECH_SAMPLES["naiwa"]) >= 8

    for line in (*REPEAT_PHRASES, *COLD_REPLIES):
        assert mention_chat.plain_line(line), f"Rejected line: {line!r}"
        if "鸡腿" in line:
            assert "奶蛙" not in line


def test_daily_fortune_headline_remix_and_card_diversity() -> None:
    assert len(FORTUNE_CHARACTERS) == 7
    assert len(FORTUNE_FACES) == 224
    assert len(LUCKY_COLORS) >= 24
    for character in FORTUNE_CHARACTERS:
        assert len(MEME_TITLES[character]) == 6
        assert all(len(row) >= 12 for row in MEME_TITLES[character])
        assert len(MEME_HEADLINES[character]) == 6
        assert all(len(row) >= 6 for row in MEME_HEADLINES[character])
        assert len(MEME_SCENES[character]) >= 40

    # 同角色、同分数档也能抽出多条不同的签首语，不再固定一句话。
    same_grade_headlines: set[str] = set()
    for idx in range(400):
        fortune = make_milk_fortune(chat_id="chat-div", sender_id=f"u-{idx}", day="2026-12-15")
        if fortune.character == "奶龙" and 60 <= fortune.score < 80:
            same_grade_headlines.add(fortune.headline)
    assert len(same_grade_headlines) >= 4

    # 卡片和文本均展示守护奶家人、幸运色、关键词、状态与签语。
    sample = make_milk_fortune(chat_id="chat-div", sender_id="user-1", day="2026-12-15")
    text = bot.format_milk_fortune(sample, day="2026-12-15", milk_name="奶水豚队长")
    card_json = json.dumps(
        bot.build_milk_fortune_card(sample, day="2026-12-15", milk_name="奶水豚队长"),
        ensure_ascii=False,
    )
    for expected in (
        sample.headline,
        sample.message,
        sample.keyword,
        sample.mood,
        sample.lucky_companion,
        sample.lucky_color,
    ):
        assert expected in text
        assert expected in card_json

    # 梗二创日签在不同身份下应产生多样化文案，不再只有单一模板。
    base_dragon = MilkFortune(
        score=82, banter=75, title="奶龙", keyword="开饭",
        good="吃", avoid="饿", message="原", character="奶龙", chicken_luck=80,
    )
    remixed_dragon = [
        remix_fortune(base_dragon, meme_title="疯狂星期四", identity=f"chat:u-{i}:2026-12-15")
        for i in range(25)
    ]
    assert len({item.headline for item in remixed_dragon}) >= 4
    assert len({item.lucky_item for item in remixed_dragon}) >= 4
    assert len({item.daily_event for item in remixed_dragon}) >= 4

    base_frog = MilkFortune(
        score=72, banter=88, title="奶蛙", keyword="呱",
        good="笑", avoid="催", message="原", character="奶蛙", pond_luck=70,
    )
    remixed_frog = [
        remix_fortune(base_frog, meme_title="疯狂星期四", identity=f"chat:f-{i}:2026-12-15")
        for i in range(25)
    ]
    assert len({item.headline for item in remixed_frog}) >= 4
    assert len({item.lucky_item for item in remixed_frog}) >= 4
    assert len({item.daily_event for item in remixed_frog}) >= 4
