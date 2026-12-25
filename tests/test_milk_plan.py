from __future__ import annotations

from datetime import datetime

from nailong_classifier.application.context import MentionRef, MessageContext
from nailong_classifier.application.features.milk_plan import (
    MilkPlanFeature,
    MilkPlanRequest,
    parse_milk_plan_request,
)
from nailong_classifier.application.response import ResponsePlan
from nailong_classifier.domain.milk_plan import (
    MILK_PLAN_PAY_ACTION,
    build_milk_plan_paid_card,
    build_milk_plan_quota,
    build_milk_plan_quote_card,
    build_milk_plan_usage_card,
    calculate_milk_plan_quote,
    format_milk_plan_paid_text,
    format_milk_plan_quote_text,
    format_milk_plan_usage_text,
)


def test_calculate_milk_plan_quote_matches_95_percent_subsidy():
    now = datetime(2026, 12, 22, 14, 10)
    quote = calculate_milk_plan_quote("奶鸡腿大王", units=10, reason="需求加急", now=now)
    assert quote.beneficiary == "奶鸡腿大王"
    assert quote.units == 10
    assert quote.original_cny == 67.10
    assert quote.member_cny == 3.36
    assert quote.subsidy_cny == 63.74
    assert quote.subsidy_pct == 95
    assert quote.expires_clock == "14:25"
    assert quote.order_id.startswith("NL-1222-")


def test_build_milk_plan_quota_is_deterministic_per_day_and_supports_boosters():
    now = datetime(2026, 12, 22, 14, 10)
    q1 = build_milk_plan_quota("feishu:ou_abc", "奶龙", now=now)
    q2 = build_milk_plan_quota("feishu:ou_abc", "奶龙", now=now)
    assert q1 == q2
    assert q1.reset_days == 10
    assert abs((q1.used_units + q1.remaining_units) - q1.total_units) <= 0.02

    boosted = build_milk_plan_quota(
        "feishu:ou_abc",
        "奶龙",
        now=now,
        extra_booster_units=20.0,
        extra_booster_count=2,
    )
    assert boosted.booster_count == q1.booster_count + 2
    assert boosted.booster_total == round(q1.booster_total + 20.0, 2)


def test_card_builders_produce_valid_card_2_0_payloads():
    now = datetime(2026, 12, 22, 14, 10)
    quota = build_milk_plan_quota("feishu:ou_abc", "奶鸡腿", now=now)
    usage_card = build_milk_plan_usage_card(quota, now=now)
    assert usage_card["schema"] == "2.0"
    assert usage_card["config"]["width_mode"] == "compact"
    assert "奶鸡腿的奶力余量" in usage_card["config"]["summary"]["content"]
    assert "奶鸡腿的奶力余量" in format_milk_plan_usage_text(quota)

    quote = calculate_milk_plan_quote("奶鸡腿", units=20, reason="买大鸡腿", now=now)
    quote_card = build_milk_plan_quote_card(quote, qr_img_key="img_v3_test_qr")
    assert quote_card["schema"] == "2.0"
    dock = quote_card["body"]["elements"][-1]["columns"][0]["elements"]
    assert any(
        elem.get("tag") == "button"
        and elem["behaviors"][0]["value"]["action"] == MILK_PLAN_PAY_ACTION
        and elem["behaviors"][0]["value"]["units"] == 20
        for elem in dock
    )
    assert "奶鸡腿向你收奶币" in format_milk_plan_quote_text(quote)

    # Without QR image key, card should still render cleanly without broken img tag.
    quote_card_no_qr = build_milk_plan_quote_card(quote, qr_img_key=None)
    dock_no_qr = quote_card_no_qr["body"]["elements"][-1]["columns"][0]["elements"]
    assert not any(elem.get("tag") == "column_set" for elem in dock_no_qr)

    paid_card = build_milk_plan_paid_card(
        beneficiary="奶鸡腿",
        payer_name="西格玛奶蛙",
        units=20,
        member_cny=6.71,
        reason="买大鸡腿",
        order_id=quote.order_id,
    )
    assert paid_card["schema"] == "2.0"
    assert "西格玛奶蛙" in paid_card["config"]["summary"]["content"]
    assert "西格玛奶蛙" in format_milk_plan_paid_text(
        beneficiary="奶鸡腿",
        payer_name="西格玛奶蛙",
        units=20,
        member_cny=6.71,
        reason="买大鸡腿",
    )


