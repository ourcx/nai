"""CronScheduler 与媒体/欢迎/初始化流水线单元测试。"""

from __future__ import annotations

import asyncio
import io
from datetime import datetime, time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from nailong_classifier.adapters.base import (
    ErrorCode,
    ImageTarget,
    Member,
    MembersAdded,
    SendError,
    SendResult,
)
from nailong_classifier.application.cron import (
    CronJob,
    CronScheduler,
    build_default_cron_scheduler,
    maybe_random_push,
    send_annual_report_speech,
    send_contest_showcase_to_chat,
    send_pending_annual_broadcasts,
    send_pending_contest_broadcasts,
    send_pending_daily_reports,
    send_pending_holiday_greetings,
    sync_catalog_document_once,
)
from nailong_classifier.application.dispatch import AsyncTaskDegraded
from nailong_classifier.application.media_pipeline import (
    MAX_IMAGE_BYTES,
    continue_chain,
    format_chain_caption,
    gif_recognition_frame,
    handle_media_message,
    handle_user_added,
    import_social_link,
    initialize_group,
    media_response_mode,
    send_milk_image,
    should_reply_media_error,
)
from nailong_classifier.application.runtime import DEFAULT_TIMEZONE, BotRuntime
from nailong_classifier.classification.model import Prediction


