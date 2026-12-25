from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_qq_adapter import event, mock_adapter, reply_text

from nailong_classifier.adapters import feishu
from nailong_classifier.adapters.base import (
    CardAction,
    ErrorCode,
    IdentityScope,
    Message,
    SendError,
    SendResult,
)
from nailong_classifier.application import bot
from nailong_classifier.application.context import MessageContext
from nailong_classifier.application.dispatch import DeliveryGateway
from nailong_classifier.application.features.drift_bottle import (
    COMMENT_FIELD,
    RNG,
    DriftBottleFeature,
)
from nailong_classifier.application.inference_dispatch import InferenceDispatcher
from nailong_classifier.application.services import BackendServices, SerializedPredictor
from nailong_classifier.domain.drift_bottle import DRIFT_BOTTLE_NOTES
from nailong_classifier.persistence.storage import BotStore


def callback_value(card):
    return next(
        node["behaviors"][0]["value"]
        for node in card["body"]["elements"]
        if node["tag"] == "button"
    )


def opened_body(card):
    letter = next(node for node in card["body"]["elements"] if node["tag"] == "column_set")
    return letter["columns"][0]["elements"][-1]["text"]["content"]


class FakeDelivery:
    def __init__(self):
        self.sent = []
        self.updates = []
        self.reject_cards = False

    async def send(self, chat_id, content, options):
        self.sent.append((chat_id, content, options))
        if self.reject_cards and "card" in content:
            return SendResult(False, error=SendError(ErrorCode.NOT_SUPPORTED))
        return SendResult(True, f"message-{len(self.sent)}")

    async def update_card(self, message_id, card):
        self.updates.append((message_id, card))
        return SendResult(True, message_id)


def test_requested_bottle_reveals_once_and_checks_private_receiver(tmp_path):
    store = BotStore(tmp_path)
    channel = FakeDelivery()
    feature = DriftBottleFeature(
        store,
        DeliveryGateway(channel),
        IdentityScope("feishu", "bottle"),
        lambda card, _: {"card": card},
    )
    context = MessageContext("feishu", "request", "private", "u1", "找漂流瓶", "p2p")

    async def exercise():
        assert feature.matches(context)
        await feature.handle(context)
        assert not channel.sent[0][2]
        card = channel.sent[0][1]["card"]
        assert sum(el["tag"] == "button" for el in card["body"]["elements"]) == 1
        assert not any(note in json.dumps(card, ensure_ascii=False) for note in DRIFT_BOTTLE_NOTES)
        value = callback_value(card)
        await feature.open_bottle(
            CardAction("message-1", value, chat_id="elsewhere", operator_id="u1")
        )
        await feature.open_bottle(CardAction("copied", value, chat_id="private", operator_id="u1"))
        await feature.open_bottle(
            CardAction("message-1", value, chat_id="private", operator_id="u2")
        )
        assert not channel.updates
        click = CardAction("message-1", value, chat_id="private", operator_id="u1")
        await asyncio.gather(feature.open_bottle(click), feature.open_bottle(click))
        assert len(channel.sent) == 1
        first, second = channel.updates
        assert first == second
        assert first[0] == "message-1"
        assert opened_body(first[1]["card"]) in DRIFT_BOTTLE_NOTES
        assert first[1]["card"]["body"]["elements"][-1]["tag"] == "form"
        assert all(el["tag"] != "button" for el in first[1]["card"]["body"]["elements"])
        with store._connect() as db:
            assert (
                db.execute(
                    "SELECT count(*) FROM drift_bottles WHERE opened_at IS NOT NULL"
                ).fetchone()[0]
                == 1
            )

    asyncio.run(exercise())


def test_group_cooldown_private_default_opt_out_and_plain_text_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(RNG, "randrange", lambda _: 0)
    store = BotStore(tmp_path)
    channel = FakeDelivery()
    scope = IdentityScope("feishu", "bottle")
    feature = DriftBottleFeature(
        store, DeliveryGateway(channel), scope, lambda card, _: {"card": card}
    )
    group_id = scope.key("chat", "group")
    private_id = scope.key("chat", "private")
    private_user = scope.key("user", "recipient")
    store.record_chat(group_id, "group")
    store.record_chat(private_id, "p2p")
    group = MessageContext("feishu", "group-m", group_id, "user", "闲聊", "group")

    async def exercise():
        store.set_proactive_enabled(group_id, False)
        assert not await feature.maybe_drop_in_group(group)
        store.set_proactive_enabled(group_id, True)
        result = await asyncio.gather(
            feature.maybe_drop_in_group(group),
            feature.maybe_drop_in_group(group),
        )
        assert sorted(result) == [False, True]
        await feature.drop_private_bottle({})
        await feature.drop_private_bottle({})
        assert [call[0] for call in channel.sent] == [group_id, private_id]
        await feature.handle(
            MessageContext(
                "feishu",
                "unsubscribe",
                private_id,
                private_user,
                "取消订阅漂流瓶",
                "p2p",
            )
        )
        await feature.drop_private_bottle({})
        assert len(channel.sent) == 2
        assert store.private_drift_bottle_targets(timedelta(0)) == []
        assert (
            store.create_drift_bottle(private_id, None, DRIFT_BOTTLE_NOTES, private_proactive=True)
            is None
        )
        channel.reject_cards = True
        await feature.handle(
            MessageContext(
                "feishu",
                "find",
                private_id,
                private_user,
                "漂流瓶",
                "p2p",
            )
        )
        assert channel.sent[-1][1]["text"].startswith("漂流瓶 #")
        assert channel.sent[-1][1]["text"].split("\n", 1)[1] in DRIFT_BOTTLE_NOTES

    asyncio.run(exercise())