def test_parse_milk_plan_requests_and_mentions():
    alice = MentionRef(user_id="feishu:ou_alice", name="张三")

    assert parse_milk_plan_request("奶龙额度") == MilkPlanRequest(action="usage")
    assert parse_milk_plan_request("奶力") == MilkPlanRequest(action="usage")
    assert parse_milk_plan_request("看看我的奶力") == MilkPlanRequest(action="usage")
    assert parse_milk_plan_request("/plan-usage") == MilkPlanRequest(action="usage")
    assert parse_milk_plan_request(
        "@我是奶龙 naiva 查奶力",
        all_mentions=(MentionRef(user_id="feishu:bot", name="我是奶龙 naiva", is_bot=True),),
        mentioned_bot=True,
    ) == MilkPlanRequest(action="usage")
    assert parse_milk_plan_request("查奶力 @_user_1", mentions=(alice,)) == MilkPlanRequest(
        action="usage", target=alice
    )

    assert parse_milk_plan_request("收款") == MilkPlanRequest(action="quote", units=10, reason="")
    assert parse_milk_plan_request("投币") == MilkPlanRequest(action="quote", units=10, reason="")
    assert parse_milk_plan_request("奶龙收款") == MilkPlanRequest(
        action="quote", units=10, reason=""
    )
    assert parse_milk_plan_request("/pay 30 买大鸡腿") == MilkPlanRequest(
        action="quote", units=30, reason="买大鸡腿"
    )
    assert parse_milk_plan_request(
        "给 @张三 投币 50 需求排第一", mentions=(alice,)
    ) == MilkPlanRequest(
        action="quote", units=50, reason="需求排第一", target=alice
    )
    assert parse_milk_plan_request("求投喂 买鸡腿救急") == MilkPlanRequest(
        action="quote", units=10, reason="买鸡腿救急"
    )

    assert parse_milk_plan_request("奶龙到账 20 鸡腿到位") == MilkPlanRequest(
        action="paid", units=20, reason="鸡腿到位"
    )
    assert parse_milk_plan_request("奶币榜") == MilkPlanRequest(action="leaderboard")
    assert parse_milk_plan_request("本群奶力富豪榜") == MilkPlanRequest(action="leaderboard")
    assert parse_milk_plan_request("发红包 50 5 恭喜发财") == MilkPlanRequest(
        action="red_packet", units=50, count=5, reason="恭喜发财"
    )
    assert parse_milk_plan_request("发红包 30") == MilkPlanRequest(
        action="red_packet", units=30, count=5, reason=""
    )
    assert parse_milk_plan_request("奶币红包") == MilkPlanRequest(
        action="red_packet", units=20, count=5, reason=""
    )
    assert parse_milk_plan_request("普通聊天内容") is None


