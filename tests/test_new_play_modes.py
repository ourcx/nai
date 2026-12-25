from __future__ import annotations

import asyncio
import io
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
from test_qq_adapter import event, mock_adapter, reply_text

from nailong_classifier.application import bot
from nailong_classifier.application.services import BackendServices, SerializedPredictor
from nailong_classifier.domain.hall_of_fame import (
    HallOfFameRequest,
    parse_hall_of_fame_command,
    pick_hall_of_fame_roast,
)
from nailong_classifier.domain.milk_brawl import run_milk_brawl, skill_for_character
from nailong_classifier.domain.milk_family import (
    FAMILY_CHARACTERS,
    FAMILY_EASTER_EGG_CHARACTERS,
    FAMILY_HIDDEN_CHARACTERS,
    FAMILY_RARE_CHARACTERS,
    FAMILY_SERIES_MAP,
    family_character_rarity,
    family_character_series,
    match_family_character_guess,
    match_family_easter_egg_trigger,
)
from nailong_classifier.imaging.milk_play import (
    DEFAULT_MILK_FAMILY_DIR,
    render_brawl_vs_banner,
    render_family_album_wall,
    render_hall_of_fame_poster,
    render_silhouette_puzzle,
)
from nailong_classifier.persistence.storage import BotStore


def test_milk_family_series_rarity_and_guess_matching() -> None:
    flattened = [c for members in FAMILY_SERIES_MAP.values() for c in members]
    assert len(flattened) == len(set(flattened)) == len(FAMILY_CHARACTERS) == 109
    assert set(flattened) == set(FAMILY_CHARACTERS)
    assert FAMILY_HIDDEN_CHARACTERS.isdisjoint(FAMILY_RARE_CHARACTERS)
    assert FAMILY_EASTER_EGG_CHARACTERS.isdisjoint(FAMILY_HIDDEN_CHARACTERS)
    assert FAMILY_EASTER_EGG_CHARACTERS.isdisjoint(FAMILY_RARE_CHARACTERS)
    assert set(FAMILY_CHARACTERS) >= FAMILY_EASTER_EGG_CHARACTERS
    assert set(FAMILY_CHARACTERS) >= FAMILY_HIDDEN_CHARACTERS
    assert set(FAMILY_CHARACTERS) >= FAMILY_RARE_CHARACTERS
    assert family_character_rarity("奶露营灯")[0] == "easter_egg"
    assert family_character_rarity("奶平安果")[0] == "easter_egg"
    assert match_family_easter_egg_trigger("字节新年礼盒") == "奶露营灯"
    assert match_family_easter_egg_trigger("TD2") == "奶露营灯"
    assert match_family_easter_egg_trigger("奶平安果") == "奶平安果"
    assert match_family_easter_egg_trigger("圣诞彩蛋") == "奶平安果"
    assert match_family_character_guess("露营灯") == "奶露营灯"
    assert match_family_character_guess("平安果") == "奶平安果"

    for character in FAMILY_CHARACTERS:
        assert family_character_series(character) in FAMILY_SERIES_MAP
        code, label = family_character_rarity(character)
        assert code in {"common", "rare", "hidden", "easter_egg"} and label
        assert skill_for_character(character).name

    assert match_family_character_guess("奶水豚") == "奶水豚"
    assert match_family_character_guess("猜 奶鸡腿！") == "奶鸡腿"
    assert match_family_character_guess("是水豚") == "奶水豚"
    assert match_family_character_guess("宇航员") == "奶宇航员"
    assert match_family_character_guess("随便聊聊") is None


