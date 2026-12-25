"""Media & Speech Mods 单元测试。"""

from __future__ import annotations

import asyncio
import io
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PIL import Image

from nailong_classifier.application.context import MentionRef, MessageContext, ResourceRef
from nailong_classifier.application.mods.base import BotMod
from nailong_classifier.application.mods.gaussian_splat_mod import GaussianSplatMod
from nailong_classifier.application.mods.pixel_art_mod import PixelArtMod
from nailong_classifier.application.mods.registry import ModRegistry
from nailong_classifier.application.mods.speech_mod import MAX_SPEECH_CHARS, SpeechMod
from nailong_classifier.application.mods.sticker_dub_mod import StickerDubMod
from nailong_classifier.application.mods.sticker_mod import MANAGE_BOARD_TEXT, StickerMod
from nailong_classifier.application.response import MessageAction, ResponsePlan
from nailong_classifier.application.runtime import BotRuntime


class SpeechError(Exception):
    """测试用 SpeechError，避免在测试中强依赖外部后端。"""


class _DummyDelivery:
    def __init__(self, *, send_ok: bool = True) -> None:
        self.send_ok = send_ok
        self.sent: list[tuple[str, Any, Any]] = []

    async def send(self, chat_id: str, content: Any, options: Any = None) -> Any:
        self.sent.append((chat_id, content, options))
        return SimpleNamespace(success=self.send_ok, error=None if self.send_ok else "mock_err")

    async def update_card(self, message_id: str, payload: Any) -> Any:
        return SimpleNamespace(success=True, error=None)


class _DummyLimiter:
    def __init__(self, *, reject_msg: str | None = None) -> None:
        self.reject_msg = reject_msg
        self.calls: list[tuple[str, str]] = []

    @contextmanager
    def admit(self, *, chat_id: str, user_id: str):
        self.calls.append((chat_id, user_id))
        if self.reject_msg:
            raise SpeechError(self.reject_msg)
        yield


def _png_bytes(
    color: tuple[int, int, int] = (255, 220, 40),
    size: tuple[int, int] = (24, 24),
) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _make_runtime(
    *,
    platform: str = "feishu",
    store: Any = None,
    channel: Any = None,
    services: Any = None,
    responses: Any = None,
    speech_dispatcher: Any = None,
    sticker_search: Any = None,
    sticker_describer: Any = None,
    send_milk_image: Any = None,
    send_text_with_optional_speech: Any = None,
    resolve_target_image: Any = None,
    resolve_analysis_image_url: Any = None,
    extra_helpers: dict[str, Any] | None = None,
    delivery: _DummyDelivery | None = None,
) -> tuple[BotRuntime, _DummyDelivery]:
    deliv = delivery or _DummyDelivery()

    async def _resolve_user(user_id: str, fallback: str | None = None) -> tuple[str, str]:
        label = fallback or user_id
        return label, label

    async def _resolve_milk_plan(
        _chat_id: str, user_id: str, fallback: str | None = None
    ) -> str:
        return fallback or user_id

    async def _upload_img(_data: bytes) -> str | None:
        return "img_mock"

    runtime = BotRuntime(
        store=store,
        delivery=deliv,
        channel=channel or SimpleNamespace(scope=SimpleNamespace(platform=platform)),
        platform=platform,
        chat_message_locks={},
        banners={},
        resolve_user_label=_resolve_user,
        resolve_milk_plan_label=_resolve_milk_plan,
        upload_feishu_card_image=_upload_img,
        services=services,
        responses=responses,
        speech_dispatcher=speech_dispatcher,
        sticker_search=sticker_search,
        sticker_describer=sticker_describer,
        send_milk_image=send_milk_image,
        send_text_with_optional_speech=send_text_with_optional_speech,
        resolve_target_image=resolve_target_image,
        resolve_analysis_image_url=resolve_analysis_image_url,
        extra_helpers=dict(extra_helpers or {}),
    )
    return runtime, deliv


def _ctx(
    text: str,
    *,
    platform: str = "feishu",
    chat_type: str = "group",
    mentioned_bot: bool = True,
    mentions: tuple[MentionRef, ...] = (),
    reply_to_message_id: str | None = None,
    resources: tuple[ResourceRef, ...] = (),
    metadata: dict[str, Any] | None = None,
) -> MessageContext:
    return MessageContext(
        platform=platform,
        chat_id="chat_1",
        chat_type=chat_type,
        message_id="msg_1",
        sender_id="u_alice",
        sender_name="Alice",
        content_type="text",
        text=text,
        mentioned_bot=mentioned_bot,
        mentions=mentions,
        reply_to_message_id=reply_to_message_id,
        resources=resources,
        metadata=metadata or {},
    )


