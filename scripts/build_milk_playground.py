#!/usr/bin/env python3
"""生成适合飞书聊天预览的“奶图盲盒”和“奶图变形”循环 GIF。"""

from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from build_gaussian_sticker import _background, _load_subject


@dataclass(frozen=True)
class Particles:
    xy: np.ndarray
    rgb: np.ndarray
    drift: np.ndarray
    size: np.ndarray


def _smooth(value: float) -> float:
    value = min(1.0, max(0.0, value))
    return value * value * (3 - 2 * value)


def _sample_particles(subject: Image.Image, *, count: int, seed: int) -> Particles:
    rgba = np.asarray(subject.convert("RGBA"))
    ys, xs = np.nonzero(rgba[..., 3] >= 64)
    if not len(xs):
        raise ValueError("输入图片没有可见像素")
    rng = np.random.default_rng(seed)
    choices = rng.choice(len(xs), size=count, replace=len(xs) < count)
    picked_x = xs[choices]
    picked_y = ys[choices]
    colors = rgba[picked_y, picked_x, :3]
    xy = np.column_stack(
        (
            picked_x / max(subject.width - 1, 1) - 0.5,
            picked_y / max(subject.height - 1, 1) - 0.5,
        )
    ).astype(np.float32)
    angles = rng.uniform(0, 2 * math.pi, count)
    strength = rng.uniform(0.45, 1.0, count)
    drift = np.column_stack((np.cos(angles), np.sin(angles))) * strength[:, None]
    return Particles(
        xy=xy,
        rgb=colors.astype(np.float32),
        drift=drift.astype(np.float32),
        size=rng.uniform(0.75, 1.35, count).astype(np.float32),
    )


def _fit_size(subject: Image.Image, extent: int, *, scale: float = 1.0) -> tuple[int, int]:
    aspect = subject.width / max(subject.height, 1)
    if aspect >= 1:
        width = round(extent * scale)
        height = round(width / aspect)
    else:
        height = round(extent * scale)
        width = round(height * aspect)
    return max(1, width), max(1, height)


def _place_subject(
    canvas: Image.Image,
    subject: Image.Image,
    *,
    center: tuple[float, float],
    extent: int,
    alpha: float,
    scale: float = 1.0,
) -> None:
    if alpha <= 0:
        return
    width, height = _fit_size(subject, extent, scale=scale)
    rendered = subject.resize((width, height), Image.Resampling.LANCZOS)
    if alpha < 0.999:
        rendered.putalpha(rendered.getchannel("A").point(lambda value: value * alpha))
    left = round(center[0] - width / 2)
    top = round(center[1] - height / 2)
    canvas.alpha_composite(rendered, (left, top))


def _draw_particles(
    canvas: Image.Image,
    positions: np.ndarray,
    colors: np.ndarray,
    sizes: np.ndarray,
    *,
    alpha: float,
) -> None:
    if alpha <= 0:
        return
    glow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    dots = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow, "RGBA")
    dot_draw = ImageDraw.Draw(dots, "RGBA")
    for index, (px, py) in enumerate(positions):
        radius = float(sizes[index])
        red, green, blue = (int(value) for value in colors[index])
        opacity = round(220 * alpha)
        glow_radius = radius * 2.8
        glow_draw.ellipse(
            (px - glow_radius, py - glow_radius, px + glow_radius, py + glow_radius),
            fill=(red, green, blue, round(55 * alpha)),
        )
        dot_draw.ellipse(
            (px - radius, py - radius, px + radius, py + radius),
            fill=(red, green, blue, opacity),
        )
    canvas.alpha_composite(glow.filter(ImageFilter.GaussianBlur(1.5)))
    canvas.alpha_composite(dots)


def _save_gif(frames: list[Image.Image], output: Path, *, duration_ms: int) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        output,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=duration_ms,
        loop=0,
        disposal=2,
        optimize=True,
    )


def build_blind_box(
    source: Path,
    output: Path,
    *,
    size: int = 420,
    frames: int = 60,
    duration_ms: int = 70,
) -> None:
    subject = _load_subject(source)
    particles = _sample_particles(subject, count=1900, seed=20261129)
    center = np.array([size / 2, size / 2 - size * 0.015], dtype=np.float32)
    extent = size * 0.68
    target = center + particles.xy * extent
    scatter = center + particles.drift * size * 0.34
    rendered: list[Image.Image] = []

    for index in range(frames):
        phase = index / frames
        if phase < 0.48:
            converge = _smooth((phase - 0.08) / 0.38)
        elif phase < 0.76:
            converge = 1.0
        else:
            converge = 1 - _smooth((phase - 0.76) / 0.24)
        orbit_angle = (1 - converge) * (phase * math.pi * 3.2)
        cos_a, sin_a = math.cos(orbit_angle), math.sin(orbit_angle)
        relative = scatter - center
        rotated = np.column_stack(
            (relative[:, 0] * cos_a - relative[:, 1] * sin_a,
             relative[:, 0] * sin_a + relative[:, 1] * cos_a)
        )
        positions = center + rotated * (1 - converge) + (target - center) * converge
        positions[:, 1] -= math.sin(math.pi * converge) * size * 0.035

        canvas = _background(size)
        particle_alpha = 1 - _smooth((converge - 0.68) / 0.3)
        _draw_particles(
            canvas,
            positions,
            particles.rgb,
            particles.size * size / 330,
            alpha=max(0.18, particle_alpha),
        )
        subject_alpha = _smooth((converge - 0.7) / 0.23)
        bounce = 1 + math.sin(math.pi * subject_alpha) * 0.055
        _place_subject(
            canvas,
            subject,
            center=(float(center[0]), float(center[1])),
            extent=round(extent),
            alpha=subject_alpha,
            scale=bounce,
        )

        if converge < 0.5:
            question = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            draw = ImageDraw.Draw(question)
            font = ImageFont.truetype(
                "/System/Library/Fonts/Supplemental/Arial Bold.ttf", round(size * 0.25)
            )
            opacity = round(210 * (1 - converge * 2))
            draw.text(
                (size / 2, size / 2 - size * 0.015),
                "?",
                font=font,
                anchor="mm",
                fill=(255, 235, 145, opacity),
                stroke_width=max(1, round(size / 140)),
                stroke_fill=(255, 172, 45, opacity),
            )
            canvas.alpha_composite(question.filter(ImageFilter.GaussianBlur(0.35)))
        rendered.append(canvas.convert("RGB"))
    _save_gif(rendered, output, duration_ms=duration_ms)