def test_sqlite_milk_red_packet_flow_and_conservation(tmp_path):
    from nailong_classifier.domain.milk_plan import (
        MILK_RED_PACKET_CLAIM_ACTION,
        build_milk_red_packet_card,
        pick_red_packet_worst_roast,
    )
    from nailong_classifier.persistence.storage import BotStore

    store = BotStore(tmp_path / "rp.sqlite3")
    now = datetime(2026, 12, 22, 16, 0)
    chat_id = "feishu:oc_rp_chat"
    boss_id = "feishu:ou_boss"
    u1, u2, u3 = "feishu:ou_u1", "feishu:ou_u2", "feishu:ou_u3"

    # Boss sends $30 split into 3 shares (deducted from $50 base -> $20 left)
    pkt, status = store.create_milk_red_packet(
        chat_id=chat_id,
        sender_id=boss_id,
        sender_name="奶老板",
        total_cents=3000,
        total_count=3,
        blessing="鸡腿管够",
        now=now,
    )
    assert status == "ok" and pkt is not None
    boss_w = store.get_milk_plan_wallet(boss_id, display_name="奶老板", now=now)
    assert boss_w.base_remaining_cents == 2000

    # Open card has claim button
    open_card = build_milk_red_packet_card(
        packet_id=pkt.packet_id,
        sender_name=pkt.sender_name,
        total_cents=pkt.total_cents,
        remaining_cents=pkt.remaining_cents,
        total_count=pkt.total_count,
        claimed_count=0,
        blessing=pkt.blessing,
        status="open",
        claims=(),
    )
    assert open_card["schema"] == "2.0"
    dock = open_card["body"]["elements"][-1]["columns"][0]["elements"]
    assert dock[0]["behaviors"][0]["value"]["action"] == MILK_RED_PACKET_CLAIM_ACTION

    # 3 users claim; duplicate claim rejected; exact cent sum == 3000
    r1, s1 = store.claim_milk_red_packet(
        packet_id=pkt.packet_id, chat_id=chat_id, claimer_id=u1, claimer_name="奶一", now=now
    )
    assert s1 == "claimed" and r1 is not None and r1.claimed_cents >= 1
    dup, s_dup = store.claim_milk_red_packet(
        packet_id=pkt.packet_id, chat_id=chat_id, claimer_id=u1, claimer_name="奶一", now=now
    )
    assert dup is None and s_dup == "already_claimed"

    r2, s2 = store.claim_milk_red_packet(
        packet_id=pkt.packet_id, chat_id=chat_id, claimer_id=u2, claimer_name="奶二", now=now
    )
    assert s2 == "claimed" and r2 is not None

    r3, s3 = store.claim_milk_red_packet(
        packet_id=pkt.packet_id, chat_id=chat_id, claimer_id=u3, claimer_name="奶三", now=now
    )
    assert s3 == "finished" and r3 is not None
    assert r1.claimed_cents + r2.claimed_cents + r3.claimed_cents == 3000
    assert r3.best_claim is not None and r3.worst_claim is not None

    # 4th user sees empty
    r4, s4 = store.claim_milk_red_packet(
        packet_id=pkt.packet_id,
        chat_id=chat_id,
        claimer_id="feishu:ou_u4",
        claimer_name="奶四",
        now=now,
    )
    assert r4 is None and s4 == "empty"

    # Finished card tags 今日吸奶王 & worst roast
    fin_card = build_milk_red_packet_card(
        packet_id=r3.packet.packet_id,
        sender_name=r3.packet.sender_name,
        total_cents=r3.packet.total_cents,
        remaining_cents=0,
        total_count=3,
        claimed_count=3,
        blessing=r3.packet.blessing,
        status="finished",
        claims=tuple((c.claimer_hash, c.claimer_name, c.amount_cents) for c in r3.packet.claims),
    )
    claim_md = fin_card["body"]["elements"][2]["columns"][0]["elements"][0]["content"]
    assert "今日吸奶王" in claim_md
    roast = pick_red_packet_worst_roast(
        packet_id=pkt.packet_id,
        best_name=r3.best_claim.claimer_name,
        worst_name=r3.worst_claim.claimer_name,
        worst_cents=r3.worst_claim.amount_cents,
    )
    assert r3.worst_claim.claimer_name in roast