def test_media_mods_specs_and_registry() -> None:
    mods = [
        SpeechMod(),
        StickerDubMod(),
        PixelArtMod(),
        GaussianSplatMod(),
        StickerMod(),
    ]
    registry = ModRegistry(mods)
    for mod in mods:
        assert isinstance(mod, BotMod)
        assert mod.help_entries
        assert mod.ai_cues is not None
        assert mod.ai_cues.cues

    ordered_ids = [mod.mod_id for mod in registry.mods()]
    assert ordered_ids == [
        "speech",
        "sticker_dub",
        "pixel_art",
        "gaussian_splat",
        "stickers",
    ]
    assert registry.get("speech").priority == 9_950  # type: ignore[union-attr]
    assert registry.get("sticker_dub").priority == 9_940  # type: ignore[union-attr]
    assert registry.get("pixel_art").priority == 9_935  # type: ignore[union-attr]
    assert registry.get("gaussian_splat").priority == 9_934  # type: ignore[union-attr]
    assert registry.get("stickers").priority == 9_850  # type: ignore[union-attr]

    assert "奶龙说" in registry.help_text_for_section("语音")
    assert "奶图配音" in registry.help_text_for_section("语音")
    assert "像素奶图" in registry.help_text_for_section("创作")
    assert "高斯泼溅" in registry.help_text_for_section("创作")
    assert "找图" in registry.help_text_for_section("表情")
    assert len(registry.export_ai_catalog()) == 5


def test_speech_mod_gating_and_disabled_fallback() -> None:
    mod = SpeechMod()
    assert mod.matches(_ctx("奶龙说 你好", mentioned_bot=True))
    assert not mod.matches(_ctx("奶龙说 你好", mentioned_bot=False, chat_type="group"))
    assert mod.matches(_ctx("奶龙说 你好", mentioned_bot=False, chat_type="p2p"))
    assert not mod.matches(_ctx("奶龙说 你好", platform="discord", mentioned_bot=True))

    async def run() -> None:
        store = SimpleNamespace(
            milk_name_for_user=lambda uid: (
                SimpleNamespace(milk_name="奶大王") if uid == "u_bob" else None
            )
        )
        runtime, _ = _make_runtime(store=store, speech_dispatcher=None)

        plan_say = await mod.handle(_ctx("奶龙说 你好"), runtime)
        assert plan_say.handled
        assert plan_say.messages[0].content["text"] == "语音功能暂未启用。"

        plan_callout_missing = await mod.handle(_ctx("语音喊人"), runtime)
        assert "用法：@机器人 语音喊人" in plan_callout_missing.messages[0].content["text"]

        plan_cold = await mod.handle(
            _ctx(
                "语音冷暴力 @Bob",
                mentions=(MentionRef(user_id="u_bob", name="Bob", is_bot=False),),
            ),
            runtime,
        )
        assert plan_cold.handled
        assert "奶大王" in plan_cold.messages[0].content["text"]

    asyncio.run(run())


def test_speech_mod_say_zero_arg_length_and_background_task() -> None:
    mod = SpeechMod()

    async def run() -> None:
        bundles: list[Any] = []
        limiter = _DummyLimiter()

        async def fake_send(bundle: Any) -> tuple[Any, Any]:
            bundles.append(bundle)
            return SimpleNamespace(success=True), SimpleNamespace(success=True)

        runtime, _ = _make_runtime(
            platform="qq",
            services=SimpleNamespace(speech_limiter=limiter),
            speech_dispatcher=SimpleNamespace(),
            send_text_with_optional_speech=fake_send,
        )

        # 超长文本拦截
        too_long = "哈" * (MAX_SPEECH_CHARS + 1)
        plan_long = await mod.handle(_ctx(f"奶龙说 {too_long}", platform="qq"), runtime)
        assert f"最多 {MAX_SPEECH_CHARS} 字" in plan_long.messages[0].content["text"]

        # 零参奶龙说自动抽样并走后台任务
        plan_zero = await mod.handle(_ctx("奶龙说", platform="qq"), runtime)
        assert plan_zero.handled
        assert len(plan_zero.tasks) == 1
        assert plan_zero.tasks[0].lane == "background"
        task_result = await plan_zero.tasks[0].run()
        assert task_result is None
        assert len(bundles) == 1
        assert bundles[0].audio_source == "wav"
        assert "想自定义台词发：奶龙说 你的话" in bundles[0].text_content["text"]
        assert limiter.calls == [("chat_1", "u_alice")]

        # 触发 SpeechError 限流提示
        limiter_blocked = _DummyLimiter(reject_msg="每人 30 秒内只能生成一次语音，稍等一下。")
        runtime_blocked, _ = _make_runtime(
            services=SimpleNamespace(speech_limiter=limiter_blocked),
            speech_dispatcher=SimpleNamespace(),
            send_text_with_optional_speech=fake_send,
        )
        plan_blocked = await mod.handle(_ctx("奶蛙说 呱"), runtime_blocked)
        err_plan = await plan_blocked.tasks[0].run()
        assert err_plan is not None
        assert "30 秒" in err_plan.messages[0].content["text"]

    asyncio.run(run())


