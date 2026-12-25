from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from test_qq_adapter import event, mock_adapter, reply_text

from nailong_classifier.adapters.base import CardAction, IdentityScope, Mention, Message, SendResult
from nailong_classifier.application import bot
from nailong_classifier.application.services import BackendServices, SerializedPredictor
from nailong_classifier.domain.milk_family import FAMILY_CHARACTERS
from nailong_classifier.imaging.milk_play import DEFAULT_MILK_FAMILY_DIR
from nailong_classifier.persistence.storage import LOCAL_TIMEZONE, BotStore


def test_all_108_milk_family_portraits_and_egg_banner_exist() -> None:
    assert len(FAMILY_CHARACTERS) == 109
    for ch in FAMILY_CHARACTERS:
        assert (DEFAULT_MILK_FAMILY_DIR / f"{ch}.png").is_file(), f"Missing portrait for {ch}"
    assert (DEFAULT_MILK_FAMILY_DIR / "奶家族总览.png").is_file()
    assert (DEFAULT_MILK_FAMILY_DIR.parent / "card-banner-milk-egg.png").is_file()


def test_parse_free_kinship_command() -> None:
    assert bot.parse_free_kinship_command("结奶亲 @小明") == ("propose", "@小明")
    assert bot.parse_free_kinship_command("@我是奶龙 naiva 结奶亲 @奶墩墩") == ("propose", "@奶墩墩")
    assert bot.parse_free_kinship_command("naiva 结奶亲 @奶墩墩") == ("propose", "@奶墩墩")
    assert bot.parse_free_kinship_command("求奶亲@小红") == ("propose", "@小红")
    assert bot.parse_free_kinship_command("和 @小红 结奶亲") == ("propose", "")
    assert bot.parse_free_kinship_command("断奶亲") == ("dissolve", "")
    assert bot.parse_free_kinship_command("和离") == ("dissolve", "")
    assert bot.parse_free_kinship_command("孵蛋") == ("egg", "")
    assert bot.parse_free_kinship_command("孵奶蛋") == ("egg", "")
    assert bot.parse_free_kinship_command("看奶蛋") == ("egg", "")
    assert bot.parse_free_kinship_command("随便聊聊") is None


