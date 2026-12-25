from __future__ import annotations

import asyncio
import io
from dataclasses import replace

import pytest
from PIL import Image

from nailong_classifier.application.context import MessageContext
from nailong_classifier.application.features.stickers import StickerFeature, parse_sticker_request
from nailong_classifier.application.sticker_search import StickerSearchService
from nailong_classifier.persistence.storage import BotStore


def asset(store, description, *, color="green", label="naiwa"):
    buffer = io.BytesIO()
    Image.new("RGB", (12, 12), color).save(buffer, format="PNG")
    item = store.register_seed(buffer.getvalue(), label)
    return store.set_asset_description(item.id, description, source="manual")


def context(text, **kwargs):
    return MessageContext(
        platform=kwargs.pop("platform", "qq"),
        message_id="message",
        chat_id="group-a",
        sender_id="user-a",
        text=text,
        chat_type="group",
        mentioned_bot=True,
        **kwargs,
    )


def reply_text(plan):
    return "\n".join(str(item.content.get("text", "")) for item in plan.messages)


async def command(service, text, *, ctx=None):
    ctx = ctx or context(text)
    return await service.handle(ctx, parse_sticker_request(text))


class Delivery:
    def __init__(self):
        self.sent = []
        self.success = True

    async def __call__(self, ctx, item, caption):
        await asyncio.sleep(0)
        if self.success:
            self.sent.append((ctx.chat_id, ctx.sender_id, item.id, caption))
        return self.success


@pytest.mark.parametrize(
    ("text", "action", "argument"),
    [
        ("找图 不想上班", "search", "不想上班"),
        ("找表情：无语", "search", "无语"),
        ("换一张", "next", ""),
        ("更阴阳怪气一点", "refine", "阴阳怪气"),
        ("换成 可爱的奶龙", "refine", "可爱的奶龙"),
        ("收藏这张", "favorite", ""),
        ("不贴切", "feedback", ""),
        ("我的表情 2", "favorites", "2"),
        ("发表情 #12", "favorite_send", "#12"),
        ("取消收藏 12", "unfavorite", "12"),
    ],
)
def test_parse_search_commands(text, action, argument):
    request = parse_sticker_request(text)
    assert (request.action, request.text) == (action, argument)


@pytest.mark.parametrize("platform", ["feishu", "qq"])
def test_only_explicit_group_requests_or_private_messages_are_routed(tmp_path, platform):
    delivery = Delivery()
    service = StickerSearchService(BotStore(tmp_path), delivery)

    async def run():
        async def handle(ctx, request):
            return service.plan(ctx, request)

        feature = StickerFeature(handle)
        ctx = context("换一张", platform=platform)
        assert feature.matches(ctx)
        assert not feature.matches(replace(ctx, mentioned_bot=False))
        assert feature.matches(replace(ctx, mentioned_bot=False, chat_type="p2p"))
        plan = await feature.handle(ctx)
        assert len(plan.tasks) == 1 and plan.tasks[0].lane == "sticker_search"
        assert not delivery.sent
        assert "先发" in reply_text(await plan.tasks[0].run())

    asyncio.run(run())


def test_search_matches_scene_and_emotion_without_shared_words(tmp_path):
    store = BotStore(tmp_path)
    tired = asset(store, "疲惫的打工人奶蛙瘫在椅子上")
    asset(store, "奶蛙开心庆祝生日", color="blue")
    asset(store, "奶龙疲惫地加班", color="yellow", label="nailong")
    assert store.search_assets("不想上班的奶蛙")[0].id == tired.id
    assert all(item.label == "naiwa" for item in store.search_assets("不想上班的奶娃"))
    assert store.search_assets("宇宙飞船发射") == []


def test_exact_description_ranks_first_and_missing_files_are_skipped(tmp_path):
    store = BotStore(tmp_path)
    item = asset(store, "奶蛙说今天不加班")
    asset(store, "奶蛙说今天需要加班", color="blue")
    assert store.search_assets("今天不加班")[0].id == item.id
    item.path.unlink()
    assert all(found.id != item.id for found in store.search_assets("今天不加班"))
    assert store.search_assets("表情包 !!!") == []