def test_speech_mod_nainiang_detached_task() -> None:
    mod = SpeechMod()

    async def run() -> None:
        spawned: list[asyncio.Task[Any]] = []

        def spawn_detached(coro: Any, *, name: str) -> asyncio.Task[Any]:
            task = asyncio.create_task(coro, name=name)
            spawned.append(task)
            return task

        async def fake_generate(**kwargs: Any) -> Any:
            return SimpleNamespace(opus=b"opus-bytes", wav=b"wav-bytes", duration_ms=1200)

        runtime, delivery = _make_runtime(
            platform="feishu",
            services=SimpleNamespace(speech_limiter=_DummyLimiter()),
            speech_dispatcher=SimpleNamespace(generate=fake_generate),
            extra_helpers={"spawn_detached_task": spawn_detached},
        )
        plan = await mod.handle(_ctx("奶娘说 晚安"), runtime)
        assert plan.handled
        assert "奶娘正在准备语音" in plan.messages[0].content["text"]
        assert len(spawned) == 1
        await spawned[0]
        assert len(delivery.sent) == 1
        assert delivery.sent[0][1]["audio"]["source"] == b"opus-bytes"

    asyncio.run(run())


def test_sticker_dub_mod_referenced_and_random_asset(tmp_path: Path) -> None:
    mod = StickerDubMod()
    assert mod.matches(_ctx("奶图配音"))
    assert mod.matches(_ctx("奶蛙配音"))
    assert not mod.matches(_ctx("奶图配音", mentioned_bot=False, chat_type="group"))

    img_path = tmp_path / "naiwa.png"
    img_path.write_bytes(_png_bytes())
    asset = SimpleNamespace(id=7, label="naiwa", description="翻白眼", path=img_path)

    async def run() -> None:
        bundles: list[Any] = []
        sent_images: list[Any] = []

        async def fake_send_speech(bundle: Any) -> tuple[Any, Any]:
            bundles.append(bundle)
            return SimpleNamespace(success=True), SimpleNamespace(success=True)

        async def fake_send_milk_image(msg: Any, rec: Any, **kwargs: Any) -> None:
            sent_images.append((rec.id, kwargs))

        async def fake_resolve_url(img_bytes: bytes, **kwargs: Any) -> str | None:
            return "https://cdn.example/img.png"

        async def fake_generate_dub(img_bytes: bytes, *, voice: str, image_url: str | None) -> str:
            return f"{voice}:看我眼神"

        store = SimpleNamespace(
            asset_for_reference=lambda ref_id, external_only=False: (
                asset if ref_id == "om_ref" else None
            ),
            random_milk_asset=lambda label=None, prefer_described=True, external_only=False: asset,
        )
        runtime, _ = _make_runtime(
            store=store,
            services=SimpleNamespace(speech_limiter=_DummyLimiter()),
            speech_dispatcher=SimpleNamespace(),
            sticker_describer=SimpleNamespace(
                requires_feishu_cdn=True,
                generate_dub_line=fake_generate_dub,
            ),
            send_milk_image=fake_send_milk_image,
            send_text_with_optional_speech=fake_send_speech,
            resolve_analysis_image_url=fake_resolve_url,
        )

        # 回复已收录图片 -> 使用 Aily 看图台词 + 语音发送
        plan_ref = await mod.handle(_ctx("配音", reply_to_message_id="om_ref"), runtime)
        assert plan_ref.handled and len(plan_ref.tasks) == 1
        res = await plan_ref.tasks[0].run()
        assert res is None
        assert len(bundles) == 1
        assert bundles[0].voice == "naiwa"
        assert "naiwa:看我眼神" in bundles[0].text_content["text"]

        # 随机抽图且无 speech_dispatcher -> 发原图并回退文字台词
        legacy_msg = SimpleNamespace(resources=(), raw={})
        runtime_no_tts, _ = _make_runtime(
            store=store,
            speech_dispatcher=None,
            send_milk_image=fake_send_milk_image,
        )
        plan_rand = await mod.handle(
            _ctx("奶图配音", metadata={"legacy_message": legacy_msg}),
            runtime_no_tts,
        )
        res_rand = await plan_rand.tasks[0].run()
        assert res_rand is not None
        assert "奶蛙配音" in res_rand.messages[0].content["text"]
        assert sent_images == [(7, {"hdr_probability": 0.0, "reply_to": True})]

    asyncio.run(run())


