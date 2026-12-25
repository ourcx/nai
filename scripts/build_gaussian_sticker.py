#!/usr/bin/env python3
"""把透明表情图生成适合聊天预览的伪 3D 高斯点云循环 GIF。

单张图没有真实背面信息，这里用角色轮廓估算凸面深度，再将采样像素渲染为柔边粒子。
这不是多视角 3D Gaussian Splatting 重建，但能保留原表情并在飞书中直接循环播放。
"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter


@dataclass(frozen=True)
class Cloud:
    xyz: np.ndarray
    rgb: np.ndarray
    alpha: np.ndarray
    scatter: np.ndarray
    size: np.ndarray


def _load_cloud(path: Path, *, sample_step: int) -> Cloud:
    with Image.open(path) as source:
        image = source.convert("RGBA")
    image.thumbnail((300, 300), Image.Resampling.LANCZOS)
    pixels = np.asarray(image)
    mask = pixels[..., 3] >= 48
    ys, xs = np.nonzero(mask)
    if not len(xs):
        raise ValueError("输入图片没有可见像素")

    left, right = xs.min(), xs.max()
    top, bottom = ys.min(), ys.max()
    sampled_y, sampled_x = np.mgrid[top : bottom + 1 : sample_step, left : right + 1 : sample_step]
    sampled_mask = mask[sampled_y, sampled_x]
    sampled_x = sampled_x[sampled_mask].astype(np.float32)
    sampled_y = sampled_y[sampled_mask].astype(np.float32)
    sampled = pixels[sampled_y.astype(int), sampled_x.astype(int)]

    cx = (left + right) / 2
    cy = (top + bottom) / 2
    rx = max((right - left) / 2, 1)
    ry = max((bottom - top) / 2, 1)
    x = sampled_x - cx
    y = sampled_y - cy

    # 单视图只能稳妥地估计正面凸面；过度推测会让眼睛和嘴在侧转时变形。
    normalized_radius = np.square(x / rx) + np.square(y / ry)
    z = np.sqrt(np.clip(1 - normalized_radius, 0, 1)) * min(rx, ry) * 0.34
    xyz = np.column_stack((x, y, z)).astype(np.float32)

    rng = np.random.default_rng(20261128)
    direction = xyz.copy()
    direction[:, 2] += min(rx, ry) * 0.25
    norm = np.linalg.norm(direction, axis=1, keepdims=True)
    direction /= np.maximum(norm, 1)
    direction += rng.normal(0, 0.22, direction.shape)
    scatter = direction * rng.uniform(0.35, 1.0, (len(xyz), 1))
    size = rng.uniform(0.82, 1.25, len(xyz)).astype(np.float32)
    return Cloud(
        xyz=xyz,
        rgb=sampled[:, :3].astype(np.uint8),
        alpha=sampled[:, 3].astype(np.uint8),
        scatter=scatter.astype(np.float32),
        size=size,
    )


def _background(size: int) -> Image.Image:
    y, x = np.mgrid[:size, :size]
    cx, cy = size * 0.5, size * 0.46
    distance = np.sqrt(np.square((x - cx) / size) + np.square((y - cy) / size))
    light = np.clip(1 - distance * 1.5, 0, 1)[..., None]
    outer = np.array([12, 16, 35], dtype=np.float32)
    inner = np.array([39, 43, 73], dtype=np.float32)
    rgb = outer + (inner - outer) * light
    return Image.fromarray(np.uint8(np.clip(rgb, 0, 255))).convert("RGBA")


def _load_subject(path: Path) -> Image.Image:
    with Image.open(path) as source:
        subject = source.convert("RGBA")
    bbox = subject.getbbox()
    if bbox is None:
        raise ValueError("输入图片没有可见像素")
    return subject.crop(bbox)


def _frame(cloud: Cloud, *, index: int, frames: int, size: int) -> Image.Image:
    phase = 2 * math.pi * index / frames
    turn = math.radians(34) * math.sin(phase)
    disperse = 0.5 - 0.5 * math.cos(phase)
    pulse = 1 + 0.025 * math.sin(phase * 2)

    xyz = cloud.xyz.copy()
    xyz += cloud.scatter * (disperse * 24)
    cos_a, sin_a = math.cos(turn), math.sin(turn)
    x = xyz[:, 0] * cos_a + xyz[:, 2] * sin_a
    z = -xyz[:, 0] * sin_a + xyz[:, 2] * cos_a
    y = xyz[:, 1]

    focal = 560.0
    perspective = focal / np.clip(focal - z, 360, 760)
    scale = size / 360 * pulse
    screen_x = size / 2 + x * scale * perspective
    screen_y = size / 2 + y * scale * perspective - size * 0.01
    radii = (1.22 + 0.75 * perspective) * cloud.size * size / 420

    background = _background(size)
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    dots = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow, "RGBA")
    dot_draw = ImageDraw.Draw(dots, "RGBA")
    order = np.argsort(z)
    for point in order:
        px = float(screen_x[point])
        py = float(screen_y[point])
        radius = float(radii[point])
        red, green, blue = (int(channel) for channel in cloud.rgb[point])
        alpha = int(cloud.alpha[point])
        glow_radius = radius * 2.8
        glow_draw.ellipse(
            (px - glow_radius, py - glow_radius, px + glow_radius, py + glow_radius),
            fill=(red, green, blue, min(72, alpha // 3)),
        )
        dot_draw.ellipse(
            (px - radius, py - radius, px + radius, py + radius),
            fill=(red, green, blue, alpha),
        )

    glow = glow.filter(ImageFilter.GaussianBlur(max(1.2, size / 240)))
    background.alpha_composite(glow)
    background.alpha_composite(dots)

    # 少量游离高光用来补足“点云在空间中”的深度感，不改变角色主体。
    accent = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    accent_draw = ImageDraw.Draw(accent, "RGBA")
    for spark in range(16):
        spark_phase = phase + spark * 2.399
        orbit = size * (0.26 + (spark % 5) * 0.018)
        px = size / 2 + math.cos(spark_phase) * orbit
        py = size / 2 + math.sin(spark_phase * 1.17) * orbit * 0.76
        radius = 0.8 + (spark % 3) * 0.45
        accent_draw.ellipse(
            (px - radius, py - radius, px + radius, py + radius),
            fill=(255, 225, 112, 70 + (spark % 4) * 18),
        )
    background.alpha_composite(accent.filter(ImageFilter.GaussianBlur(0.55)))
    return background.convert("RGB")


def _full_sticker_frame(
    subject: Image.Image,
    cloud: Cloud,
    *,
    index: int,
    frames: int,
    size: int,
) -> Image.Image:
    """主体始终完整，点云只承担空间层次和运动拖尾。"""
    phase = 2 * math.pi * index / frames
    turn = math.sin(phase)
    breathe = 1 + 0.018 * math.sin(phase * 2)
    background = _background(size)

    base_extent = int(size * 0.68 * breathe)
    aspect = subject.width / max(subject.height, 1)
    if aspect >= 1:
        target_w = base_extent
        target_h = max(1, round(base_extent / aspect))
    else:
        target_h = base_extent
        target_w = max(1, round(base_extent * aspect))

    # 水平压缩和少量横移就足以产生侧转感，避免单图硬拉透视造成脸部变形。
    target_w = max(1, round(target_w * (1 - 0.075 * abs(turn))))
    center_x = size / 2 + turn * size * 0.018
    center_y = size / 2 - size * 0.015
    left = round(center_x - target_w / 2)
    top = round(center_y - target_h / 2)
    transformed = subject.resize((target_w, target_h), Image.Resampling.LANCZOS)

    # 背后只保留低透明粒子副本，不再拆掉主体五官。
    particles = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    particle_draw = ImageDraw.Draw(particles, "RGBA")
    cloud_scale = base_extent / 300
    trail = 7 + 10 * abs(turn)
    for point in range(0, len(cloud.xyz), 3):
        x, y, _ = cloud.xyz[point]
        offset_x = cloud.scatter[point, 0] * trail - turn * size * 0.035
        offset_y = cloud.scatter[point, 1] * trail
        px = center_x + x * cloud_scale + offset_x
        py = center_y + y * cloud_scale + offset_y
        radius = (0.75 + cloud.size[point] * 0.8) * size / 420
        red, green, blue = (int(channel) for channel in cloud.rgb[point])
        alpha = min(82, int(cloud.alpha[point]) // 3)
        particle_draw.ellipse(
            (px - radius, py - radius, px + radius, py + radius),
            fill=(red, green, blue, alpha),
        )
    background.alpha_composite(particles.filter(ImageFilter.GaussianBlur(0.45)))

    alpha = transformed.getchannel("A")
    shadow = Image.new("RGBA", transformed.size, (255, 198, 48, 0))
    shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(size / 75)))
    shadow_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shadow_layer.alpha_composite(shadow, (left, top + round(size * 0.018)))
    # 外光与本体分层，确保深色飞书主题下轮廓仍然清楚。
    shadow_layer.putalpha(shadow_layer.getchannel("A").point(lambda value: value * 0.42))
    background.alpha_composite(shadow_layer)
    background.alpha_composite(transformed, (left, top))

    # 一道很轻的高光扫过主体，让循环不只是位移缩放。
    sweep = Image.new("L", transformed.size, 0)
    sweep_draw = ImageDraw.Draw(sweep)
    sweep_x = int((phase % (2 * math.pi)) / (2 * math.pi) * (target_w + size * 0.32))
    sweep_x -= round(size * 0.16)
    band = max(8, round(size * 0.035))
    sweep_draw.polygon(
        [
            (sweep_x - band, 0),
            (sweep_x + band, 0),
            (sweep_x - band + round(size * 0.16), target_h),
            (sweep_x - band * 3 + round(size * 0.16), target_h),
        ],
        fill=38,
    )
    sweep = ImageChops.multiply(sweep.filter(ImageFilter.GaussianBlur(band / 2)), alpha)
    bright_surface = transformed.convert("RGB").convert("L").point(
        lambda value: 255 if value >= 145 else 0
    )
    sweep = ImageChops.multiply(sweep, bright_surface)
    highlight = Image.new("RGBA", transformed.size, (255, 245, 190, 0))
    highlight.putalpha(sweep)
    background.alpha_composite(highlight, (left, top))
    return background.convert("RGB")


def build_gif(
    source: Path,
    output: Path,
    *,
    size: int = 420,
    frames: int = 48,
    duration_ms: int = 70,
    sample_step: int = 4,
) -> None:
    if size < 240 or size > 720:
        raise ValueError("输出尺寸需要在 240‑720 像素之间")
    if frames < 12 or frames > 120:
        raise ValueError("帧数需要在 12‑120 之间")
    if sample_step < 2 or sample_step > 10:
        raise ValueError("采样步长需要在 2‑10 之间")
    cloud = _load_cloud(source, sample_step=sample_step)
    rendered = [_frame(cloud, index=i, frames=frames, size=size) for i in range(frames)]
    output.parent.mkdir(parents=True, exist_ok=True)
    rendered[0].save(
        output,
        format="GIF",
        save_all=True,
        append_images=rendered[1:],
        duration=duration_ms,
        loop=0,
        disposal=2,
        optimize=True,
    )


def build_full_sticker_gif(
    source: Path,
    output: Path,
    *,
    size: int = 420,
    frames: int = 48,
    duration_ms: int = 70,
    sample_step: int = 4,
) -> None:
    if size < 240 or size > 720:
        raise ValueError("输出尺寸需要在 240‑720 像素之间")
    if frames < 12 or frames > 120:
        raise ValueError("帧数需要在 12‑120 之间")
    if sample_step < 2 or sample_step > 10:
        raise ValueError("采样步长需要在 2‑10 之间")
    cloud = _load_cloud(source, sample_step=sample_step)
    subject = _load_subject(source)
    rendered = [
        _full_sticker_frame(subject, cloud, index=i, frames=frames, size=size)
        for i in range(frames)
    ]
    output.parent.mkdir(parents=True, exist_ok=True)
    rendered[0].save(
        output,
        format="GIF",
        save_all=True,
        append_images=rendered[1:],
        duration=duration_ms,
        loop=0,
        disposal=2,
        optimize=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="透明 PNG/JPEG/WebP 表情图")
    parser.add_argument("output", type=Path, help="输出 GIF 路径")
    parser.add_argument("--size", type=int, default=420, help="方形输出边长，默认 420")
    parser.add_argument("--frames", type=int, default=48, help="循环帧数，默认 48")
    parser.add_argument("--duration-ms", type=int, default=70, help="单帧时长，默认 70ms")
    parser.add_argument("--sample-step", type=int, default=4, help="像素采样步长，越小越细腻")
    parser.add_argument(
        "--style",
        choices=("point-cloud", "full-sticker"),
        default="point-cloud",
        help="point-cloud 为全点云；full-sticker 始终保留完整表情",
    )
    args = parser.parse_args()
    builder = build_full_sticker_gif if args.style == "full-sticker" else build_gif
    builder(
        args.source,
        args.output,
        size=args.size,
        frames=args.frames,
        duration_ms=args.duration_ms,
        sample_step=args.sample_step,
    )


if __name__ == "__main__":
    main()
