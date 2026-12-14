from __future__ import annotations

import hashlib

from nailong_classifier.application import bot
from nailong_classifier.application.bot import format_milk_fortune, quote_attribution
from nailong_classifier.domain.meme_remix import (
    MILK_NAME_MEME_COMBINATIONS,
    MILK_NAME_MEME_SEEDS,
    meme_character,
    meme_milk_name,
    remix_fortune,
    remix_quote,
    safe_for_auto_remix,
)
from nailong_classifier.domain.milk_fortune import MilkFortune, make_milk_fortune
from nailong_classifier.persistence.storage import BotStore


def test_remix_quote_is_stable_and_marks_the_meme():
    first = remix_quote("接着奏乐接着舞")
    second = remix_quote("接着奏乐接着舞")

    assert first == second
    assert "「接着奏乐接着舞」" in first[0]
    assert first[1] in {"奶龙", "奶蛙"}
    assert first[1] in first[0]


def test_cnmeme_remix_hides_generated_speaker_and_source():
    assert quote_attribution(
        source="cnmeme-remix",
        speaker="现场唯一没在现场的奶蛙",
    ) is None
    assert quote_attribution(
        source="gengwiki",
        speaker="真实人物",
    ) == "真实人物 · 梗Wiki"


def test_meme_milk_name_keeps_the_punchline_short():
    name = meme_milk_name("真拿你没办法，坐好咯")

    assert "坐好咯" in name
    assert len(name) <= 6
    assert name.endswith(("奶龙", "奶蛙"))


def test_explicit_character_in_meme_title_does_not_cross_roles():
    assert meme_milk_name("奶蛙被嫌弃") == "被嫌弃奶蛙"
    assert meme_milk_name("奶龙表情包").endswith("奶龙")
    assert remix_quote("奶蛙被嫌弃")[1] == "奶蛙"


def test_remix_quote_follows_the_assigned_character():
    for title in ("接着奏乐接着舞", "我去不早说", "疯狂星期四"):
        text, speaker = remix_quote(title)

        assert speaker == meme_character(title)
        assert speaker in text


def test_milk_name_options_fall_back_to_normal_names_when_meme_is_taken(monkeypatch, tmp_path):
    monkeypatch.setattr(bot.secrets, "randbelow", lambda _limit: 0)
    monkeypatch.setattr(bot.secrets, "choice", lambda values: values[0])
    title = "真拿你没办法坐好咯"
    meme_name = meme_milk_name(title)
    store = BotStore(tmp_path)
    first = store.assign_milk_name(
        "first", original_name="甲", milk_name=meme_name, exact_name=True,
    )
    second = store.assign_milk_name(
        "second", original_name="王小明", milk_name="奶小明",
        name_options=lambda original: bot.milk_name_options(original, meme_titles=(title, title)),
    )
    assert first.milk_name == meme_name
    assert second.milk_name == f"{bot.MILK_NAME_PREFIXES[0]} 奶小明"


def test_builtin_meme_names_are_distinct_short_and_available_without_cached_titles(monkeypatch):
    monkeypatch.setattr(bot.secrets, "randbelow", lambda _limit: 0)
    expected = {meme_milk_name(title) for title in MILK_NAME_MEME_SEEDS}
    options = bot.milk_name_options("王小明", meme_titles=MILK_NAME_MEME_SEEDS)

    assert len(expected) == len(MILK_NAME_MEME_SEEDS)
    assert all(len(name) <= 6 and name.endswith(("奶龙", "奶蛙")) for name in expected)
    assert {next(options) for _ in expected} == expected


def test_meme_combinations_are_shuffled_as_unique_candidates(monkeypatch):
    monkeypatch.setattr(bot.secrets, "randbelow", lambda _limit: 0)
    combinations = set(MILK_NAME_MEME_COMBINATIONS)
    assert len(combinations) == len(MILK_NAME_MEME_COMBINATIONS)
    assert {"光速宕机奶龙", "光速宕机奶蛙", "偷偷摸鱼奶蛙"} <= combinations
    assert all(len(name) == 6 for name in combinations)

    options = bot.milk_name_options("王小明", meme_names=MILK_NAME_MEME_COMBINATIONS)
    assert {next(options) for _ in combinations} == combinations


def test_auto_remix_filters_sensitive_topics_only_for_generation():
    assert safe_for_auto_remix("疯狂星期四", "周四网络文学")
    assert not safe_for_auto_remix("某个梗", "包含成人性暗示")


def test_remix_fortune_changes_copy_but_preserves_scores_and_character():
    original = MilkFortune(
        score=88,
        banter=66,
        title="元气奶龙",
        keyword="开饭",
        good="吃饭",
        avoid="饿着",
        message="原消息",
        character="奶龙",
        chicken_luck=77,
    )

    remixed = remix_fortune(
        original,
        meme_title="我去不早说",
        identity="chat:user:2026-11-27",
    )

    assert remixed.score == 88
    assert remixed.character == "奶龙"
    assert remixed.chicken_luck == 77
    assert "我去不早说" in remixed.headline
    assert "我去不早说" in remixed.daily_event
    assert "开饭" in remixed.headline
    assert "鸡腿" in remixed.message

    text = format_milk_fortune(
        remixed,
        day="2026-11-27",
        quote_text="这句二创只显示正文。",
        quote_source=None,
    )
    assert "今日语录：这句二创只显示正文。" in text
    assert "梗大全二创" not in text


def test_remix_fortune_uses_naiwa_meme_language_for_naiwa():
    original = MilkFortune(
        score=70,
        banter=90,
        title="捧腹奶蛙",
        keyword="大笑",
        good="围观",
        avoid="解释",
        message="原消息",
        character="奶蛙",
        chicken_luck=20,
    )

    remixed = remix_fortune(
        original,
        meme_title="我去不早说",
        identity="chat:frog:2026-11-27",
    )

    assert remixed.title.endswith("奶蛙")
    assert "理解成在夸自己" in remixed.headline
    assert "全网呼叫奶家人" in remixed.good
    assert "镜头其实没在拍它" in remixed.avoid
    assert "捧腹大笑" in remixed.daily_event


def test_store_remixes_and_freezes_daily_fortune(tmp_path):
    store = BotStore(tmp_path)
    store.upsert_meme_entries(
        source="cnmeme",
        memes=[{
            "source_id": "我去不早说",
            "title": "我去不早说",
            "aliases": [],
            "summary": "群聊误会梗",
            "usage_scenario": "",
            "source_url": "https://cnmeme.wiki/entry/example",
        }],
    )
    day = "2026-11-27"
    chat_id = "chat"
    sender_id = next(
        f"user-{index}"
        for index in range(1000)
        if hashlib.sha256(
            (
                "fortune-remix:"
                f"{store.identity_hash(chat_id)}:{store.identity_hash(f'user-{index}')}:{day}"
            ).encode()
        ).digest()[0] < 180
        and make_milk_fortune(
            chat_id=chat_id,
            sender_id=f"user-{index}",
            day=day,
        ).character in {"奶龙", "奶蛙"}
    )

    first = store.draw_milk_fortune(chat_id=chat_id, sender_id=sender_id, day=day)
    store.upsert_meme_entries(
        source="cnmeme",
        memes=[{
            "source_id": "后来的新梗",
            "title": "后来的新梗",
            "aliases": [],
            "summary": "新摘要",
            "usage_scenario": "",
            "source_url": "https://cnmeme.wiki/entry/new",
        }],
    )
    second = store.draw_milk_fortune(chat_id=chat_id, sender_id=sender_id, day=day)

    assert first.keyword == "我去不早说"
    assert second == first
