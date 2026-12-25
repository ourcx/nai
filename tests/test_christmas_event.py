from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from nailong_classifier.application.context import MentionRef, MessageContext
from nailong_classifier.application.features.christmas import parse_christmas_command
from nailong_classifier.domain.christmas_event import (
    CHRISTMAS_APPLE_BITE_ACTION,
    CHRISTMAS_EGG_CHARACTER,
    CHRISTMAS_EVENT_FORCE_ENV,
    CHRISTMAS_STOCKING_OPEN_ACTION,
    build_apple_leaderboard_card,
    build_christmas_hub_card,
    build_cyber_apple_card,
    build_stocking_card,
    is_christmas_event_active,
)
from nailong_classifier.domain.milk_brawl import skill_for_character
from nailong_classifier.domain.milk_family import (
    FAMILY_CHARACTERS,
    FAMILY_EASTER_EGG_CHARACTERS,
    match_family_easter_egg_trigger,
)
from nailong_classifier.persistence.storage import LOCAL_TIMEZONE, BotStore


def _ctx(
    text: str,
    *,
    mentioned_bot: bool = True,
    mentions: tuple[MentionRef, ...] = (),
) -> MessageContext:
    return MessageContext(
        platform="feishu",
        chat_id="chat_xmas",
        chat_type="group",
        message_id="msg_1",
        sender_id="u_alice",
        sender_name="Alice",
        content_type="text",
        text=text,
        mentioned_bot=mentioned_bot,
        mentions=mentions,
    )


def test_christmas_event_window_and_env_override(monkeypatch) -> None:
    monkeypatch.delenv(CHRISTMAS_EVENT_FORCE_ENV, raising=False)
    assert is_christmas_event_active(date(2026, 12, 23)) is False
    assert is_christmas_event_active(date(2026, 12, 24)) is True
    assert is_christmas_event_active(date(2026, 12, 25)) is True
    assert is_christmas_event_active(date(2026, 12, 27)) is True
    assert is_christmas_event_active(date(2026, 12, 28)) is False

    monkeypatch.setenv(CHRISTMAS_EVENT_FORCE_ENV, "1")
    assert is_christmas_event_active(date(2026, 7, 1)) is True

    monkeypatch.setenv(CHRISTMAS_EVENT_FORCE_ENV, "0")
    assert is_christmas_event_active(date(2026, 12, 25)) is False


def test_christmas_command_parsing() -> None:
    target = MentionRef(user_id="u_bob", name="Bob", is_bot=False)

    req = parse_christmas_command(_ctx("送平安果 @_user_2 平安夜快乐！", mentions=(target,)))
    assert req is not None
    assert req.action == "send_apple"
    assert req.target == target
    assert req.text_arg == "平安夜快乐！"

    # 飞书真实消息体：bot mention.name 为「我是奶龙」但群昵称带「naiva」后缀
    bot_mention = MentionRef(user_id="u_bot", name="我是奶龙", is_bot=True)
    req_feishu = parse_christmas_command(
        _ctx("@我是奶龙 naiva 送平安果 @Bob 祝你明天奶运100分", mentions=(bot_mention, target))
    )
    assert req_feishu is not None
    assert req_feishu.action == "send_apple"
    assert req_feishu.target == target
    assert req_feishu.text_arg == "祝你明天奶运100分"

    req_bite = parse_christmas_command(_ctx("咬平安果 xmas1234"))
    assert req_bite is not None
    assert req_bite.action == "bite_apple"
    assert req_bite.apple_id == "xmas1234"

    req_my = parse_christmas_command(_ctx("我的平安果"))
    assert req_my is not None and req_my.action == "my_apples"

    req_lb = parse_christmas_command(_ctx("平安果榜"))
    assert req_lb is not None and req_lb.action == "apple_leaderboard"

    req_hang = parse_christmas_command(_ctx("挂圣诞袜 明年不加班"))
    assert req_hang is not None
    assert req_hang.action == "hang_stocking"
    assert req_hang.text_arg == "明年不加班"

    req_open = parse_christmas_command(_ctx("拆圣诞袜"))
    assert req_open is not None and req_open.action == "open_stocking"

    req_hub = parse_christmas_command(_ctx("圣诞特别篇"))
    assert req_hub is not None and req_hub.action == "hub"

    # 彩蛋口令「奶平安果」不应被圣诞命令吞掉，应交由 milk_family_easter_egg 处理
    assert parse_christmas_command(_ctx("奶平安果")) is None
    assert match_family_easter_egg_trigger("奶平安果") == CHRISTMAS_EGG_CHARACTER


