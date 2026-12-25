from __future__ import annotations

from datetime import datetime

from nailong_classifier.application.context import MentionRef
from nailong_classifier.application.features.milk_plan import (
    MilkPlanRequest,
    parse_milk_plan_request,
)
from nailong_classifier.domain.milk_shop import (
    MILK_SHOP_BUY_ACTION,
    build_milk_heist_card,
    build_milk_megaphone_card,
    build_milk_shop_card,
    build_milk_shop_receipt_card,
)
from nailong_classifier.persistence.storage import BotStore


def test_parse_milk_shop_commands():
    alice = MentionRef(user_id="feishu:ou_alice", name="张三")
    assert parse_milk_plan_request("奶店") == MilkPlanRequest(action="shop")
    assert parse_milk_plan_request("逛小卖部") == MilkPlanRequest(action="shop")
    assert parse_milk_plan_request("刮刮乐") == MilkPlanRequest(action="scratch")
    assert parse_milk_plan_request("丢炸弹") == MilkPlanRequest(action="bomb")
    assert parse_milk_plan_request("反伤甲") == MilkPlanRequest(action="buy_shield")
    assert parse_milk_plan_request("赐黑称 @张三 荷叶保安", mentions=(alice,)) == MilkPlanRequest(
        action="curse", reason="荷叶保安", target=alice
    )
    assert parse_milk_plan_request("洗白") == MilkPlanRequest(action="clear_curse")
    assert parse_milk_plan_request("买盲盒券") == MilkPlanRequest(action="buy_blind_box")
    assert parse_milk_plan_request("买 改名卡") == MilkPlanRequest(action="buy_rename")
    assert parse_milk_plan_request("打劫 @张三", mentions=(alice,)) == MilkPlanRequest(
        action="heist", target=alice
    )
    assert parse_milk_plan_request("喊话 今晚吃大鸡腿") == MilkPlanRequest(
        action="megaphone", reason="今晚吃大鸡腿", voice="nailong"
    )
    assert parse_milk_plan_request("奶蛙喊话 哈哈哈哈") == MilkPlanRequest(
        action="megaphone", reason="哈哈哈哈", voice="naiwa"
    )


def test_milk_shop_cards_are_valid_card_2_0():
    shop = build_milk_shop_card(viewer_name="奶鸡腿", balance_cents=8850)
    assert shop["schema"] == "2.0"
    assert shop["body"]["padding"] == "0px"
    assert "$88.50" in shop["config"]["summary"]["content"]
    dock_cols = shop["body"]["elements"][-1]["columns"][0]["elements"][0]["columns"]
    assert dock_cols[0]["elements"][0]["behaviors"][0]["value"] == {
        "action": MILK_SHOP_BUY_ACTION,
        "item": "scratch",
    }
    assert dock_cols[1]["elements"][0]["behaviors"][0]["value"] == {
        "action": MILK_SHOP_BUY_ACTION,
        "item": "bomb",
    }
    assert dock_cols[2]["elements"][0]["behaviors"][0]["value"] == {
        "action": MILK_SHOP_BUY_ACTION,
        "item": "shield",
    }

    win_card = build_milk_heist_card(
        succeeded=True,
        robber_name="奶龙",
        target_name="奶蛙",
        ticket_cents=500,
        transfer_cents=1200,
        robber_remaining_cents=5700,
        target_remaining_cents=3800,
        heist_id="HS-1223-0001",
    )
    assert win_card["schema"] == "2.0"
    assert "打劫得手" in win_card["config"]["summary"]["content"]

    mega = build_milk_megaphone_card(
        sender_name="奶龙",
        message="今晚不加班",
        voice_label="奶龙语音",
        remaining_cents=4000,
    )
    assert mega["schema"] == "2.0"
    assert "今晚不加班" in mega["config"]["summary"]["content"]

    receipt = build_milk_shop_receipt_card(
        buyer_name="奶龙",
        item_title="盲盒加抽券",
        price_cents=1500,
        remaining_cents=3500,
        next_tip="现在可以立刻发「奶家族盲盒」再抽一发！",
    )
    assert receipt["schema"] == "2.0"