def test_refinement_keeps_scene_and_changes_emotion(tmp_path):
    store = BotStore(tmp_path)
    asset(store, "疲惫的打工人奶蛙瘫在椅子上")
    sarcastic = asset(store, "奶蛙假笑着说又要加班了，语气嘲讽", color="blue")
    asset(store, "奶蛙冷笑着拒绝吃鸡腿", color="red")
    result = store.search_assets("不想上班的奶蛙", refinement="阴阳怪气")
    assert [item.id for item in result] == [sarcastic.id]
    assert all("疲惫" not in (item.description or "") for item in result)
    assert store.search_assets("不想上班的奶蛙", refinement="害怕") == []


def test_unhappy_does_not_match_happy(tmp_path):
    store = BotStore(tmp_path)
    sad = asset(store, "奶蛙伤心流泪")
    asset(store, "奶蛙开心大笑", color="blue")
    assert [item.id for item in store.search_assets("不开心的奶蛙")] == [sad.id]


def test_legacy_label_filter_is_preserved(tmp_path):
    store = BotStore(tmp_path)
    frog = asset(store, "奶蛙开心大笑")
    asset(store, "其他角色开心大笑", color="red", label="other")
    assert store.search_assets("开心", labels=("naiwa",)) == [frog]


def test_next_is_serialized_and_never_repeats_in_one_session(tmp_path):
    store = BotStore(tmp_path)
    for color in ("green", "blue", "red"):
        asset(store, "奶蛙开心大笑", color=color)
    delivery = Delivery()

    async def run():
        service = StickerSearchService(store, delivery)
        await command(service, "找图 开心")
        await asyncio.gather(command(service, "换一张"), command(service, "换一张"))
        assert len({item[2] for item in delivery.sent}) == 3
        assert "没有更多" in reply_text(await command(service, "换一张"))
        # 换图历史按用户和群隔离，别人仍然从最佳结果开始。
        await command(service, "找图 开心", ctx=replace(context("找图 开心"), sender_id="user-b"))
        assert delivery.sent[-1][2] == delivery.sent[0][2]

    asyncio.run(run())


def test_refine_reuses_original_topic_and_skips_already_delivered(tmp_path):
    store = BotStore(tmp_path)
    asset(store, "疲惫的打工人奶蛙瘫在椅子上")
    sarcastic = asset(store, "奶蛙假笑着嘲讽加班", color="blue")
    delivery = Delivery()

    async def run():
        service = StickerSearchService(store, delivery)
        await command(service, "找图 不想上班的奶蛙")
        await command(service, "更阴阳怪气一点")
        assert delivery.sent[-1][2] == sarcastic.id
        assert len({item[2] for item in delivery.sent}) == len(delivery.sent)
        assert service.sessions[("group-a", "user-a")].query == "不想上班的奶蛙"

    asyncio.run(run())


def test_failed_delivery_does_not_consume_result_or_set_favorite_target(tmp_path):
    store = BotStore(tmp_path)
    item = asset(store, "奶蛙开心大笑")
    delivery = Delivery()
    delivery.success = False

    async def run():
        service = StickerSearchService(store, delivery)
        assert "没发出去" in reply_text(await command(service, "找图 开心"))
        assert "没有找到" in reply_text(await command(service, "收藏这张"))
        assert not service.sessions[("group-a", "user-a")].seen
        delivery.success = True
        await command(service, "换一张")
        assert delivery.sent[-1][2] == item.id

    asyncio.run(run())


def test_expired_context_does_not_reuse_another_users_result(tmp_path):
    store = BotStore(tmp_path)
    asset(store, "奶蛙开心大笑")
    delivery, now = Delivery(), [0.0]

    async def run():
        service = StickerSearchService(store, delivery, clock=lambda: now[0], max_sessions=2)
        await command(service, "找图 开心")
        await command(service, "收藏这张")
        for ctx in (
            replace(context("换一张"), sender_id="user-b"),
            replace(context("换一张"), chat_id="group-b"),
        ):
            assert "没有最近" in reply_text(await command(service, "换一张", ctx=ctx))
        now[0] = 901
        assert "没有最近" in reply_text(await command(service, "换一张"))
        assert "共 1 张" in reply_text(await command(service, "我的表情"))
        for user in ("1", "2", "3"):
            await command(service, "找图 开心", ctx=replace(context("找图 开心"), sender_id=user))
        assert len(service.sessions) == 2

    asyncio.run(run())