def _transition_frame(
    source: Image.Image,
    destination: Image.Image,
    source_particles: Particles,
    destination_particles: Particles,
    *,
    progress: float,
    size: int,
) -> Image.Image:
    progress = _smooth(progress)
    center = np.array([size / 2, size / 2 - size * 0.012], dtype=np.float32)
    extent = size * 0.67
    start = center + source_particles.xy * extent
    finish = center + destination_particles.xy * extent
    arc = np.column_stack(
        (
            source_particles.drift[:, 0] * math.sin(math.pi * progress) * size * 0.07,
            -np.full(len(start), math.sin(math.pi * progress) * size * 0.11)
            + source_particles.drift[:, 1] * size * 0.025,
        )
    )
    positions = start * (1 - progress) + finish * progress + arc
    colors = source_particles.rgb * (1 - progress) + destination_particles.rgb * progress
    sizes = (source_particles.size * (1 - progress) + destination_particles.size * progress)
    particle_alpha = math.sin(math.pi * progress) ** 0.55

    canvas = _background(size)
    source_alpha = 1 - _smooth(progress / 0.26)
    destination_alpha = _smooth((progress - 0.74) / 0.26)
    _place_subject(
        canvas,
        source,
        center=(float(center[0]), float(center[1])),
        extent=round(extent),
        alpha=source_alpha,
        scale=1 - 0.04 * min(progress / 0.26, 1),
    )
    _draw_particles(
        canvas,
        positions,
        colors,
        sizes * size / 330,
        alpha=particle_alpha,
    )
    _place_subject(
        canvas,
        destination,
        center=(float(center[0]), float(center[1])),
        extent=round(extent),
        alpha=destination_alpha,
        scale=0.96 + 0.04 * destination_alpha,
    )
    return canvas.convert("RGB")


def build_morph(
    first: Path,
    second: Path,
    output: Path,
    *,
    size: int = 420,
    frames: int = 72,
    duration_ms: int = 70,
) -> None:
    source = _load_subject(first)
    destination = _load_subject(second)
    particle_count = 2100
    source_particles = _sample_particles(source, count=particle_count, seed=20261130)
    destination_particles = _sample_particles(destination, count=particle_count, seed=20261201)
    rendered: list[Image.Image] = []
    for index in range(frames):
        phase = index / frames
        if phase < 0.16:
            progress = 0.0
            frame = _transition_frame(
                source,
                destination,
                source_particles,
                destination_particles,
                progress=progress,
                size=size,
            )
        elif phase < 0.5:
            progress = (phase - 0.16) / 0.34
            frame = _transition_frame(
                source,
                destination,
                source_particles,
                destination_particles,
                progress=progress,
                size=size,
            )
        elif phase < 0.66:
            frame = _transition_frame(
                source,
                destination,
                source_particles,
                destination_particles,
                progress=1.0,
                size=size,
            )
        else:
            progress = (phase - 0.66) / 0.34
            frame = _transition_frame(
                destination,
                source,
                destination_particles,
                source_particles,
                progress=progress,
                size=size,
            )
        rendered.append(frame)
    _save_gif(rendered, output, duration_ms=duration_ms)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    blind_box = subparsers.add_parser("blind-box", help="粒子盲盒揭晓")
    blind_box.add_argument("source", type=Path)
    blind_box.add_argument("output", type=Path)

    morph = subparsers.add_parser("morph", help="两张奶图之间粒子变形")
    morph.add_argument("first", type=Path)
    morph.add_argument("second", type=Path)
    morph.add_argument("output", type=Path)

    for command in (blind_box, morph):
        command.add_argument("--size", type=int, default=420)
        command.add_argument("--frames", type=int)
        command.add_argument("--duration-ms", type=int, default=70)

    args = parser.parse_args()
    if args.command == "blind-box":
        build_blind_box(
            args.source,
            args.output,
            size=args.size,
            frames=args.frames or 60,
            duration_ms=args.duration_ms,
        )
    else:
        build_morph(
            args.first,
            args.second,
            args.output,
            size=args.size,
            frames=args.frames or 72,
            duration_ms=args.duration_ms,
        )


if __name__ == "__main__":
    main()