def test_pixel_art_mod_feishu_card_and_qq_text(tmp_path: Path) -> None:
    mod = PixelArtMod()
    assert mod.matches(_ctx("像素奶图"))
    assert mod.matches(_ctx("像素化 16"))
    assert not mod.matches(_ctx("像素奶图", mentioned_bot=False, chat_type="group"))

    img_path = tmp_path / "nailong.png"
    img_path.write_bytes(_png_bytes((255, 200, 30)))
    asset = SimpleNamespace(id=3, label="nailong", path=img_path)

    async def run() -> None:
        store = SimpleNamespace(
            asset_for_reference=lambda ref_id, external_only=False: (
                asset if ref_id == "om_p" else None
            ),
            random_milk_asset=lambda label=None, external_only=False: asset,
        )
        rt_feishu, _ = _make_runtime(platform="feishu", store=store)
        plan_fs = await mod.handle(_ctx("像素化 12", reply_to_message_id="om_p"), rt_feishu)
        assert plan_fs.handled and len(plan_fs.tasks) == 1
        res_fs = await plan_fs.tasks[0].run()
        assert res_fs is not None
        assert "card" in res_fs.messages[0].content
        assert "fallback_text" in res_fs.messages[0].content

        rt_qq, _ = _make_runtime(platform="qq", store=store)
        plan_qq = await mod.handle(_ctx("像素奶龙 12", platform="qq"), rt_qq)
        res_qq = await plan_qq.tasks[0].run()
        assert res_qq is not None
        assert "text" in res_qq.messages[0].content
        assert "card" not in res_qq.messages[0].content

        empty_store = SimpleNamespace(
            asset_for_reference=lambda *a, **k: None,
            random_milk_asset=lambda *a, **k: None,
        )
        rt_empty, _ = _make_runtime(platform="feishu", store=empty_store)
        plan_empty = await mod.handle(_ctx("像素奶图"), rt_empty)
        res_empty = await plan_empty.tasks[0].run()
        assert res_empty is not None
        assert "还没有可用的奶图" in res_empty.messages[0].content["text"]

    asyncio.run(run())


def test_gaussian_splat_mod_feishu_gif_and_qq_static_preview(tmp_path: Path) -> None:
    mod = GaussianSplatMod()
    assert mod.matches(_ctx("高斯泼溅"))
    assert mod.matches(_ctx("高斯点云"))
    assert not mod.matches(_ctx("高斯泼溅", mentioned_bot=False, chat_type="group"))

    img_path = tmp_path / "splat.png"
    img_path.write_bytes(_png_bytes((120, 210, 80), size=(32, 32)))
    asset = SimpleNamespace(id=9, label="naiwa", path=img_path)

    async def run() -> None:
        observed_external: list[bool] = []

        def fake_random(label: str | None = None, external_only: bool = False) -> Any:
            observed_external.append(external_only)
            return asset

        store = SimpleNamespace(
            asset_for_reference=lambda ref_id, external_only=False: None,
            random_milk_asset=fake_random,
        )

        rt_feishu, _ = _make_runtime(platform="feishu", store=store)
        plan_fs = await mod.handle(_ctx("高斯泼溅"), rt_feishu)
        assert plan_fs.handled and len(plan_fs.tasks) == 1
        res_fs = await plan_fs.tasks[0].run()
        assert res_fs is not None
        gif_bytes = res_fs.messages[0].content["image"]["source"]
        assert gif_bytes[:6] in {b"GIF87a", b"GIF89a"}

        rt_qq, _ = _make_runtime(platform="qq", store=store)
        plan_qq = await mod.handle(_ctx("高斯点云", platform="qq"), rt_qq)
        res_qq = await plan_qq.tasks[0].run()
        assert res_qq is not None
        assert res_qq.messages[0].content["image"]["source"][:8] == b"\x89PNG\r\n\x1a\n"
        assert "QQ 返回静态 3D 预览" in res_qq.messages[0].content["caption"]
        assert observed_external == [False, True]

    asyncio.run(run())