def test_bot_routes_search_and_feishu_callback_to_same_banner_card(tmp_path, monkeypatch):
    sent, updated = [], []
    scope = IdentityScope("feishu", "bottle")

    class Channel:
        client = SimpleNamespace()

        def __init__(self, **kwargs):
            self.handlers = {}

        def on(self, event, handler):
            self.handlers[event] = handler

        def on_raw_event(self, event, handler):
            self.handlers[event] = handler

        async def send(self, chat_id, content, options):
            sent.append((chat_id, content))
            return SimpleNamespace(
                success=True, message_id=f"bottle-message-{len(sent)}", error=None
            )

        async def upload_media(self, media, *, kind):
            assert kind == "image"
            return "img_v3_" + media.path.rsplit("/", 1)[-1]

        async def update_card(self, message_id, content):
            updated.append((message_id, content))
            return SimpleNamespace(success=True, message_id=message_id, error=None)

        async def connect(self):
            adapters = self.handlers
            for number in (1, 2):
                await adapters["message"](
                    SimpleNamespace(
                        id=f"request-{number}",
                        chat=SimpleNamespace(id="group", type="group"),
                        sender=SimpleNamespace(open_id="ou_member", name="群友"),
                        content=SimpleNamespace(text="找漂流瓶", type="text"),
                        mentions_me=True,
                        mentions=[],
                    )
                )
                card = sent[-1][1]["card"]
                value = callback_value(card)
                await adapters["cardAction"](
                    SimpleNamespace(
                        message_id=f"bottle-message-{number}",
                        chat_id="group",
                        operator=SimpleNamespace(open_id="ou_picker"),
                        action=SimpleNamespace(value=value, tag="button"),
                    )
                )
                if number == 2:
                    comment = SimpleNamespace(
                        message_id="bottle-message-2",
                        chat_id="group",
                        operator=SimpleNamespace(open_id="ou_picker"),
                        action=SimpleNamespace(
                            value=None,
                            tag="button",
                            form_value={COMMENT_FIELD: "捡到啦"},
                        ),
                    )
                    await adapters["cardAction"](comment)
                    await adapters["cardAction"](comment)

    monkeypatch.setattr(feishu, "FeishuChannel", Channel)
    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.douyin_cookie_file = None
    predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.65))
    inference = InferenceDispatcher(predictor)
    services = BackendServices(predictor, BotStore(tmp_path), inference_dispatcher=inference)

    async def exercise():
        sdk = feishu.FeishuAdapter(scope, app_id="dummy", app_secret="dummy")

        # 消息输入从业务已归一化的 Message 起步，卡片回调则走真实飞书适配层。
        monkeypatch.setattr(
            sdk,
            "normalize_message",
            lambda inbound: Message(
                scope.key("message", inbound.id),
                scope.key("chat", "group"),
                "group",
                scope.key("user", "ou_member"),
                mentioned_bot=True,
                body_text="找漂流瓶",
            ),
        )
        try:
            await bot.run_adapter(args, sdk, services)
        finally:
            await inference.close()

    asyncio.run(exercise())
    assert len(sent) == 2 and len(updated) == 4
    for index, suffix in enumerate(("", "-naiwa")):
        message_id, card = updated[index]
        assert message_id == f"bottle-message-{index + 1}"
        expected_key = f"img_v3_card-banner-drift-bottle{suffix}.png"
        assert sent[index][1]["card"]["body"]["elements"][0]["img_key"] == expected_key
        assert card["body"]["elements"][0]["img_key"] == expected_key
        body = card["body"]["elements"]
        assert opened_body(card) in DRIFT_BOTTLE_NOTES
        assert all(el["tag"] != "button" for el in body)
        assert body[-1]["tag"] == "form"
        assert card["config"]["width_mode"] == "compact"
    assert updated[-1] == updated[-2]
    assert updated[-1][1]["body"]["elements"][-2]["text"]["content"] == "捡到啦"