def test_cyber_apple_and_stocking_storage_flow(tmp_path: Path) -> None:
    store = BotStore(tmp_path / "bot.sqlite")
    now = datetime(2026, 12, 24, 20, 0, 0, tzinfo=LOCAL_TIMEZONE)

    # 1. 不能给自己送平安果
    rec, status, _ = store.send_cyber_apple(
        chat_id="c1",
        sender_id="u1",
        sender_name="Alice",
        recipient_id="u1",
        recipient_name="Alice",
        blessing="自娱自乐",
        tier_code="fuji",
        now=now,
    )
    assert rec is None and status == "self_target"

    # 2. 每日最多送 3 颗
    apples = []
    for i, tier in enumerate(("golden_ssr", "sugar_heart", "fuji"), start=1):
        rec, status, count = store.send_cyber_apple(
            chat_id="c1",
            sender_id="u1",
            sender_name="Alice",
            recipient_id="u2",
            recipient_name="Bob",
            blessing=f"祝福 {i}",
            tier_code=tier,
            daily_limit=3,
            now=now,
        )
        assert rec is not None and status == "sent" and count == i
        apples.append(rec)

    rec4, status4, count4 = store.send_cyber_apple(
        chat_id="c1",
        sender_id="u1",
        sender_name="Alice",
        recipient_id="u2",
        recipient_name="Bob",
        blessing="第四颗",
        tier_code="fuji",
        daily_limit=3,
        now=now,
    )
    assert rec4 is None and status4 == "daily_limit" and count4 == 3

    # 3. 非收礼人不能偷咬
    golden = apples[0]
    _, not_rcpt = store.bite_cyber_apple(
        chat_id="c1",
        apple_id=golden.apple_id,
        claimer_id="u3",
        claimer_name="Charlie",
        reward_cents=1500,
        bite_quote="偷吃失败",
        unlock_egg_character=CHRISTMAS_EGG_CHARACTER,
        now=now,
    )
    assert not_rcpt == "not_recipient"

    # 4. 收礼人咬开传说金苹果：获得奶币 + 点亮「奶平安果」图鉴
    before_wallet = store.get_milk_plan_wallet("u2", display_name="Bob", now=now)
    opened, st = store.bite_cyber_apple(
        chat_id="c1",
        apple_id=golden.apple_id,
        claimer_id="u2",
        claimer_name="Bob",
        reward_cents=1600,
        bite_quote="金光炸屏！",
        unlock_egg_character=CHRISTMAS_EGG_CHARACTER,
        now=now,
    )
    assert opened is not None and st == "opened"
    assert opened.opened is True
    assert opened.reward_cents == 1600
    assert opened.egg_unlocked is True

    after_wallet = store.get_milk_plan_wallet("u2", display_name="Bob", now=now)
    assert after_wallet.booster_total_cents == before_wallet.booster_total_cents + 1600

    album = store.milk_family_album(chat_id="c1", user_id="u2")
    assert album.get(CHRISTMAS_EGG_CHARACTER, 0) == 1

    # 5. 重复咬开被拒绝
    _, dup = store.bite_cyber_apple(
        chat_id="c1",
        apple_id=golden.apple_id,
        claimer_id="u2",
        claimer_name="Bob",
        reward_cents=1600,
        bite_quote="再咬一次",
        now=now,
    )
    assert dup == "already_opened"

    # 6. 我的平安果 & 平安果榜
    my = store.my_christmas_apples(chat_id="c1", user_id="u2", season_year=2026, now=now)
    assert my.received_count == 3
    assert my.opened_count == 1
    assert my.golden_count == 1
    assert len(my.unopened) == 2

    lb = store.christmas_apple_leaderboard(chat_id="c1", season_year=2026)
    assert lb.total_apples == 3
    assert lb.top_receivers[0] == ("Bob", 3, 1)
    assert lb.top_senders[0] == ("Alice", 3)

    # 7. 挂圣诞袜 -> 更新愿望 -> 拆圣诞袜
    st1, s_status1 = store.hang_christmas_stocking(
        chat_id="c1",
        user_id="u1",
        user_name="Alice",
        wish="想要一台新电脑",
        season_year=2026,
        now=now,
    )
    assert s_status1 == "created" and st1.total_group_stockings == 1

    st2, s_status2 = store.hang_christmas_stocking(
        chat_id="c1",
        user_id="u1",
        user_name="Alice",
        wish="还是暴富加鸡腿吧",
        season_year=2026,
        now=now,
    )
    assert s_status2 == "updated" and st2.wish == "还是暴富加鸡腿吧"

    snap_before = store.christmas_tree_snapshot(chat_id="c1", viewer_id="u1", season_year=2026)
    assert snap_before.total_apples == 3
    assert snap_before.viewer_has_stocking is True
    assert snap_before.viewer_stocking_opened is False

    opened_st, o_status = store.open_christmas_stocking(
        chat_id="c1",
        user_id="u1",
        user_name="Alice",
        season_year=2026,
        reward_cents=1200,
        santa_reply="圣诞奶龙回礼！",
        unlock_egg_character=CHRISTMAS_EGG_CHARACTER,
        now=now,
    )
    assert opened_st is not None and o_status == "opened"
    assert opened_st.reward_cents == 1200
    assert opened_st.egg_unlocked is True

    alice_album = store.milk_family_album(chat_id="c1", user_id="u1")
    assert alice_album.get(CHRISTMAS_EGG_CHARACTER, 0) == 1