def test_sticker_mod_search_manage_label_info_and_backfill(tmp_path: Path) -> None:
    mod = StickerMod()
    assert mod.matches(_ctx("找图 无语的奶蛙"))
    assert mod.matches(_ctx("表情标注台"))
    assert mod.matches(_ctx("补全表情描述"))
    assert not mod.matches(_ctx("找图 无语", mentioned_bot=False, chat_type="group"))
    assert mod.matches(_ctx("找图 无语", mentioned_bot=False, chat_type="p2p"))

    img_path = tmp_path / "s1.png"
    img_path.write_bytes(_png_bytes())
    asset = SimpleNamespace(id=12, label="naiwa", description="旧描述", path=img_path)

    async def run() -> None:
        search_calls: list[Any] = []
        sticker_search = SimpleNamespace(
            plan=lambda ctx, req: (
                search_calls.append(req),
                ResponsePlan(
                    messages=(MessageAction(content={"text": f"search:{req.text}"}),),
                    handled=True,
                ),
            )[1]
        )
        described_ids: list[int] = []

        async def fake_describe_historical(rec: Any, img_bytes: bytes) -> str | None:
            described_ids.append(rec.id)
            return "新补全描述"

        def fake_set_desc(asset_id: int, desc: str, source: str = "manual") -> Any:
            asset.description = desc
            return asset

        store = SimpleNamespace(
            asset_for_reference=lambda ref_id, external_only=False: (
                asset if ref_id == "om_s" else None
            ),
            set_asset_description=fake_set_desc,
            unannotated_assets=lambda limit=20: [asset],
        )

        runtime, _ = _make_runtime(
            store=store,
            sticker_search=sticker_search,
            sticker_describer=SimpleNamespace(),
            extra_helpers={"describe_historical_sticker_asset": fake_describe_historical},
        )

        # 搜索转发到 sticker_search
        plan_search = await mod.handle(_ctx("找图 无语的奶蛙"), runtime)
        assert plan_search.handled
        assert plan_search.messages[0].content["text"] == "search:无语的奶蛙"
        assert search_calls[0].action == "search"

        # 标注台
        plan_manage = await mod.handle(_ctx("表情标注台"), runtime)
        assert plan_manage.messages[0].content["text"] == MANAGE_BOARD_TEXT

        # 无引用时提示回复图片
        plan_no_ref = await mod.handle(_ctx("表情信息"), runtime)
        assert "请回复一张已经收录的图片" in plan_no_ref.messages[0].content["text"]

        # 信息与人工标注
        plan_info = await mod.handle(_ctx("表情信息", reply_to_message_id="om_s"), runtime)
        assert "#0012" in plan_info.messages[0].content["text"]
        assert "旧描述" in plan_info.messages[0].content["text"]

        plan_label = await mod.handle(
            _ctx("标注表情 一只奶蛙翻白眼", reply_to_message_id="om_s"),
            runtime,
        )
        assert plan_label.messages[0].content["text"] == "已更新图鉴 #0012：一只奶蛙翻白眼"

        # 补全表情描述
        plan_backfill = await mod.handle(_ctx("补全表情描述"), runtime)
        assert plan_backfill.handled and len(plan_backfill.tasks) == 1
        assert "最多处理 20 张" in plan_backfill.messages[0].content["text"]
        backfill_res = await plan_backfill.tasks[0].run()
        assert backfill_res is not None
        assert "本次补全了 1 张表情" in backfill_res.messages[0].content["text"]
        assert described_ids == [12]

        # 关闭描述服务时拒绝补全
        runtime_no_desc, _ = _make_runtime(store=store, sticker_describer=None)
        plan_closed = await mod.handle(_ctx("补全表情描述"), runtime_no_desc)
        assert "表情描述服务已关闭" in plan_closed.messages[0].content["text"]

    asyncio.run(run())