def test_free_kinship_1v1_egg_24h_and_dual_unlock(tmp_path: Path) -> None:
    store = BotStore(tmp_path)
    t0 = datetime(2026, 12, 17, 15, 0, 0, tzinfo=LOCAL_TIMEZONE)

    # 1. 不能和自己结奶亲
    bond_self, st = store.propose_free_kinship(
        chat_id="g1",
        proposer_id="u1",
        proposer_open_id="ou_1",
        proposer_name="小奶甲",
        target_id="u1",
        target_open_id="ou_1",
        target_name="小奶甲",
        now=t0,
    )
    assert bond_self is None and st == "self"

    # 2. 正常发起 1v1 求亲
    bond, st = store.propose_free_kinship(
        chat_id="g1",
        proposer_id="u1",
        proposer_open_id="ou_1",
        proposer_name="小奶甲",
        target_id="u2",
        target_open_id="ou_2",
        target_name="小奶乙",
        now=t0,
    )
    assert bond is not None and st == "ok" and bond.status == "pending"

    # 3. 第三方或发起人本人点同意无效
    _, st_wrong = store.respond_free_kinship(
        bond_id=bond.id, responder_id="u1", accept=True, now=t0,
    )
    assert st_wrong == "not_target"
    _, st_third = store.respond_free_kinship(
        bond_id=bond.id, responder_id="u3", accept=True, now=t0,
    )
    assert st_third == "not_target"

    # 4. 被邀请方同意 -> 正式结为 1v1 自由奶亲，24h 后产蛋
    accepted, st_acc = store.respond_free_kinship(
        bond_id=bond.id, responder_id="u2", accept=True, now=t0,
    )
    assert accepted is not None and st_acc == "accepted" and accepted.status == "active"

    # 5. 严格 1v1：任一方再向别人求亲都会被拦截
    _, st_busy_a = store.propose_free_kinship(
        chat_id="g1",
        proposer_id="u1",
        proposer_open_id="ou_1",
        proposer_name="小奶甲",
        target_id="u3",
        target_open_id="ou_3",
        target_name="小奶丙",
        now=t0 + timedelta(minutes=5),
    )
    assert st_busy_a == "proposer_busy"

    _, st_busy_b = store.propose_free_kinship(
        chat_id="g1",
        proposer_id="u3",
        proposer_open_id="ou_3",
        proposer_name="小奶丙",
        target_id="u2",
        target_open_id="ou_2",
        target_name="小奶乙",
        now=t0 + timedelta(minutes=5),
    )
    assert st_busy_b == "target_busy"

    # 6. 满 23 小时不会产蛋，满 24 小时精准产蛋 1 颗且不重复堆积
    assert store.spawn_due_milk_eggs(now=t0 + timedelta(hours=23, minutes=59)) == []
    spawned = store.spawn_due_milk_eggs(now=t0 + timedelta(hours=24))
    assert len(spawned) == 1
    egg = spawned[0]
    assert egg.status == "ready"
    assert egg.dm_notified_at is None
    assert egg.egg_flavor
    assert store.spawn_due_milk_eggs(now=t0 + timedelta(hours=25)) == []

    # 7. DM 推送去重标记
    assert len(store.pending_dm_milk_eggs()) == 1
    store.mark_milk_egg_dm_notified(egg.id, now=t0 + timedelta(hours=24, minutes=1))
    assert store.pending_dm_milk_eggs() == []

    # 8. 敲蛋孵化：双亲双方同步解锁同一位奶家族新成员！
    _, st_not_parent = store.hatch_milk_egg(
        egg_id=egg.id, hatcher_id="u3", now=t0 + timedelta(hours=24, minutes=2),
    )
    assert st_not_parent == "not_parent"

    hatch_res, st_hatch = store.hatch_milk_egg(
        egg_id=egg.id, hatcher_id="u2", now=t0 + timedelta(hours=24, minutes=2),
    )
    assert hatch_res is not None and st_hatch == "hatched"
    assert hatch_res.character in FAMILY_CHARACTERS
    assert hatch_res.parent_a_unlock.is_first_time is True
    assert hatch_res.parent_b_unlock.is_first_time is True
    assert hatch_res.parent_a_unlock.unlocked_total == 1
    assert hatch_res.parent_b_unlock.unlocked_total == 1
    assert hatch_res.parent_a_unlock.total_characters == 109

    # 验证双方图鉴都已入库
    album_a = store.milk_family_album(chat_id="g1", user_id="u1")
    album_b = store.milk_family_album(chat_id="g1", user_id="u2")
    assert album_a.get(hatch_res.character) == 1
    assert album_b.get(hatch_res.character) == 1

    # 重复敲同一颗蛋被拦截
    _, st_dup = store.hatch_milk_egg(
        egg_id=egg.id, hatcher_id="u1", now=t0 + timedelta(hours=24, minutes=3),
    )
    assert st_dup == "already_hatched"

    # 9. 解除奶亲（断奶亲）后恢复自由身
    dissolved, st_dis = store.dissolve_free_kinship(
        user_id="u1", chat_id="g1", now=t0 + timedelta(hours=25),
    )
    assert dissolved is not None and st_dis == "dissolved"
    assert store.active_free_kinship_for_user(user_id="u1", chat_id="g1") is None


class _FakeFeishuChannel:
    def __init__(self) -> None:
        self.scope = IdentityScope("feishu", "test", legacy=True)
        self.handlers: dict[str, list] = {}
        self.sent: list[tuple[str, dict, dict | None]] = []
        self.updated: list[tuple[str, dict]] = []
        self.dm_sent: list[tuple[str, dict]] = []
        self.allow_proactive = True

    def on(self, event_name: str, handler) -> None:
        self.handlers.setdefault(event_name, []).append(handler)

    async def send(self, chat_id: str, content: dict, options: dict | None = None) -> SendResult:
        self.sent.append((chat_id, content, options))
        return SendResult(True, message_id=f"msg-{len(self.sent)}")

    async def update_card(self, message_id: str, card: dict) -> SendResult:
        self.updated.append((message_id, card))
        return SendResult(True, message_id=message_id)

    async def send_to_user(self, open_id: str, content: dict) -> SendResult:
        self.dm_sent.append((open_id, content))
        return SendResult(True, message_id=f"dm-{len(self.dm_sent)}")

    async def upload_card_image(self, source, *, cache_key: str | None = None) -> str:
        return f"img_{cache_key or 'test'}"

    async def resolve_member_name(self, chat_id: str, user_id: str) -> str | None:
        return None

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        return None