def test_user_letter_is_picked_once_by_someone_else_and_author_can_read_comments(tmp_path):
    store = BotStore(tmp_path)
    channel = FakeDelivery()
    scope = IdentityScope("feishu", "bottle", legacy=True)
    feature = DriftBottleFeature(
        store, DeliveryGateway(channel), scope, lambda card, _: {"card": card}
    )
    body = "今天的风会吹到谁那里？"

    async def exercise():
        throw = MessageContext(
            "feishu",
            "throw",
            "source-group",
            "author",
            f"扔漂流瓶 {body}",
            "group",
            mentioned_bot=True,
        )
        assert feature.matches(throw)
        await feature.handle(throw)
        await feature.handle(throw)
        assert not channel.sent
        assert store.my_drift_bottles(scope.prefix, "author") == [(body, False, ())]

        for number, picker in enumerate(("author", "reader", "reader-2"), 1):
            chat = f"private-{number}"
            await feature.handle(
                MessageContext("feishu", f"find-{number}", chat, picker, "漂流瓶", "p2p")
            )
            sealed = channel.sent[-1][1]["card"]
            assert body not in json.dumps(sealed, ensure_ascii=False)
            action = CardAction(
                f"message-{number}", callback_value(sealed), chat_id=chat, operator_id=picker
            )
            await feature.open_bottle(action)
            card = channel.updates[-1][1]["card"]
            assert (opened_body(card) == body) == (picker == "reader")
            if picker == "reader":
                await feature.comment_on_bottle(
                    CardAction(
                        f"message-{number}",
                        {},
                        chat_id=chat,
                        operator_id="author",
                        form_value={COMMENT_FIELD: "越权评论"},
                    )
                )
                await feature.comment_on_bottle(
                    CardAction(
                        f"message-{number}",
                        {},
                        chat_id=chat,
                        operator_id=picker,
                        form_value={COMMENT_FIELD: "吹到我这里了"},
                    )
                )

        assert store.my_drift_bottles(scope.prefix, "author") == [(body, True, ("吹到我这里了",))]
        personal = await feature.handle(
            MessageContext("feishu", "mine", "private-1", "author", "我的漂流瓶", "p2p")
        )
        assert "吹到我这里了" in json.dumps(dict(personal.messages[0].content), ensure_ascii=False)

    asyncio.run(exercise())


@pytest.mark.parametrize("private", [False, True])
def test_qq_drift_bottle_button_commands(tmp_path, monkeypatch, private):
    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.douyin_cookie_file = None
    store = BotStore(tmp_path)
    predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.65))
    inference = InferenceDispatcher(predictor)
    services = BackendServices(predictor, store, inference_dispatcher=inference)

    async def exercise():
        adapter, calls = await mock_adapter()

        async def deliver(text, number, *, author="b", chat="group-a", mention=True):
            data = event(text, id=str(number), group=chat)
            data["author"] = {"member_openid": f"member-{author}", "user_openid": f"user-{author}"}
            if not mention:
                data["content"] = text
            event_type = "C2C_MESSAGE_CREATE" if private else (
                "GROUP_AT_MESSAGE_CREATE" if mention else "GROUP_MESSAGE_CREATE"
            )
            await adapter.handle_event(event_type, data)
            return calls[-1][1]

        async def connect_events():
            await deliver("扔漂流瓶 晚上去看海", 1, author="a")
            sealed = await deliver("找漂流瓶", 2)
            pick = sealed["keyboard"]["content"]["rows"][0]["buttons"][0]
            assert pick["render_data"]["label"] == "拾取漂流瓶"
            assert pick["action"]["enter"] is True
            assert "晚上去看海" not in reply_text(sealed)
            assert pick["action"]["data"] in reply_text(sealed)

            denied = await deliver(pick["action"]["data"], 3, author="c", chat="group-b")
            assert "打不开" in reply_text(denied)
            opened = await deliver(pick["action"]["data"], 4, mention=False)
            assert "晚上去看海" in reply_text(opened)
            comment = opened["keyboard"]["content"]["rows"][0]["buttons"][0]
            assert comment["render_data"]["label"] == "给瓶子留言"
            assert comment["action"]["enter"] is False
            await deliver(comment["action"]["data"] + "我也想去", 5, mention=False)
            personal = await deliver("我的漂流瓶", 6, author="a")
            assert "我也想去" in reply_text(personal)
            assert "已被捡到" in reply_text(personal)

        monkeypatch.setattr(adapter, "connect", connect_events)
        try:
            await bot.run_adapter(args, adapter, services)
        finally:
            await inference.close()
            await adapter.close()

    asyncio.run(exercise())
