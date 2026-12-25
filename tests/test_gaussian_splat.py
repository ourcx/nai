from __future__ import annotations

import asyncio
import io
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw
from test_qq_adapter import event, mock_adapter

from nailong_classifier.application import bot
from nailong_classifier.application.features.gaussian_splat import (
    GaussianSplatRequest,
    parse_gaussian_splat_request,
)
from nailong_classifier.application.services import BackendServices, SerializedPredictor
from nailong_classifier.imaging.gaussian_splat import (
    render_gaussian_splat_frame,
    render_gaussian_splat_gif,
)
from nailong_classifier.persistence.storage import BotStore


def _transparent_sticker_bytes() -> bytes:
    img = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((20, 20, 108, 108), fill=(255, 210, 60, 255))
    draw.ellipse((42, 46, 54, 58), fill=(30, 30, 30, 255))
    draw.ellipse((74, 46, 86, 58), fill=(30, 30, 30, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _white_bg_jpeg_bytes() -> bytes:
    img = Image.new("RGB", (128, 128), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse((24, 24, 104, 104), fill=(90, 200, 110))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


@pytest.mark.parametrize(
    "text,expected",
    [
        ("高斯泼溅", GaussianSplatRequest(style="full-sticker", label_override=None)),
        ("伪3d", GaussianSplatRequest(style="full-sticker", label_override=None)),
        ("3D化", GaussianSplatRequest(style="full-sticker", label_override=None)),
        ("把这张图转成高斯泼溅", GaussianSplatRequest(style="full-sticker", label_override=None)),
        ("高斯点云", GaussianSplatRequest(style="point-cloud", label_override=None)),
        ("高斯泼溅 点云", GaussianSplatRequest(style="point-cloud", label_override=None)),
        ("点云3D", GaussianSplatRequest(style="point-cloud", label_override=None)),
        ("高斯奶龙", GaussianSplatRequest(style="full-sticker", label_override="nailong")),
        ("点云奶蛙", GaussianSplatRequest(style="point-cloud", label_override="naiwa")),
        ("随机奶图", None),
        ("今天吃什么", None),
    ],
)
def test_parse_gaussian_splat_request(text: str, expected: GaussianSplatRequest | None):
    assert parse_gaussian_splat_request(text) == expected


@pytest.mark.parametrize("style", ["full-sticker", "point-cloud"])
@pytest.mark.parametrize("source_fn", [_transparent_sticker_bytes, _white_bg_jpeg_bytes])
def test_render_gaussian_splat_gif_and_frame(style, source_fn):
    source = source_fn()
    gif_bytes = render_gaussian_splat_gif(source, style=style, size=200, frames=8, sample_step=6)
    with Image.open(io.BytesIO(gif_bytes)) as gif:
        assert gif.format == "GIF"
        assert gif.size == (200, 200)
        assert getattr(gif, "n_frames", 1) == 8

    png_bytes = render_gaussian_splat_frame(source, style=style, size=220, sample_step=6)
    with Image.open(io.BytesIO(png_bytes)) as png:
        assert png.format == "PNG"
        assert png.size == (220, 220)


def test_qq_gaussian_splat_returns_static_preview_and_respects_feishu_isolation(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("sys.argv", ["nailong-bot"])
    args = bot.parse_args()
    args.state_dir = tmp_path
    args.catalog_document_id = args.catalog_section_block_id = None
    args.random_push_probability = args.douyin_video_push_probability = 0
    store = BotStore(tmp_path)
    # 仅有一张飞书内部图时，QQ 端不得外发。
    store.record_observation(
        image_bytes=_transparent_sticker_bytes(),
        source_message_id="om_feishu_only_gaussian",
        chat_id="oc_internal",
        chat_type="group",
        sender_id="ou_emp",
        predicted_label="nailong",
        confidence=0.95,
        accepted=True,
    )
    predictor = SerializedPredictor(SimpleNamespace(device="cpu", threshold=0.65))
    work_scheduler = bot.WorkScheduler({
        "background": bot.LaneConfig(
            concurrency=2,
            queue_capacity=4,
            timeout=30,
            overload_policy=bot.OverloadPolicy.DEGRADE_TEXT,
        ),
    })

    async def exercise():
        adapter, calls = await mock_adapter()

        async def wait_messages(expected_count: int) -> None:
            for _ in range(100):
                if len([p for path, p in calls if path.endswith("/messages")]) >= expected_count:
                    return
                await asyncio.sleep(0.05)

        async def connect_events():
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("高斯泼溅", id="g-empty"))
            await wait_messages(1)
            # 补充公开种子图后可正常返回 QQ 静态 3D 预览。
            store.register_seed(_white_bg_jpeg_bytes(), "naiwa")
            await adapter.handle_event("GROUP_AT_MESSAGE_CREATE", event("高斯点云", id="g-ok"))
            await wait_messages(2)

        monkeypatch.setattr(adapter, "connect", connect_events)
        await work_scheduler.start()
        try:
            await bot.run_adapter(
                args,
                adapter,
                BackendServices(
                    predictor,
                    store,
                    inference_dispatcher=bot.InferenceDispatcher(predictor),
                    work_scheduler=work_scheduler,
                ),
            )
            messages = [payload for path, payload in calls if path.endswith("/messages")]
            assert len(messages) == 2
            assert messages[0]["msg_type"] == 0
            assert "还没有可用" in messages[0]["content"]
            assert messages[1]["msg_type"] == 7
            assert "media" in messages[1]
            assert "高斯点云" in messages[1]["content"]
        finally:
            await work_scheduler.close()
            await adapter.close()

    asyncio.run(exercise())