def test_milk_family_album_unlocks_and_silhouette(tmp_path: Path) -> None:
    store = BotStore(tmp_path)

    # 1. 首次抽中 + 全群首发
    u1 = store.record_milk_family_unlock(
        chat_id="c1", user_id="u1", character="奶水豚", display_name="奶友甲",
    )
    assert u1.is_first_time is True
    assert u1.is_group_first is True
    assert u1.draw_count == 1
    assert u1.unlocked_total == 1

    # 2. 同一人再次抽中 -> 重复款
    u1_dup = store.record_milk_family_unlock(
        chat_id="c1", user_id="u1", character="奶水豚", display_name="奶友甲",
    )
    assert u1_dup.is_first_time is False
    assert u1_dup.is_group_first is False
    assert u1_dup.draw_count == 2
    assert u1_dup.unlocked_total == 1

    # 3. 另一人首次抽中同一角色 -> 个人首次，非全群首发
    u2 = store.record_milk_family_unlock(
        chat_id="c1", user_id="u2", character="奶水豚", display_name="奶友乙",
    )
    assert u2.is_first_time is True
    assert u2.is_group_first is False

    # 4. 赠送重复款：甲有 2 只可送给丙，送完后剩 1 只不可再送
    ok, _, gift_unlock = store.gift_milk_family_character(
        chat_id="c1", sender_id="u1", receiver_id="u3", receiver_name="奶友丙", character="奶水豚",
    )
    assert ok and gift_unlock is not None and gift_unlock.is_first_time is True
    ok2, reason2, _ = store.gift_milk_family_character(
        chat_id="c1", sender_id="u1", receiver_id="u3", receiver_name="奶友丙", character="奶水豚",
    )
    assert not ok2 and "至少有 2 只" in reason2

    # 5. 剪影猜角色：猜错保持开启，猜对得分并自动解锁图鉴
    round_ = store.start_silhouette_round(chat_id="c1", character="奶布丁")
    assert round_.character == "奶布丁"
    wrong = store.settle_silhouette_round(
        chat_id="c1", guess="奶猫", sender_id="u1", display_name="奶友甲",
    )
    assert wrong is not None and not wrong.correct and not wrong.first_correct
    win = store.settle_silhouette_round(
        chat_id="c1", guess="奶布丁", sender_id="u1", display_name="奶友甲",
    )
    assert win is not None and win.first_correct and win.score == 1
    assert win.unlock is not None and win.unlock.is_first_time and win.unlock.is_group_first
    assert store.open_silhouette_round(chat_id="c1") is None
    assert store.silhouette_ranking(chat_id="c1") == [("奶友甲", 1)]

    # 6. 视觉渲染：剪影图 & 65 格图鉴墙
    sil_png = render_silhouette_puzzle(DEFAULT_MILK_FAMILY_DIR / "奶布丁.png")
    with Image.open(io.BytesIO(sil_png)) as im:
        assert im.format == "PNG" and im.size == (640, 720)
    wall_png = render_family_album_wall(
        store.milk_family_album(chat_id="c1", user_id="u1"), owner_name="奶友甲",
    )
    with Image.open(io.BytesIO(wall_png)) as im:
        assert im.format == "PNG" and im.width > 1000 and im.height > 1000


def test_milk_brawl_engine_storage_and_vs_renderer(tmp_path: Path) -> None:
    store = BotStore(tmp_path)
    brawl = run_milk_brawl(
        left_id="u1", left_name="奶友甲", left_character="奶水豚", left_fortune_score=85,
        right_id="u2", right_name="奶友乙", right_character="奶鸡腿", right_fortune_score=72,
    )
    assert brawl.winner_side in {"left", "right"}
    assert 1 <= len(brawl.rounds) <= 7
    assert brawl.twist
    assert brawl.winner.end_hp >= brawl.loser.end_hp

    winner_rec, loser_rec = store.record_milk_brawl(
        chat_id="c1",
        winner_id=brawl.winner.user_id,
        winner_name=brawl.winner.display_name,
        loser_id=brawl.loser.user_id,
        loser_name=brawl.loser.display_name,
        reward=brawl.drumstick_reward,
    )
    assert winner_rec.wins == 1 and winner_rec.drumsticks == 7 and winner_rec.win_streak == 1
    assert loser_rec.losses == 1 and loser_rec.drumsticks == 4 and loser_rec.win_streak == 0
    board = store.milk_brawl_leaderboard(chat_id="c1")
    assert board[0].display_name == brawl.winner.display_name

    vs_png = render_brawl_vs_banner(
        left_character="奶水豚", left_name="奶友甲",
        right_character="奶鸡腿", right_name="奶友乙",
        winner_side=brawl.winner_side,
    )
    with Image.open(io.BytesIO(vs_png)) as im:
        assert im.format == "PNG" and im.size == (880, 380)