def test_sqlite_milk_plan_wallet_transfer_and_leaderboard(tmp_path):
    from nailong_classifier.domain.milk_plan import (
        build_milk_plan_leaderboard_card,
        build_milk_plan_quota_from_wallet,
    )
    from nailong_classifier.persistence.storage import BotStore

    store = BotStore(tmp_path / "bot.sqlite3")
    now = datetime(2026, 12, 22, 15, 30)
    chat_id = "feishu:oc_test_group"
    alice_id = "feishu:ou_alice"
    bob_id = "feishu:ou_bob"

    store.record_milk_family_member(alice_id, display_name="奶鸡腿", chat_id=chat_id)
    store.record_milk_family_member(bob_id, display_name="西格玛奶蛙", chat_id=chat_id)

    # Initial floor is $50.00 (5000 cents)
    alice_w = store.get_milk_plan_wallet(alice_id, display_name="奶鸡腿", now=now)
    assert alice_w.base_quota_cents == 5000
    assert alice_w.base_remaining_cents == 5000
    assert alice_w.booster_total_cents == 0

    # Self-transfer blocked
    res, status = store.transfer_milk_plan(
        order_id="NL-1222-0001",
        chat_id=chat_id,
        from_user_id=alice_id,
        from_name="奶鸡腿",
        to_user_id=alice_id,
        to_name="奶鸡腿",
        amount_cents=1000,
        now=now,
    )
    assert res is None and status == "self_transfer"

    # Bob transfers $10.00 (1000 cents) to Alice
    res, status = store.transfer_milk_plan(
        order_id="NL-1222-0002",
        chat_id=chat_id,
        from_user_id=bob_id,
        from_name="西格玛奶蛙",
        to_user_id=alice_id,
        to_name="奶鸡腿",
        amount_cents=1000,
        subsidy_cny_cents=336,
        reason="请吃鸡腿",
        now=now,
    )
    assert status == "ok" and res is not None
    assert res.payer_wallet.base_spent_cents == 1000
    assert res.payer_wallet.base_remaining_cents == 4000
    assert res.recipient_wallet.booster_total_cents == 1000
    assert res.recipient_wallet.booster_count == 1
    assert res.recipient_wallet.total_available_cents == 6000

    # Duplicate order_id is idempotent
    dup_res, dup_status = store.transfer_milk_plan(
        order_id="NL-1222-0002",
        chat_id=chat_id,
        from_user_id=bob_id,
        from_name="西格玛奶蛙",
        to_user_id=alice_id,
        to_name="奶鸡腿",
        amount_cents=1000,
        now=now,
    )
    assert dup_res is None and dup_status == "duplicate"

    # Insufficient balance blocked ($999 > Bob's $40 remaining)
    low_res, low_status = store.transfer_milk_plan(
        order_id="NL-1222-0003",
        chat_id=chat_id,
        from_user_id=bob_id,
        from_name="西格玛奶蛙",
        to_user_id=alice_id,
        to_name="奶鸡腿",
        amount_cents=99900,
        now=now,
    )
    assert low_res is None and low_status == "insufficient_balance"

    # Leaderboard ranks Alice ($60) above Bob ($40) and reports $10 volume / 1 tx
    entries, vol_cents, tx_count = store.milk_plan_leaderboard(chat_id, limit=10, now=now)
    assert vol_cents == 1000
    assert tx_count == 1
    assert len(entries) == 2
    assert entries[0].display_name == "奶鸡腿"
    assert entries[0].total_available_cents == 6000
    assert entries[1].display_name == "西格玛奶蛙"
    assert entries[1].total_available_cents == 4000

    # Domain quota & leaderboard card builders work cleanly with wallet data
    quota = build_milk_plan_quota_from_wallet(
        owner_name=res.recipient_wallet.display_name,
        base_quota_cents=res.recipient_wallet.base_quota_cents,
        base_spent_cents=res.recipient_wallet.base_spent_cents,
        booster_total_cents=res.recipient_wallet.booster_total_cents,
        booster_spent_cents=res.recipient_wallet.booster_spent_cents,
        booster_count=res.recipient_wallet.booster_count,
        monthly_milk_images=5,
        monthly_fortunes=2,
        now=now,
    )
    assert "本月奶图 5 张" in quota.tagline
    lb_rows = [
        (
            e.display_name,
            e.total_available_cents / 100.0,
            e.booster_total_cents / 100.0,
            e.booster_count,
        )
        for e in entries
    ]
    lb_card = build_milk_plan_leaderboard_card(
        lb_rows,
        monthly_volume=vol_cents / 100.0,
        monthly_tx_count=tx_count,
        now=now,
    )
    assert lb_card["schema"] == "2.0"
    assert "奶力富豪榜" in lb_card["config"]["summary"]["content"]


def test_milk_plan_feature_matching_requires_mention_in_group():
    async def dummy(ctx: MessageContext, req: MilkPlanRequest) -> ResponsePlan:
        return ResponsePlan(handled=True)

    feature = MilkPlanFeature(dummy)

    group_no_mention = MessageContext(
        platform="feishu",
        message_id="m1",
        chat_id="c1",
        sender_id="u1",
        text="奶龙收款 10",
        chat_type="group",
        mentioned_bot=False,
    )
    assert not feature.matches(group_no_mention)

    group_with_mention = MessageContext(
        platform="feishu",
        message_id="m2",
        chat_id="c1",
        sender_id="u1",
        text="奶龙收款 10",
        chat_type="group",
        mentioned_bot=True,
    )
    assert feature.matches(group_with_mention)

    group_with_bot_text = MessageContext(
        platform="feishu",
        message_id="m2b",
        chat_id="c1",
        sender_id="u1",
        text="@我是奶龙 naiva 查奶力",
        chat_type="group",
        mentioned_bot=True,
        mentions=(MentionRef(user_id="feishu:bot", name="我是奶龙 naiva", is_bot=True),),
    )
    assert feature.matches(group_with_bot_text)

    p2p_msg = MessageContext(
        platform="feishu",
        message_id="m3",
        chat_id="c2",
        sender_id="u1",
        text="查奶力",
        chat_type="p2p",
        mentioned_bot=False,
    )
    assert feature.matches(p2p_msg)
