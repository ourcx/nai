from __future__ import annotations

import asyncio
import random

from nailong_classifier.application.context import MessageContext
from nailong_classifier.application.features.flux_roast import (
    FluxRoastFeature,
    FluxRoastRequest,
    parse_flux_roast_request,
)
from nailong_classifier.application.response import MessageAction, ResponsePlan
from nailong_classifier.domain.flux_roast import (
    ALL_FLUX_ROAST_LINES,
    FLUX_CASUAL_ROAST_LINES,
    FLUX_ROAST_CATEGORIES,
    format_flux_roast,
    pick_flux_roast,
)
from nailong_classifier.domain.group_banter import TOPICS
from nailong_classifier.domain.milk_family import COLD_REPLIES
from nailong_classifier.integrations.mention_chat import _BANTER_LINES, plain_line


def _make_context(
    text: str,
    *,
    mentioned_bot: bool = True,
    chat_type: str = "group",
) -> MessageContext:
    return MessageContext(
        platform="feishu",
        chat_id="oc_test",
        chat_type=chat_type,
        message_id="om_1",
        sender_id="ou_1",
        text=text,
        mentioned_bot=mentioned_bot,
    )


def test_parse_flux_roast_request_variants() -> None:
    assert parse_flux_roast_request("黑flux") == FluxRoastRequest("")
    assert parse_flux_roast_request("黑一下Flux 误报") == FluxRoastRequest("误报")
    assert parse_flux_roast_request("吐槽FLUX：重复") == FluxRoastRequest("重复")
    assert parse_flux_roast_request("骂flux 身份") == FluxRoastRequest("身份")
    assert parse_flux_roast_request("flux笑话") == FluxRoastRequest("")
    assert parse_flux_roast_request("flux 误报") == FluxRoastRequest("")
    assert parse_flux_roast_request("今天天气真好") is None
    assert parse_flux_roast_request("语录 flux") is None


def test_pick_flux_roast_deduplicates_recent_lines() -> None:
    identity_cat = next(c for c in FLUX_ROAST_CATEGORIES if c.key == "identity")
    rng = random.Random(42)
    seen: list[str] = []
    for _ in range(len(identity_cat.lines)):
        title, line = pick_flux_roast("身份", recent=seen, rng=rng)
        assert title == "冒用身份"
        assert line not in seen
        seen.append(line)
    # 全部用完后回到最久未说过的一条
    title, wrapped = pick_flux_roast("身份", recent=seen, rng=rng)
    assert title == "冒用身份"
    assert wrapped == seen[0]


def test_format_flux_roast_list_and_random() -> None:
    menu_text, raw = format_flux_roast("列表")
    assert raw == ""
    assert "冒用身份" in menu_text
    assert "瞎报误报" in menu_text

    text, line = format_flux_roast("", rng=random.Random(1))
    assert line in ALL_FLUX_ROAST_LINES
    assert text.startswith("【黑 Flux · ")
    assert line in text


def test_flux_roast_feature_matching_and_handling() -> None:
    captured: list[FluxRoastRequest] = []

    async def fake_handler(ctx: MessageContext, req: FluxRoastRequest) -> ResponsePlan:
        captured.append(req)
        text, _ = format_flux_roast(req.topic, rng=random.Random(0))
        return ResponsePlan(messages=(MessageAction(content={"text": text}),), handled=True)

    feature = FluxRoastFeature(fake_handler)
    # 群聊未 @ 不触发
    assert not feature.matches(_make_context("黑flux", mentioned_bot=False, chat_type="group"))
    # 私聊不 @ 也可触发
    assert feature.matches(_make_context("黑flux 误报", mentioned_bot=False, chat_type="p2p"))
    # 群聊 @ 触发
    ctx = _make_context("吐槽flux 重复", mentioned_bot=True, chat_type="group")
    assert feature.matches(ctx)

    plan = asyncio.run(feature.handle(ctx))
    assert plan.handled is True
    assert captured == [FluxRoastRequest("重复")]
    assert "重复提单" in plan.messages[0].content["text"]


def test_group_banter_includes_flux_topic() -> None:
    assert any("flux" in topic.cues for topic in TOPICS)


def test_random_replies_include_valid_flux_roast_lines() -> None:
    assert FLUX_CASUAL_ROAST_LINES
    for line in FLUX_CASUAL_ROAST_LINES:
        assert plain_line(line) == line
        assert line in COLD_REPLIES
        assert line in _BANTER_LINES