def test_hall_of_fame_parsing_storage_dedup_and_poster(tmp_path: Path) -> None:
    assert parse_hall_of_fame_command("入典") == HallOfFameRequest("enshrine", "")
    assert parse_hall_of_fame_command("记小本本 今天准点下班") == HallOfFameRequest(
        "enshrine", "今天准点下班",
    )
    assert parse_hall_of_fame_command("随机入典") == HallOfFameRequest("random")
    assert parse_hall_of_fame_command("群聊黑历史") == HallOfFameRequest("random")
    assert parse_hall_of_fame_command("入典榜") == HallOfFameRequest("board")
    assert parse_hall_of_fame_command("普通闲聊") is None

    store = BotStore(tmp_path)
    roast = pick_hall_of_fame_roast()
    entry1, is_new1 = store.add_hall_of_fame_quote(
        chat_id="c1",
        source_message_id="msg-1",
        author_id="u1",
        author_name="张三",
        author_milk_name="摸鱼奶龙",
        quote_text="今天谁也别拦我干饭！",
        roast_text=roast,
        nominator_id="u2",
        day="2026-12-15",
    )
    assert is_new1 is True and entry1.entry_no == 1
    entry_dup, is_new_dup = store.add_hall_of_fame_quote(
        chat_id="c1",
        source_message_id="msg-1",
        author_id="u1",
        author_name="张三",
        author_milk_name="摸鱼奶龙",
        quote_text="今天谁也别拦我干饭！",
        roast_text=roast,
        nominator_id="u3",
        day="2026-12-15",
    )
    assert is_new_dup is False and entry_dup.entry_no == 1

    picked = store.random_hall_of_fame_quote(chat_id="c1")
    assert picked is not None and picked.quote_text == "今天谁也别拦我干饭！"
    total, recent, top = store.hall_of_fame_summary(chat_id="c1")
    assert total == 1 and len(recent) == 1 and top == [("摸鱼奶龙", 1)]

    poster_png = render_hall_of_fame_poster(
        quote_text=entry1.quote_text,
        author_name=entry1.author_name,
        author_milk_name=entry1.author_milk_name,
        roast_text=entry1.roast_text,
        day=entry1.created_day,
        entry_no=entry1.entry_no,
    )
    with Image.open(io.BytesIO(poster_png)) as im:
        assert im.format == "PNG" and im.width == 820 and im.height > 300


def test_bot_end_to_end_new_play_modes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    monkeypatch.setattr(bot, "COLD_PERCENT", 0)
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.random_push_probability = args.douyin_video_push_probability = 0
    store = BotStore(tmp_path)
    predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.65))
    services = BackendServices(
        predictor, store, inference_dispatcher=bot.InferenceDispatcher(predictor),
    )

    async def exercise() -> None:
        adapter, calls = await mock_adapter(visual_cards=False)

        async def connect_events() -> None:
            # 1. 盲盒首次解锁提示 + 当日二次抽盲盒限流 + 奶家族图鉴
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("奶家族盲盒", id="m1"))
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("奶家族盲盒", id="m1b"))
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("奶家族图鉴", id="m2"))
            # 2. 猜剪影 + 抢答
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("猜剪影", id="m3"))
            chat_id = adapter.normalize_message("GROUP_AT_MESSAGE_CREATE", event("猜剪影")).chat_id
            open_round = store.open_silhouette_round(chat_id=chat_id)
            assert open_round is not None
            await adapter.handle_event(
                "GROUP_AT_MESSAGE_CREATE", event(open_round.character, id="m4"),
            )
            # 3. 奶家族大乱斗 + 鸡腿榜
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("大乱斗", id="m5"))
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("鸡腿榜", id="m6"))
            # 4. 入典 + 随机入典 + 入典榜
            await adapter.handle_event(
                "GROUP_AT_MESSAGE_CREATE", event("入典 今天也要准点下班", id="m7"),
            )
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("随机入典", id="m8"))
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("入典榜", id="m9"))
            # 5. 字节新年礼盒限定彩蛋「奶露营灯」
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("字节新年礼盒", id="m10"))

        monkeypatch.setattr(adapter, "connect", connect_events)
        try:
            await bot.run_adapter(args, adapter, services)
        finally:
            await adapter.close()

        messages = [payload for path, payload in calls if path.endswith("/messages")]
        assert len(messages) == 11
        assert "全群首发" in reply_text(messages[0])
        assert "今天已经开过" in reply_text(messages[1])
        assert "奶家族图鉴" in reply_text(messages[2])
        assert "剪影猜猜看" in reply_text(messages[3])
        assert "抢答对了" in reply_text(messages[4])
        assert "奶家族大乱斗" in reply_text(messages[5])
        assert "鸡腿富豪榜" in reply_text(messages[6])
        assert "已永久入典" in reply_text(messages[7])
        assert "群聊黑历史回放" in reply_text(messages[8])
        assert "奶家典中典" in reply_text(messages[9])
        assert "奶露营灯" in reply_text(messages[10])

    asyncio.run(exercise())