def test_favorites_persist_are_idempotent_and_private(tmp_path):
    store = BotStore(tmp_path)
    item = asset(store, "奶蛙开心大笑")
    delivery = Delivery()

    async def run():
        service = StickerSearchService(store, delivery)
        await command(service, "找图 开心")
        await command(service, "收藏这张")
        assert "已经收藏过" in reply_text(await command(service, "收藏这张"))
        service = StickerSearchService(BotStore(tmp_path), delivery)
        assert "共 1 张" in reply_text(await command(service, "我的表情"))
        for ctx in (
            replace(context("我的表情"), sender_id="user-b"),
            replace(context("我的表情"), chat_id="group-b"),
        ):
            assert "还没有收藏" in reply_text(await command(service, "我的表情", ctx=ctx))
            assert "没有找到" in reply_text(await command(service, f"发表情 {item.id}", ctx=ctx))
            assert "没有找到" in reply_text(await command(service, f"取消收藏 {item.id}", ctx=ctx))
        await command(service, f"发表情 {item.id}")
        assert delivery.sent[-1][2] == item.id
        await command(service, f"取消收藏 {item.id}")
        assert "还没有收藏" in reply_text(await command(service, "我的表情"))

    asyncio.run(run())


def test_explicit_unknown_reference_never_falls_back_to_last_result(tmp_path):
    store = BotStore(tmp_path)
    asset(store, "奶蛙开心大笑")

    async def run():
        service = StickerSearchService(store, Delivery())
        await command(service, "找图 开心")
        plan = await command(
            service, "收藏这张", ctx=context("收藏这张", reply_to_message_id="unknown")
        )
        assert "没有找到" in reply_text(plan)
        assert "还没有收藏" in reply_text(await command(service, "我的表情"))

    asyncio.run(run())


def test_feedback_only_excludes_result_for_same_person_and_query_after_restart(tmp_path):
    store = BotStore(tmp_path)
    first = asset(store, "奶蛙开心大笑")
    second = asset(store, "奶蛙开心大笑", color="blue")
    delivery = Delivery()

    async def run():
        service = StickerSearchService(store, delivery)
        await command(service, "找图 开心")
        await command(service, "不贴切")
        assert [item[2] for item in delivery.sent] == [first.id, second.id]
        service = StickerSearchService(BotStore(tmp_path), delivery)
        await command(service, "找图 开心")
        assert delivery.sent[-1][2] == second.id
        await command(service, "找图 开心", ctx=replace(context("找图 开心"), sender_id="user-b"))
        assert delivery.sent[-1][2] == first.id
        await command(service, "找图 大笑")
        assert delivery.sent[-1][2] == first.id

    asyncio.run(run())


@pytest.mark.parametrize(
    "text",
    [
        "我的表情 0",
        "我的表情 -1",
        "我的表情 abc",
        "我的表情 " + "9" * 100,
        "发表情",
        "发表情 -1",
        "发表情 " + "9" * 100,
    ],
)
def test_invalid_pagination_or_asset_id_is_handled(tmp_path, text):
    async def run():
        service = StickerSearchService(BotStore(tmp_path), Delivery())
        assert reply_text(await command(service, text))

    asyncio.run(run())


def test_existing_database_migrates_without_losing_images(tmp_path):
    store = BotStore(tmp_path)
    original = asset(store, "奶蛙开心大笑")
    with store._connect() as connection:
        connection.execute("DROP TABLE sticker_favorites")
        connection.execute("DROP TABLE sticker_search_feedback")
    upgraded = BotStore(tmp_path)
    assert upgraded.sticker_asset(original.id) == original
    assert upgraded.set_sticker_favorite(chat_id="chat", sender_id="user", asset_id=original.id)
    assert (
        BotStore(tmp_path).favorite_sticker(
            chat_id="chat",
            sender_id="user",
            asset_id=original.id,
        )
        == original
    )


def test_favorite_pages_and_reference_collection(tmp_path):
    store = BotStore(tmp_path)
    ids = []
    for index in range(9):
        item = asset(store, f"奶蛙 #{index}", color=(index, 40, 60))
        ids.append(item.id)
        store.set_sticker_favorite(chat_id="group-a", sender_id="user-a", asset_id=item.id)
    store.record_chain_reply(
        chat_id="group-a",
        label="naiwa",
        asset_id=ids[0],
        response_message_id="known",
    )

    async def run():
        service = StickerSearchService(store, Delivery())
        assert "第 2/2 页" in reply_text(await command(service, "我的表情 2"))
        assert "共有 2 页" in reply_text(await command(service, "我的表情 3"))
        ctx = replace(context("收藏这张", reply_to_message_id="known"), sender_id="user-b")
        assert "已收藏" in reply_text(await command(service, "收藏这张", ctx=ctx))
        assert store.favorite_sticker(chat_id="group-a", sender_id="user-b", asset_id=ids[0])

    asyncio.run(run())