def _make_png_bytes(color: tuple[int, int, int] = (255, 220, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_scope(platform: str = "feishu", instance_id: str = "inst-1") -> Any:
    return SimpleNamespace(
        platform=platform,
        instance_id=instance_id,
        owns=lambda kind, item_id: True,
        key=lambda kind, raw_id: f"bot:v1:{platform}:{kind}:{raw_id}",
    )


def _make_runtime(
    *,
    platform: str = "feishu",
    store: Any | None = None,
    delivery: Any | None = None,
    channel: Any | None = None,
    args: Any | None = None,
    speech_dispatcher: Any | None = None,
    services: Any | None = None,
    responses: Any | None = None,
    reply: Any | None = None,
    reply_card: Any | None = None,
    extra_helpers: dict[str, Any] | None = None,
) -> BotRuntime:
    scope = _make_scope(platform)
    if channel is None:
        channel = SimpleNamespace(
            scope=scope,
            resolve=AsyncMock(return_value="测试用户"),
            resolve_image_target=AsyncMock(
                return_value=ImageTarget("", "", "none", "no_media"),
            ),
            download_target=AsyncMock(return_value=None),
            get_chat_members=AsyncMock(return_value=[]),
            get_recent_stickers=AsyncMock(return_value=[]),
        )
    if delivery is None:
        delivery = SimpleNamespace(
            send=AsyncMock(return_value=SendResult(success=True, message_id="msg-1")),
            update_card=AsyncMock(return_value=SendResult(success=True, message_id="msg-1")),
        )
    if store is None:
        store = MagicMock()
        store.identity_hash.side_effect = lambda val: f"h_{val}"
        store.proactive_enabled.return_value = True
    if args is None:
        args = SimpleNamespace(
            daily_report_time=time(23, 55),
            hdr_peak_nits=800.0,
            random_push_probability=1.0,
            random_push_cooldown_seconds=60,
            random_push_hdr_probability=0.0,
            catalog_document_id="doc-1",
            catalog_sync_retry_seconds=60,
            douyin_cookie_file=None,
            xiaohongshu_cookie_file=None,
        )
    return BotRuntime(
        store=store,
        delivery=delivery,
        channel=channel,
        platform=platform,
        chat_message_locks={},
        banners={"milk_kinship": {"source": "banner.png", "cache_key": "k", "alt": "alt"}},
        resolve_user_label=AsyncMock(return_value=("奶友", "open_1")),
        resolve_milk_plan_label=AsyncMock(return_value="奶友"),
        upload_feishu_card_image=AsyncMock(return_value="img_key_1"),
        timezone=DEFAULT_TIMEZONE,
        services=services,
        responses=responses,
        speech_dispatcher=speech_dispatcher,
        args=args,
        reply=reply or AsyncMock(return_value=SendResult(success=True, message_id="reply-1")),
        reply_card=reply_card
        or AsyncMock(return_value=SendResult(success=True, message_id="card-1")),
        extra_helpers=extra_helpers or {},
    )


def _make_message(
    *,
    chat_id: str = "chat-1",
    message_id: str = "m-1",
    sender_id: str = "u-1",
    sender_name: str = "奶友",
    chat_type: str = "group",
    mentioned_bot: bool = False,
    body_text: str = "hello",
) -> Any:
    return SimpleNamespace(
        chat_id=chat_id,
        message_id=message_id,
        sender_id=sender_id,
        sender_name=sender_name,
        chat_type=chat_type,
        mentioned_bot=mentioned_bot,
        body_text=body_text,
        content_text=body_text,
        raw_content_type="text",
        resources=[],
    )


# ---------------------------------------------------------------------------
# CronScheduler tests
# ---------------------------------------------------------------------------


def test_cron_scheduler_register_validation() -> None:
    scheduler = CronScheduler()

    async def noop(_now: datetime) -> None:
        return None

    job = CronJob(name="heartbeat", interval_seconds=5.0, run=noop)
    scheduler.register(job)
    assert [j.name for j in scheduler.jobs()] == ["heartbeat"]

    with pytest.raises(ValueError, match="Duplicate"):
        scheduler.register(CronJob(name="heartbeat", interval_seconds=5.0, run=noop))

    with pytest.raises(ValueError, match="interval_seconds"):
        scheduler.register(CronJob(name="bad", interval_seconds=0, run=noop))

    with pytest.raises(ValueError, match="non-empty"):
        scheduler.register(CronJob(name="   ", interval_seconds=1, run=noop))


def test_cron_scheduler_lifecycle_and_per_job_isolation() -> None:
    async def _run() -> None:
        good_calls: list[datetime] = []
        bad_calls: list[datetime] = []
        fixed_now = datetime(2026, 6, 1, 12, 0, tzinfo=DEFAULT_TIMEZONE)
        scheduler = CronScheduler(now_fn=lambda: fixed_now)

        async def good_job(now: datetime) -> None:
            good_calls.append(now)

        async def bad_job(now: datetime) -> None:
            bad_calls.append(now)
            raise RuntimeError("boom")

        async def disabled_job(_now: datetime) -> None:
            raise AssertionError("disabled job must never run")

        scheduler.register(
            CronJob(name="good", interval_seconds=0.02, run=good_job, run_immediately=True)
        )
        scheduler.register(
            CronJob(name="bad", interval_seconds=0.02, run=bad_job, run_immediately=True)
        )
        scheduler.register(
            CronJob(name="disabled", interval_seconds=0.02, run=disabled_job, enabled=False)
        )

        tasks = scheduler.start()
        assert len(tasks) == 2
        await asyncio.sleep(0.07)
        await scheduler.stop()

        snap = scheduler.snapshot()
        assert snap["good"]["runs"] >= 2
        assert snap["good"]["failures"] == 0
        assert snap["good"]["last_error"] is None
        assert snap["good"]["last_run_at"] == fixed_now.isoformat()
        assert snap["good"]["running"] is False

        assert snap["bad"]["runs"] >= 2
        assert snap["bad"]["failures"] == snap["bad"]["runs"]
        assert snap["bad"]["last_error"] == "RuntimeError: boom"
        assert snap["bad"]["running"] is False

        assert snap["disabled"]["runs"] == 0
        assert snap["disabled"]["enabled"] is False

    asyncio.run(_run())

def test_cron_scheduler_run_once_and_snapshot() -> None:
    async def _run() -> None:
        seen: list[datetime] = []
        scheduler = CronScheduler()

        async def job_fn(now: datetime) -> None:
            seen.append(now)

        async def failing_fn(_now: datetime) -> None:
            raise ValueError("bad value")

        scheduler.register(CronJob(name="ok", interval_seconds=60, run=job_fn))
        scheduler.register(CronJob(name="fail", interval_seconds=60, run=failing_fn))

        target_time = datetime(2026, 12, 30, 10, 30, tzinfo=DEFAULT_TIMEZONE)
        assert await scheduler.run_once("ok", now=target_time) is True
        assert seen == [target_time]

        assert await scheduler.run_once("fail", now=target_time) is False
        snap = scheduler.snapshot()
        assert snap["ok"]["runs"] == 1
        assert snap["ok"]["failures"] == 0
        assert snap["fail"]["runs"] == 1
        assert snap["fail"]["failures"] == 1
        assert snap["fail"]["last_error"] == "ValueError: bad value"

        with pytest.raises(KeyError):
            await scheduler.run_once("missing")

    asyncio.run(_run())

def test_build_default_cron_scheduler_platform_flags() -> None:
    feishu_rt = _make_runtime(
        platform="feishu",
        extra_helpers={"catalog_document": SimpleNamespace()},
    )
    feishu_sched = build_default_cron_scheduler(feishu_rt)
    feishu_snap = feishu_sched.snapshot()
    assert set(feishu_snap) == {
        "daily_reports",
        "contest_broadcasts",
        "annual_broadcasts",
        "holiday_greetings",
        "milk_egg_dms",
        "catalog_document_sync",
    }
    assert feishu_snap["daily_reports"]["enabled"] is True
    assert feishu_snap["milk_egg_dms"]["enabled"] is True
    assert feishu_snap["catalog_document_sync"]["enabled"] is True

    qq_rt = _make_runtime(platform="qq")
    qq_sched = build_default_cron_scheduler(qq_rt)
    qq_snap = qq_sched.snapshot()
    assert qq_snap["daily_reports"]["enabled"] is False
    assert qq_snap["contest_broadcasts"]["enabled"] is False
    assert qq_snap["holiday_greetings"]["enabled"] is False
    assert qq_snap["milk_egg_dms"]["enabled"] is False
    assert qq_snap["annual_broadcasts"]["enabled"] is True
    assert qq_snap["catalog_document_sync"]["enabled"] is False


# ---------------------------------------------------------------------------
# Extracted cron job function tests
# ---------------------------------------------------------------------------


def test_send_pending_daily_reports_sends_and_handles_revoked() -> None:
    async def _run() -> None:
        store = MagicMock()
        store.identity_hash.side_effect = lambda val: f"h_{val}"
        store.pending_daily_report_targets.side_effect = lambda day: (
            [
                SimpleNamespace(chat_id="chat-ok", report_day=day),
                SimpleNamespace(chat_id="chat-revoked", report_day=day),
            ]
            if day == "2026-06-01"
            else []
        )
        store.daily_stats.return_value = SimpleNamespace(
            milk_percent=80,
            nailong=6,
            naiwa=2,
            other=2,
            total=10,
            new_nailong=1,
        )

        async def fake_send(
            chat_id: str, content: dict[str, Any], options: Any = None
        ) -> SendResult:
            if chat_id == "chat-revoked":
                return SendResult(
                    success=False,
                    error=SendError(code=ErrorCode.TARGET_REVOKED, message="kicked"),
                )
            return SendResult(success=True, message_id="m-daily-1")

        delivery = SimpleNamespace(send=AsyncMock(side_effect=fake_send))
        rt = _make_runtime(platform="feishu", store=store, delivery=delivery)

        now = datetime(2026, 6, 2, 10, 0, tzinfo=DEFAULT_TIMEZONE)
        ok = await send_pending_daily_reports(rt, now)
        assert ok is False
        store.mark_daily_report_sent.assert_called_once_with(
            chat_id="chat-ok",
            report_day="2026-06-01",
            response_message_id="m-daily-1",
        )
        store.deactivate_chat.assert_called_once_with("chat-revoked")

        # QQ skips daily reports completely
        qq_rt = _make_runtime(platform="qq", store=store)
        assert await send_pending_daily_reports(qq_rt, "2026-06-01") is True

    asyncio.run(_run())

def test_send_pending_holiday_greetings_sends_due() -> None:
    async def _run() -> None:
        store = MagicMock()
        store.pending_holiday_greeting_targets.return_value = ["chat-1"]
        delivery = SimpleNamespace(
            send=AsyncMock(return_value=SendResult(success=True, message_id="m-hol"))
        )
        rt = _make_runtime(platform="feishu", store=store, delivery=delivery)
        greeting = SimpleNamespace(key="test:2026", text="节日快乐奶龙！")

        with patch(
            "nailong_classifier.application.cron.due_holiday_greetings",
            return_value=[greeting],
        ):
            await send_pending_holiday_greetings(
                rt,
                datetime(2026, 1, 1, 9, 0, tzinfo=DEFAULT_TIMEZONE),
            )

        delivery.send.assert_awaited_once_with("chat-1", {"text": "节日快乐奶龙！"}, None)
        store.mark_holiday_greeting_sent.assert_called_once_with("chat-1", "test:2026")

    asyncio.run(_run())

def test_contest_broadcast_and_showcase_sample_fallback() -> None:
    async def _run() -> None:
        store = MagicMock()
        store.list_contest_entries.return_value = []
        store.pending_contest_broadcast_targets.return_value = ["chat-c"]
        delivery = SimpleNamespace(
            send=AsyncMock(return_value=SendResult(success=True, message_id="m-c"))
        )
        rt = _make_runtime(platform="feishu", store=store, delivery=delivery)

        sent = await send_contest_showcase_to_chat(rt, "chat-c", allow_sample=True)
        assert sent is True
        assert delivery.send.await_count == 1

        # Test scheduled contest broadcast during active preheat phase
        delivery.send.reset_mock()
        fake_phase = SimpleNamespace(active=True, key="preheat")
        with patch(
            "nailong_classifier.application.cron.get_contest_phase",
            return_value=fake_phase,
        ):
            await send_pending_contest_broadcasts(
                rt,
                datetime(2026, 4, 25, 17, 0, tzinfo=DEFAULT_TIMEZONE),
            )
        assert store.mark_contest_broadcast_sent.call_count == 2

    asyncio.run(_run())

def test_annual_broadcast_and_speech_degradation() -> None:
    async def _run() -> None:
        store = MagicMock()
        store.assets_dir = Path("/tmp")
        store.pending_contest_broadcast_targets.return_value = ["chat-ann"]
        fake_report = SimpleNamespace(
            chat_hash="abcdef1234567890",
            total_observations=42,
        )
        store.group_annual_report.return_value = fake_report
        delivery = SimpleNamespace(
            send=AsyncMock(return_value=SendResult(success=True, message_id="m-ann"))
        )
        speech_dispatcher = SimpleNamespace(
            busy=False,
            generate=AsyncMock(side_effect=AsyncTaskDegraded("overloaded")),
        )
        rt = _make_runtime(
            platform="feishu",
            store=store,
            delivery=delivery,
            speech_dispatcher=speech_dispatcher,
        )

        with (
            patch(
                "nailong_classifier.application.cron.render_group_annual_poster",
                return_value=b"pngbytes",
            ),
            patch(
                "nailong_classifier.application.cron.build_group_annual_card",
                return_value={"header": {}},
            ),
            patch(
                "nailong_classifier.application.cron.format_group_report_text",
                return_value="年度报告文本",
            ),
            patch(
                "nailong_classifier.application.cron.build_group_annual_speech_line",
                return_value=("nailong", "年度快乐"),
            ),
        ):
            await send_pending_annual_broadcasts(
                rt,
                datetime(2026, 12, 30, 11, 0, tzinfo=DEFAULT_TIMEZONE),
            )

        store.mark_contest_broadcast_sent.assert_called_once_with(
            "chat-ann",
            "annual-report:2026:12-30",
        )
        # Speech degraded gracefully without raising
        await send_annual_report_speech(rt, "chat-ann", "nailong", "年度快乐")
        assert speech_dispatcher.generate.await_count == 2

    asyncio.run(_run())

def test_sync_catalog_document_once_syncs_new_image(tmp_path: Path) -> None:
    async def _run() -> None:
        img_path = tmp_path / "nailong.png"
        img_path.write_bytes(_make_png_bytes())

        record = SimpleNamespace(
            asset=SimpleNamespace(id=7, path=img_path, sha256="deadbeef"),
            image_block_id=None,
            file_token=None,
            parent_block_id=None,
            attempt_count=0,
        )
        store = MagicMock()
        store.pending_catalog_document_sync.return_value = [record]
        store.catalog_document_image_hashes.return_value = {}

        doc = SimpleNamespace(
            list_section_image_tokens=AsyncMock(return_value=[]),
            download_media=AsyncMock(return_value=b""),
            resolve_target_column=AsyncMock(return_value="col-1"),
            create_image_block=AsyncMock(return_value="blk-1"),
            upload_image=AsyncMock(return_value="tok-1"),
            replace_image=AsyncMock(return_value=None),
            client_token=lambda sha, action: f"{sha}:{action}",
        )
        rt = _make_runtime(store=store, extra_helpers={"catalog_document": doc})

        synced, failed = await sync_catalog_document_once(rt)
        assert (synced, failed) == (1, 0)
        store.mark_catalog_document_synced.assert_called_once_with(
            document_id="doc-1",
            asset_id=7,
            image_block_id="blk-1",
            file_token="tok-1",
        )

    asyncio.run(_run())

def test_maybe_random_push_sends_quote_and_respects_cooldown() -> None:
    async def _run() -> None:
        store = MagicMock()
        store.identity_hash.side_effect = lambda val: f"h_{val}"
        store.proactive_enabled.return_value = True
        store.random_quote.return_value = SimpleNamespace(
            id=9,
            text="我是奶龙！",
            source="naiva-abstract",
            speaker="奶龙",
        )
        delivery = SimpleNamespace(
            send=AsyncMock(return_value=SendResult(success=True, message_id="m-q"))
        )
        cooldowns: dict[str, float] = {}
        rt = _make_runtime(
            store=store,
            delivery=delivery,
            extra_helpers={"last_random_push": cooldowns},
        )
        msg = _make_message(body_text="今天天气真好")

        with patch("nailong_classifier.application.cron.secrets.choice", return_value=True):
            await maybe_random_push(rt, msg)
            # Second call immediately hits cooldown and does not send again
            await maybe_random_push(rt, msg)

        assert delivery.send.await_count == 1
        assert "我是奶龙！" in delivery.send.await_args.args[1]["text"]

    asyncio.run(_run())

# ---------------------------------------------------------------------------
# media_pipeline.py tests
# ---------------------------------------------------------------------------


def test_media_pipeline_pure_helpers() -> None:
    assert should_reply_media_error(mentioned_bot=True, chat_type="group") is True
    assert should_reply_media_error(mentioned_bot=False, chat_type="group") is False
    assert should_reply_media_error(mentioned_bot=False, chat_type="p2p") is True

    assert media_response_mode(mentioned_bot=True, chat_type="group", label="other") == "prediction"
    assert media_response_mode(mentioned_bot=False, chat_type="group", label="nailong") == "chain"
    assert media_response_mode(mentioned_bot=False, chat_type="p2p", label="other") == "prediction"
    assert media_response_mode(mentioned_bot=False, chat_type="group", label="other") == "silent"

    obs = SimpleNamespace(
        asset=SimpleNamespace(label="nailong", origin="collected", id=12),
        is_new_asset=True,
    )
    assert format_chain_caption(obs) == "奶龙接上了，新收录图鉴 #0012。"

    png = _make_png_bytes()
    assert gif_recognition_frame(png) == png


def test_send_milk_image_fallback_and_record(tmp_path: Path) -> None:
    async def _run() -> None:
        img_path = tmp_path / "milk.png"
        img_path.write_bytes(_make_png_bytes())
        asset = SimpleNamespace(id=3, label="nailong", path=img_path, sha256="abc")

        # First upload fails (derived), second succeeds (original)
        delivery = SimpleNamespace(
            send=AsyncMock(
                side_effect=[
                    SendResult(
                        success=False,
                        error=SendError(code=ErrorCode.UPLOAD_FAILED, message="upload err"),
                    ),
                    SendResult(success=True, message_id="m-milk-ok"),
                ]
            )
        )
        store = MagicMock()
        store.identity_hash.side_effect = lambda val: f"h_{val}"
        rt = _make_runtime(store=store, delivery=delivery)
        msg = _make_message()

        with patch(
            "nailong_classifier.application.media_pipeline.random_milk_image_content",
            return_value={"image": {"source": b"hdr-bytes"}},
        ):
            res = await send_milk_image(rt, msg, asset, hdr_probability=1.0, reply_to=True)

        assert res.success is True
        assert delivery.send.await_count == 2
        store.record_chain_reply.assert_called_once_with(
            chat_id="chat-1",
            label="nailong",
            asset_id=3,
            response_message_id="m-milk-ok",
        )

    asyncio.run(_run())

def test_continue_chain_sends_and_attaches_response(tmp_path: Path) -> None:
    async def _run() -> None:
        img_path = tmp_path / "reply.png"
        img_path.write_bytes(_make_png_bytes())
        reply_asset = SimpleNamespace(id=8, label="naiwa", path=img_path, sha256="sha-reply")
        obs = SimpleNamespace(
            id=99,
            asset=SimpleNamespace(id=1, label="naiwa", sha256="sha-in", origin="collected"),
            is_new_asset=False,
        )
        pred = Prediction(label="naiwa", confidence=0.95, accepted=True, scores={"naiwa": 0.95})

        store = MagicMock()
        store.identity_hash.side_effect = lambda val: f"h_{val}"
        store.proactive_enabled.return_value = True
        store.next_chain_asset.return_value = reply_asset
        delivery = SimpleNamespace(
            send=AsyncMock(return_value=SendResult(success=True, message_id="m-chain-1"))
        )
        rt = _make_runtime(store=store, delivery=delivery)
        msg = _make_message(mentioned_bot=False)

        await continue_chain(rt, msg, obs, pred)

        store.attach_response.assert_called_once_with(99, "m-chain-1")

    asyncio.run(_run())

def test_import_social_link_counts_and_replies() -> None:
    async def _run() -> None:
        png = _make_png_bytes()
        fake_images = [
            SimpleNamespace(content=png, source_key="k1", kind="image"),
            SimpleNamespace(content=b"", source_key="k2", kind="image"),
        ]

        def fake_iter(*_args: Any, **_kwargs: Any):
            yield from fake_images

        store = MagicMock()
        store.record_observation.return_value = SimpleNamespace(
            asset=SimpleNamespace(label="nailong"),
            is_new_asset=True,
        )
        inference_dispatcher = SimpleNamespace(
            predict_bytes=AsyncMock(
                return_value=Prediction(
                    label="nailong",
                    confidence=0.96,
                    accepted=True,
                    scores={"nailong": 0.96},
                )
            )
        )
        services = SimpleNamespace(
            notify_catalog_changed=MagicMock(),
            catalog_sync_events=[asyncio.Event()],
        )
        reply_mock = AsyncMock(return_value=SendResult(success=True, message_id="r-1"))
        rt = _make_runtime(
            store=store,
            services=services,
            reply=reply_mock,
            extra_helpers={"inference_dispatcher": inference_dispatcher},
        )
        msg = _make_message()

        with patch(
            "nailong_classifier.application.media_pipeline.iter_social_images",
            side_effect=fake_iter,
        ):
            await import_social_link(rt, msg, "https://example.com/post", announce=True)

        assert reply_mock.await_count == 2
        summary = reply_mock.await_args_list[1].args[1]
        assert "处理 2 张图片或视频帧" in summary
        assert "奶龙 1 张" in summary
        assert "新收录 1 张" in summary
        services.notify_catalog_changed.assert_called_once()

    asyncio.run(_run())

def test_handle_media_message_oversized_and_normal_prediction() -> None:
    async def _run() -> None:
        # 1. Oversized image when mentioned -> replies size error
        reply_mock = AsyncMock(return_value=SendResult(success=True, message_id="r-size"))
        channel = SimpleNamespace(
            scope=_make_scope("feishu"),
            resolve_image_target=AsyncMock(
                return_value=ImageTarget("m-1", "fk-1", "image", "resolved")
            ),
            download_target=AsyncMock(return_value=b"x" * (MAX_IMAGE_BYTES + 1)),
        )
        rt = _make_runtime(channel=channel, reply=reply_mock)
        await handle_media_message(rt, _make_message(mentioned_bot=True))
        assert "20 MB" in reply_mock.await_args.args[1]

        # 2. Normal image in p2p -> records observation and replies prediction
        png = _make_png_bytes()
        store = MagicMock()
        store.identity_hash.side_effect = lambda val: f"h_{val}"
        store.record_observation.return_value = SimpleNamespace(
            id=55,
            is_new_observation=True,
            is_new_asset=True,
            asset=SimpleNamespace(id=10, label="other", description=None),
        )
        channel2 = SimpleNamespace(
            scope=_make_scope("feishu"),
            resolve_image_target=AsyncMock(
                return_value=ImageTarget("m-2", "fk-2", "image", "resolved")
            ),
            download_target=AsyncMock(return_value=png),
        )
        inference_dispatcher = SimpleNamespace(
            predict_bytes=AsyncMock(
                return_value=Prediction(
                    label="other",
                    confidence=0.88,
                    accepted=True,
                    scores={"other": 0.88},
                )
            )
        )
        reply_mock2 = AsyncMock(return_value=SendResult(success=True, message_id="r-pred"))
        rt2 = _make_runtime(
            store=store,
            channel=channel2,
            reply=reply_mock2,
            extra_helpers={"inference_dispatcher": inference_dispatcher},
        )
        await handle_media_message(rt2, _make_message(chat_type="p2p", mentioned_bot=False))
        store.record_observation.assert_called_once()
        assert "其他" in reply_mock2.await_args.args[1]

    asyncio.run(_run())

def test_handle_user_added_and_release_on_failure() -> None:
    async def _run() -> None:
        store = MagicMock()
        store.identity_hash.side_effect = lambda val: f"h_{val}"
        store.proactive_enabled.return_value = True
        store.record_milk_kinships.return_value = set()
        store.claim_milk_name_welcome.return_value = True
        store.assign_milk_name.return_value = SimpleNamespace(milk_name="奶大王")

        delivery = SimpleNamespace(
            send=AsyncMock(
                return_value=SendResult(
                    success=False,
                    error=SendError(code=ErrorCode.UNKNOWN, message="fail"),
                )
            )
        )
        family_ids: dict[str, dict[str, str]] = {}
        rt = _make_runtime(
            store=store,
            delivery=delivery,
            extra_helpers={"family_member_ids": family_ids},
        )
        event = MembersAdded(
            chat_id="chat-w",
            members=(Member(id="u-new", name="小明"),),
            operator_id=None,
        )

        await handle_user_added(rt, event)
        assert family_ids["chat-w"]["h_u-new"] == "u-new"
        store.release_milk_name_welcome.assert_called_once_with("chat-w", "u-new")

    asyncio.run(_run())

def test_initialize_group_enrolls_members_and_stickers() -> None:
    async def _run() -> None:
        png = _make_png_bytes()
        store = MagicMock()
        store.record_observation.return_value = SimpleNamespace(is_new_asset=True)
        channel = SimpleNamespace(
            scope=_make_scope("feishu"),
            get_chat_members=AsyncMock(return_value=[Member(id="u-1", name="阿龙")]),
            get_recent_stickers=AsyncMock(
                return_value=[
                    SimpleNamespace(message_id="sm-1", file_key="sk-1", sender_id="u-1"),
                ]
            ),
            download_target=AsyncMock(return_value=png),
        )
        inference_dispatcher = SimpleNamespace(
            predict_bytes=AsyncMock(
                return_value=Prediction(
                    label="nailong",
                    confidence=0.99,
                    accepted=True,
                    scores={"nailong": 0.99},
                )
            )
        )
        services = SimpleNamespace(notify_catalog_changed=MagicMock())
        speech_mock = AsyncMock()
        rt = _make_runtime(
            store=store,
            channel=channel,
            services=services,
            extra_helpers={
                "inference_dispatcher": inference_dispatcher,
                "send_milk_name_speech": speech_mock,
            },
        )

        await initialize_group(rt, "chat-init")

        store.record_chat.assert_called_once_with("chat-init", "group")
        store.record_milk_family_members.assert_called_once_with(
            [("u-1", "阿龙")],
            chat_id="chat-init",
        )
        store.record_observation.assert_called_once()
        services.notify_catalog_changed.assert_called_once()
        speech_mock.assert_awaited_once_with("chat-init", "我进来了！")

    asyncio.run(_run())