def test_sqlite_shop_heist_and_resets(tmp_path):
    store = BotStore(tmp_path / "shop.sqlite3")
    now = datetime(2026, 12, 23, 15, 0)
    chat_id = "feishu:oc_shop"
    robber = "feishu:ou_robber"
    target = "feishu:ou_target"

    # Blind box reset returns not_needed if user hasn't drawn today
    w, st = store.buy_blind_box_reset(chat_id=chat_id, user_id=robber, user_name="奶龙", now=now)
    assert w is None and st == "not_needed"

    # Simulate today's blind box draw, then buy reset ($15)
    with store._connect() as conn:
        conn.execute(
            "INSERT INTO milk_family_blind_box_draws "
            "(chat_hash, user_hash, draw_day, character, created_at) "
            "VALUES (?, ?, ?, '奶鸡腿', ?)",
            (
                store.identity_hash(chat_id),
                store.identity_hash(robber),
                "2026-12-23",
                now.isoformat(),
            ),
        )
    w, st = store.buy_blind_box_reset(chat_id=chat_id, user_id=robber, user_name="奶龙", now=now)
    assert st == "ok" and w is not None and w.base_remaining_cents == 3500

    # Forced heist WIN: robber pays $5 ticket ($35 -> $30), steals $5..$20 from target
    res, hst = store.run_milk_heist(
        chat_id=chat_id,
        robber_id=robber,
        robber_name="奶龙",
        target_id=target,
        target_name="奶蛙",
        now=now,
        forced_success=True,
    )
    assert hst == "ok" and res is not None and res.succeeded
    assert 500 <= res.transfer_cents <= 2000
    assert res.robber_remaining_cents == 3000 + res.transfer_cents
    assert res.target_remaining_cents == 5000 - res.transfer_cents

    # Immediate repeat heist hits 10-min cooldown
    res_cd, hst_cd = store.run_milk_heist(
        chat_id=chat_id,
        robber_id=robber,
        robber_name="奶龙",
        target_id=target,
        target_name="奶蛙",
        now=now,
        forced_success=False,
    )
    assert res_cd is None and hst_cd == "cooldown"

    # Forced heist CAUGHT with cooldown disabled: target pays $5 ticket + $10 penalty to robber
    res2, hst2 = store.run_milk_heist(
        chat_id=chat_id,
        robber_id=target,
        robber_name="奶蛙",
        target_id=robber,
        target_name="奶龙",
        cooldown_seconds=0,
        now=now,
        forced_success=False,
    )
    assert hst2 == "ok" and res2 is not None and not res2.succeeded
    assert res2.transfer_cents == 1000


def test_sqlite_scratch_bomb_shield_and_curse(tmp_path):
    store = BotStore(tmp_path / "chaos.sqlite3")
    now = datetime(2026, 12, 23, 15, 30)
    chat_id = "feishu:oc_chaos"
    u1, u2, u3 = "feishu:ou_1", "feishu:ou_2", "feishu:ou_3"

    # 1) Scratch jackpot (roll=0 -> +$100) and forced red packet (roll=30)
    j_res, j_st = store.play_milk_scratch(
        chat_id=chat_id, user_id=u1, user_name="奶一", now=now, forced_roll=0
    )
    assert j_st == "ok" and j_res is not None and j_res.tier == "jackpot"
    assert j_res.reward_cents == 10_000

    f_res, f_st = store.play_milk_scratch(
        chat_id=chat_id, user_id=u1, user_name="奶一", now=now, forced_roll=30
    )
    assert f_st == "ok" and f_res is not None and f_res.tier == "force_red_packet"
    assert f_res.red_packet is not None and f_res.red_packet.total_cents == 1_500

    # 2) Shield reflects curse back onto caster!
    _, sh_st = store.buy_milk_shield(chat_id=chat_id, user_id=u2, user_name="奶二", now=now)
    assert sh_st == "ok"
    c_res, c_st = store.cast_milk_nick_curse(
        chat_id=chat_id,
        caster_id=u1,
        caster_name="奶一",
        target_id=u2,
        target_name="奶二",
        nickname="荷叶保安",
        now=now,
    )
    assert c_st == "ok" and c_res is not None and c_res.reflected
    assert store.active_milk_nick_curse(chat_id, u1, now=now) == "荷叶保安"
    assert store.active_milk_nick_curse(chat_id, u2, now=now) is None

    # Clear curse ($15)
    _, cl_st = store.clear_milk_nick_curse(chat_id=chat_id, user_id=u1, user_name="奶一", now=now)
    assert cl_st == "ok"
    assert store.active_milk_nick_curse(chat_id, u1, now=now) is None

    # 3) Bomb: fuse=2 -> u2 passes safely (+$2), u2 consecutive pass blocked, u3 explodes (-$20)
    bomb_id, b_st = store.create_milk_bomb(
        chat_id=chat_id, starter_id=u1, starter_name="奶一", now=now, forced_fuse=2
    )
    assert b_st == "ok" and bomb_id is not None

    p1, ps1 = store.pass_milk_bomb(
        bomb_id=bomb_id, chat_id=chat_id, passer_id=u2, passer_name="奶二", now=now
    )
    assert ps1 == "passed" and p1 is not None and p1.reward_cents == 200

    _, ps_dup = store.pass_milk_bomb(
        bomb_id=bomb_id, chat_id=chat_id, passer_id=u2, passer_name="奶二", now=now
    )
    assert ps_dup == "consecutive_pass"

    p2, ps2 = store.pass_milk_bomb(
        bomb_id=bomb_id, chat_id=chat_id, passer_id=u3, passer_name="奶三", now=now
    )
    assert ps2 == "exploded" and p2 is not None and p2.exploded and p2.penalty_cents == 2_000