def test_silhouette_multi_round_attribution_reversed_names_and_card_form(tmp_path: Path) -> None:
    assert match_family_character_guess("幽灵奶") == "奶幽灵"
    assert match_family_character_guess("水豚奶") == "奶水豚"
    assert match_family_character_guess("这是奶幽灵吗？") == "奶幽灵"
    assert match_family_character_guess("蛙") is None
    assert match_family_character_guess("蛙", allow_short=True) == "奶蛙"

    store = BotStore(tmp_path)
    r1 = store.start_silhouette_round(chat_id="c1", character="奶幽灵")
    r2 = store.start_silhouette_round(chat_id="c1", character="奶水豚")
    store.bind_silhouette_card(round_id=r1.id, card_message_id="feishu:m:card1", puzzle_image_key="img1")
    store.bind_silhouette_card(round_id=r2.id, card_message_id="feishu:m:card2", puzzle_image_key="img2")

    # 两道题并存，针对卡片1的错误作答只记在卡片1上
    wrong = store.settle_silhouette_round(
        chat_id="c1",
        guess="奶猫",
        sender_id="u1",
        display_name="小明",
        card_message_id="feishu:m:card1",
        raw_guess="奶猫",
    )
    assert wrong is not None and not wrong.correct and wrong.round_id == r1.id
    assert any("小明" in line for line in wrong.attempts)
    assert store.silhouette_round_by_id(round_id=r2.id).attempts == ()

    # 小红在卡片1答对「幽灵奶」-> 只结算卡片1，卡片2仍保持开放
    win1 = store.settle_silhouette_round(
        chat_id="c1",
        guess=match_family_character_guess("幽灵奶", allow_short=True) or "",
        sender_id="u2",
        display_name="小红",
        card_message_id="feishu:m:card1",
        raw_guess="幽灵奶",
    )
    assert win1 is not None and win1.first_correct and win1.round_id == r1.id
    assert win1.winner_name == "小红"
    assert store.has_open_silhouette_round(chat_id="c1") is True

    # 卡片1已被答出，再提交返回 already_settled 且标明是谁答对的
    late = store.settle_silhouette_round(
        chat_id="c1",
        guess="奶幽灵",
        sender_id="u3",
        display_name="小蓝",
        card_message_id="feishu:m:card1",
    )
    assert late is not None and late.already_settled and late.winner_name == "小红"

    # 不指定卡片直接回复「奶水豚」-> 自动匹配并结算仍开放的卡片2
    win2 = store.settle_silhouette_round(
        chat_id="c1",
        guess="奶水豚",
        sender_id="u3",
        display_name="小蓝",
    )
    assert win2 is not None and win2.first_correct and win2.round_id == r2.id
    assert store.has_open_silhouette_round(chat_id="c1") is False

    # 验证飞书 2.0 交互卡片结构（含 form/input/submit/update_multi 与答对态归属）
    open_card = bot.build_silhouette_card(
        round_id=r1.id,
        series="经典奇遇系",
        rarity_label="稀有 ★★",
        image_key="img1",
        state="open",
        attempts=wrong.attempts,
    )
    assert open_card["config"]["update_multi"] is True
    forms = [el for el in open_card["body"]["elements"] if el.get("tag") == "form"]
    assert len(forms) == 1
    assert any(
        el.get("tag") == "input" and el.get("name") == bot.SILHOUETTE_GUESS_FIELD
        for el in forms[0]["elements"]
    )
    solved_card = bot.build_silhouette_card(
        round_id=r1.id,
        series="经典奇遇系",
        rarity_label="稀有 ★★",
        image_key="img_reveal",
        state="solved",
        character="奶幽灵",
        bio="飘在半空的奶幽灵",
        attempts=win1.attempts,
        winner_label="小红",
        winner_open_id="ou_red",
        score=1,
        unlock_note="🏆 全群首发！",
    )
    assert solved_card["header"]["template"] == "green"
    assert not any(el.get("tag") == "form" for el in solved_card["body"]["elements"])
    assert any(
        "<at id=ou_red></at>" in str(el.get("content", ""))
        for el in solved_card["body"]["elements"]
    )