def test_christmas_cards_and_assets() -> None:
    assert CHRISTMAS_EGG_CHARACTER in FAMILY_CHARACTERS
    assert CHRISTMAS_EGG_CHARACTER in FAMILY_EASTER_EGG_CHARACTERS
    assert skill_for_character(CHRISTMAS_EGG_CHARACTER).name == "赛博平安果暴击"

    assets_dir = Path(__file__).resolve().parents[1] / "src/nailong_classifier/assets"
    assert (assets_dir / "card-banner-christmas.png").is_file()
    assert (assets_dir / "milk-family" / "奶平安果.png").is_file()

    c_unopened = build_cyber_apple_card(
        apple_id="xmas0001",
        sender_name="Alice",
        recipient_name="Bob",
        blessing="平安夜快乐",
        tier_code="fuji",
        opened=False,
    )
    assert c_unopened["schema"] == "2.0"
    assert CHRISTMAS_APPLE_BITE_ACTION in str(c_unopened)

    c_opened = build_cyber_apple_card(
        apple_id="xmas0001",
        sender_name="Alice",
        recipient_name="Bob",
        blessing="平安夜快乐",
        tier_code="golden_ssr",
        opened=True,
        reward_cents=1800,
        bite_quote="欧皇降临",
        egg_unlocked=True,
    )
    assert CHRISTMAS_EGG_CHARACTER in str(c_opened)

    c_stocking = build_stocking_card(
        year=2026,
        owner_name="Alice",
        wish="暴富",
        opened=False,
        total_group_stockings=2,
    )
    assert CHRISTMAS_STOCKING_OPEN_ACTION in str(c_stocking)

    c_hub = build_christmas_hub_card(
        year=2026,
        active=True,
        stockings=(("Alice", "暴富", False),),
        total_apples=5,
        viewer_has_stocking=True,
        viewer_stocking_opened=False,
        viewer_name="Alice",
    )
    assert "奶家圣诞特别篇" in str(c_hub)

    c_lb = build_apple_leaderboard_card(
        year=2026,
        top_receivers=(("Bob", 3, 1),),
        top_senders=(("Alice", 3),),
        total_apples=3,
    )
    assert "赛博平安果榜" in str(c_lb)