def test_free_kinship_bot_group_propose_and_p2p_hatch_flow(tmp_path: Path, monkeypatch) -> None:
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
    channel = _FakeFeishuChannel()

    async def scenario() -> None:
        async def drive() -> None:
            on_message = channel.handlers["message"][0]
            on_card_action = channel.handlers["card_action"][0]

            # 1. 群里发起双向结亲 -> 群里直接发带按钮的横幅求亲卡，同时私聊发起人应援+撤回卡
            propose_msg = Message(
                message_id="m-propose",
                chat_id="chat-group-1",
                chat_type="group",
                sender_id="ou_alice",
                sender_name="小明",
                mentioned_bot=True,
                body_text="结奶亲 @小红",
                content_text="结奶亲 @小红",
                mentions=(
                    Mention(user_id="ou_bot", name="奶龙机器人", is_bot=True),
                    Mention(user_id="ou_bob", name="小红", is_bot=False),
                ),
            )
            await on_message(propose_msg)
            assert channel.sent, "Expected proposal banner card in group"
            _, card_payload, _ = channel.sent[-1]
            assert "card" in card_payload and "card_banner" in card_payload
            assert card_payload["card_banner"]["cache_key"] == "card-banner-milk-kinship-v1"
            assert "button" in str(card_payload["card"])
            assert "'tag': 'hr'" not in str(card_payload["card"])
            # 私聊发给了主动发起人(ou_alice)
            assert len(channel.dm_sent) == 1
            assert channel.dm_sent[0][0] == "ou_alice"
            assert bot.FREE_KINSHIP_CANCEL_ACTION in str(channel.dm_sent[0][1]["card"])

            # 2. 群里点击「我愿意」-> 更新群卡为礼成卡（无非法 hr）+ 私聊向发起人报喜
            channel.dm_sent.clear()
            bond = store.free_kinship_by_id(1)
            assert bond is not None
            await on_card_action(
                CardAction(
                    message_id="msg-1",
                    value={"action": bot.FREE_KINSHIP_ACCEPT_ACTION, "bond_id": bond.id},
                    chat_id="chat-group-1",
                    operator_id="ou_bob",
                )
            )
            assert len(channel.updated) == 1
            assert "'tag': 'hr'" not in str(channel.updated[-1][1])
            assert len(channel.dm_sent) == 1 and channel.dm_sent[0][0] == "ou_alice"
            assert store.active_free_kinship_for_user(user_id="ou_alice", chat_id="chat-group-1") is not None

            # 3. 模拟 24 小时后产蛋，群里查奶蛋 -> 私聊发送奶蛋卡，群里只给简短不打扰提示
            channel.dm_sent.clear()
            future = datetime.now(LOCAL_TIMEZONE) + timedelta(hours=25)
            eggs = store.spawn_due_milk_eggs(now=future)
            assert len(eggs) == 1
            egg = eggs[0]

            before_group_count = len(channel.sent)
            await on_message(
                Message(
                    message_id="m-egg-group",
                    chat_id="chat-group-1",
                    chat_type="group",
                    sender_id="ou_alice",
                    sender_name="小明",
                    mentioned_bot=True,
                    body_text="孵奶蛋",
                    content_text="孵奶蛋",
                )
            )
            assert len(channel.dm_sent) == 1
            assert channel.dm_sent[0][0] == "ou_alice"
            assert channel.dm_sent[0][1]["card_banner"]["cache_key"] == "card-banner-milk-egg-v1"
            group_reply = channel.sent[before_group_count][1].get("text", "")
            assert "私聊" in group_reply

            # 4. 在私聊卡片点击「敲开奶蛋」-> 更新敲蛋人私聊卡 + 自动私聊通知另一位奶亲
            channel.dm_sent.clear()
            updated_before = len(channel.updated)
            await on_card_action(
                CardAction(
                    message_id="dm-1",
                    value={"action": bot.HATCH_MILK_EGG_ACTION, "egg_id": egg.id},
                    chat_id="p2p-alice",
                    operator_id="ou_alice",
                )
            )
            assert len(channel.updated) == updated_before + 1
            assert len(channel.dm_sent) == 1
            assert channel.dm_sent[0][0] == "ou_bob"
            assert channel.dm_sent[0][1]["card_banner"]["cache_key"] == "card-banner-milk-egg-v1"

            # 验证双亲图鉴均已解锁
            assert len(store.milk_family_album(chat_id="chat-group-1", user_id="ou_alice")) == 1
            assert len(store.milk_family_album(chat_id="chat-group-1", user_id="ou_bob")) == 1

        monkeypatch.setattr(channel, "connect", drive)
        await bot.run_adapter(args, channel, services)

    asyncio.run(scenario())