@pytest.mark.parametrize("platform", ["qq", "feishu"])
def test_bot_search_refine_favorite_and_resend_through_platform_adapters(
    tmp_path,
    monkeypatch,
    platform,
):
    from types import SimpleNamespace

    from test_qq_adapter import event, mock_adapter

    import nailong_classifier.adapters.feishu as feishu
    from nailong_classifier.adapters.base import IdentityScope
    from nailong_classifier.application import bot
    from nailong_classifier.application.inference_dispatch import InferenceDispatcher
    from nailong_classifier.application.services import BackendServices, SerializedPredictor
    from nailong_classifier.application.work_scheduler import LaneConfig, WorkScheduler

    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.random_push_probability = args.douyin_video_push_probability = 0
    args.feishu_emoji_ids_file = None
    store = BotStore(tmp_path)
    asset(store, "疲惫的打工人奶蛙瘫在椅子上")
    target = asset(store, "奶蛙阴阳怪气地说又要加班", color="blue")
    asset(store, "奶蛙假笑着嘲讽加班", color="red")
    commands = [
        "找图 不想上班的奶蛙",
        "更阴阳怪气一点",
        "收藏这张",
        "换一张",
        "我的表情",
        f"发表情 {target.id}",
        f"取消收藏 {target.id}",
        "我的表情",
    ]
    sdk_calls = []

    class FakeSDK:
        client = SimpleNamespace()

        def __init__(self, **_kwargs):
            self.handlers = {}

        def on(self, event_name, handler):
            self.handlers[event_name] = handler

        def on_raw_event(self, _event, _handler):
            pass

        async def send(self, chat_id, content, options=None):
            sdk_calls.append((content, options))
            return SimpleNamespace(success=True, error=None, message_id=f"reply-{len(sdk_calls)}")

        async def connect(self):
            for index, text in enumerate(commands):
                await self.handlers["message"](
                    SimpleNamespace(
                        sender_is_bot=False,
                        raw_content_type="text",
                        resources=[],
                        reply_to_message_id=None,
                        mentioned_bot=True,
                        message_id=f"request-{index}",
                        chat_id="group-a",
                        chat_type="group",
                        sender_id="user-a",
                        sender_name="奶友",
                        mentions=[],
                        body_text=text,
                        content_text=text,
                    )
                )

    async def run():
        if platform == "qq":
            adapter, api_calls = await mock_adapter()

            async def connect():
                for index, text in enumerate(commands):
                    await adapter.handle_event(
                        "GROUP_AT_MESSAGE_CREATE", event(text, id=f"request-{index}")
                    )

            monkeypatch.setattr(adapter, "connect", connect)
        else:
            monkeypatch.setattr(feishu, "FeishuChannel", FakeSDK)
            adapter = feishu.FeishuAdapter(
                IdentityScope("feishu", "test"),
                app_id="test",
                app_secret="test",
            )
        predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.65))
        inference = InferenceDispatcher(predictor)
        scheduler = WorkScheduler({"sticker_search": LaneConfig(2, 4, 30)})
        services = BackendServices(
            predictor, store, inference_dispatcher=inference, work_scheduler=scheduler
        )
        try:
            await bot.run_adapter(args, adapter, services)
            if platform == "qq":
                messages = [body for path, body in api_calls if path.endswith("/messages")]
                assert len(messages) == len(commands)
                assert [msg["msg_id"] for msg in messages] == [f"request-{i}" for i in range(8)]
                assert sum(path.endswith("/files") for path, _ in api_calls) == 4
                assert "还没有收藏" in str(messages[-1])
            else:
                assert len(sdk_calls) == len(commands)
                assert sum("image" in content for content, _ in sdk_calls) == 4
                assert [options["reply_to"] for _, options in sdk_calls] == [
                    f"request-{i}" for i in range(8)
                ]
                assert "还没有收藏" in str(sdk_calls[-1])
        finally:
            await scheduler.close()
            await inference.close()
            if platform == "qq":
                await adapter.close()

    asyncio.run(run())
