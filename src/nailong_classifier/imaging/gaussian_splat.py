"""把表情包或图片转换为伪 3D 视差 / 高斯泼溅（Gaussian Splatting）动图或静态预览图。

支持两种风格：
- full-sticker（默认）：基于单图轮廓/显著性估算连续深度图，结合真 3D 视差位移、法线高光与
  轻度透视倾斜，输出类似 3D 光栅表情卡 / 立体悬浮贴纸的循环动图。
- point-cloud：使用真实二维柔边高斯核（soft Gaussian kernel）在 3D 深度空间中做后到前
  alpha 混合泼溅，避免硬边圆点马赛克感。
"""

from __future__ import annotations

import io
import math
from collections import deque
from dataclasses import dataclass
from typing import Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

GaussianStyle = Literal["full-sticker", "point-cloud"]

DEFAULT_GIF_SIZE = 320
DEFAULT_GIF_FRAMES = 24
DEFAULT_GIF_DURATION_MS = 65
DEFAULT_SAMPLE_STEP = 4
DEFAULT_FRAME_SIZE = 360


@dataclass(frozen=True)
class _PreparedImage:
    rgba: np.ndarray  # (H, W, 4) float32 in [0, 255]
    depth: np.ndarray  # (H, W) float32 in [0, 1]
    normal_x: np.ndarray  # (H, W) float32
    normal_y: np.ndarray  # (H, W) float32
    is_cutout: bool


@dataclass(frozen=True)
class _SplatCloud:
    xyz: np.ndarray  # (N, 3) float32
    rgb: np.ndarray  # (N, 3) float32 in [0, 255]
    alpha: np.ndarray  # (N,) float32 in [0, 1]
    radius: np.ndarray  # (N,) float32
    scatter: np.ndarray  # (N, 3) float32


def _key_solid_border_background(image: Image.Image) -> tuple[Image.Image, bool]:
    """对无透明通道的纯色底表情包做边缘连通抠图，返回 (RGBA图, 是否为抠图主体)。"""
    rgba = np.asarray(image.convert("RGBA")).copy()
    alpha = rgba[..., 3]
    if float(np.mean(alpha < 240)) >= 0.04:
        return image.convert("RGBA"), True

    h, w = alpha.shape
    if h < 8 or w < 8:
        return image.convert("RGBA"), False

    rgb = rgba[..., :3].astype(np.int16)
    border = np.concatenate([rgb[0, :], rgb[-1, :], rgb[:, 0], rgb[:, -1]], axis=0)
    bg_rgb = np.median(border, axis=0)
    border_dist = np.abs(border - bg_rgb).max(axis=1)
    if float(np.mean(border_dist <= 30)) < 0.72:
        return image.convert("RGBA"), False

    close_bg = np.abs(rgb - bg_rgb).max(axis=2) <= 36
    visited = np.zeros((h, w), dtype=bool)
    queue: deque[tuple[int, int]] = deque()
    for x in range(w):
        if close_bg[0, x] and not visited[0, x]:
            visited[0, x] = True
            queue.append((0, x))
        if close_bg[h - 1, x] and not visited[h - 1, x]:
            visited[h - 1, x] = True
            queue.append((h - 1, x))
    for y in range(h):
        if close_bg[y, 0] and not visited[y, 0]:
            visited[y, 0] = True
            queue.append((y, 0))
        if close_bg[y, w - 1] and not visited[y, w - 1]:
            visited[y, w - 1] = True
            queue.append((y, w - 1))

    while queue:
        cy, cx = queue.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and not visited[ny, nx] and close_bg[ny, nx]:
                visited[ny, nx] = True
                queue.append((ny, nx))

    removed_ratio = float(visited.mean())
    if removed_ratio < 0.03 or removed_ratio > 0.92:
        return image.convert("RGBA"), False

    rgba[visited, 3] = 0
    result = Image.fromarray(rgba, mode="RGBA")
    soft_alpha = result.getchannel("A").filter(ImageFilter.GaussianBlur(0.8))
    result.putalpha(soft_alpha)
    return result, True


def _blur_array(arr: np.ndarray, radius: float) -> np.ndarray:
    img = Image.fromarray(np.uint8(np.clip(arr * 255.0, 0, 255)), mode="L")
    blurred = img.filter(ImageFilter.GaussianBlur(radius))
    return np.asarray(blurred, dtype=np.float32) / 255.0


def _estimate_depth_map(rgba: np.ndarray, *, is_cutout: bool) -> np.ndarray:
    """估算平滑的连续深度图 [0, 1]：主体凸起靠前，边缘与背景退后。"""
    h, w = rgba.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = (xx - (w - 1) / 2.0) / max(w / 2.0, 1.0)
    ny = (yy - (h - 1) / 2.0) / max(h / 2.0, 1.0)
    dome = np.clip(1.0 - (nx * nx * 0.72 + ny * ny * 0.72), 0.0, 1.0)
    dome = np.sqrt(dome)

    rgb = rgba[..., :3] / 255.0
    luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]

    if is_cutout:
        mask = (rgba[..., 3] >= 48).astype(np.float32)
        # 多尺度模糊轮廓近似欧氏距离场，让角色身体中部自然鼓起成 3D 浮雕。
        d1 = _blur_array(mask, max(3.0, min(h, w) * 0.04))
        d2 = _blur_array(mask, max(8.0, min(h, w) * 0.11))
        d3 = _blur_array(mask, max(16.0, min(h, w) * 0.22))
        contour_bulge = 0.35 * d1 + 0.40 * d2 + 0.25 * d3
        detail = _blur_array(luma * mask, max(2.0, min(h, w) * 0.025))
        depth = (0.72 * contour_bulge + 0.18 * dome + 0.10 * detail) * mask
    else:
        # 实景/纯色背景表情包：结合“与边缘背景色差异（显著性）”和中心凸起，让角色浮于背景前。
        border = np.concatenate([rgb[0, :], rgb[-1, :], rgb[:, 0], rgb[:, -1]], axis=0)
        bg_med = np.median(border, axis=0)
        color_diff = np.linalg.norm(rgb - bg_med, axis=2)
        color_diff /= max(float(np.percentile(color_diff, 95)), 0.15)
        saliency = np.clip(color_diff, 0.0, 1.0)
        saliency = _blur_array(saliency, max(6.0, min(h, w) * 0.07))
        depth = 0.58 * saliency + 0.32 * dome + 0.10 * _blur_array(luma, 3.0)

    depth = _blur_array(depth, max(2.5, min(h, w) * 0.025))
    lo, hi = float(depth.min()), float(depth.max())
    if hi - lo > 1e-4:
        depth = (depth - lo) / (hi - lo)
    return depth.astype(np.float32)


def _prepare_image(image_bytes: bytes, *, target_extent: int) -> _PreparedImage:
    with Image.open(io.BytesIO(image_bytes)) as source:
        source.seek(0)
        image = source.convert("RGBA")
    image.thumbnail((target_extent, target_extent), Image.Resampling.LANCZOS)
    keyed, is_cutout = _key_solid_border_background(image)
    if is_cutout:
        bbox = keyed.getbbox()
        if bbox is None:
            raise ValueError("输入图片没有可见像素")
        keyed = keyed.crop(bbox)
        keyed.thumbnail((target_extent, target_extent), Image.Resampling.LANCZOS)
    else:
        # 给整图加上圆角卡片蒙版，3D 倾斜时呈现精致的立体收藏卡质感。
        w, h = keyed.size
        radius = max(10, int(min(w, h) * 0.09))
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=255)
        keyed.putalpha(mask)

    rgba = np.asarray(keyed, dtype=np.float32)
    if not np.any(rgba[..., 3] >= 32):
        raise ValueError("输入图片没有可见像素")

    depth = _estimate_depth_map(rgba, is_cutout=is_cutout)
    gy, gx = np.gradient(depth)
    return _PreparedImage(
        rgba=rgba,
        depth=depth,
        normal_x=gx.astype(np.float32),
        normal_y=gy.astype(np.float32),
        is_cutout=is_cutout,
    )


def _studio_background(size: int, *, light: bool) -> np.ndarray:
    """返回 (size, size, 3) float32 柔和径向渐变背景。"""
    y, x = np.mgrid[:size, :size].astype(np.float32)
    cx, cy = size * 0.5, size * 0.44
    dist = np.sqrt(np.square((x - cx) / size) + np.square((y - cy) / size))
    glow = np.clip(1.0 - dist * 1.45, 0.0, 1.0)[..., None]
    if light:
        outer = np.array([224, 232, 246], dtype=np.float32)
        inner = np.array([250, 251, 255], dtype=np.float32)
    else:
        outer = np.array([15, 20, 38], dtype=np.float32)
        inner = np.array([42, 50, 84], dtype=np.float32)
    return outer + (inner - outer) * glow


def _bilinear_sample(img: np.ndarray, sx: np.ndarray, sy: np.ndarray) -> np.ndarray:
    """向量化双线性采样 (H, W, C)，越界返回 0。"""
    h, w = img.shape[:2]
    x0 = np.floor(sx).astype(np.int32)
    y0 = np.floor(sy).astype(np.int32)
    x1 = x0 + 1
    y1 = y0 + 1

    wx = (sx - x0)[..., None]
    wy = (sy - y0)[..., None]

    valid = (x0 >= 0) & (y0 >= 0) & (x1 < w) & (y1 < h)
    x0c = np.clip(x0, 0, w - 1)
    y0c = np.clip(y0, 0, h - 1)
    x1c = np.clip(x1, 0, w - 1)
    y1c = np.clip(y1, 0, h - 1)

    c00 = img[y0c, x0c]
    c10 = img[y0c, x1c]
    c01 = img[y1c, x0c]
    c11 = img[y1c, x1c]
    sampled = (
        c00 * (1.0 - wx) * (1.0 - wy)
        + c10 * wx * (1.0 - wy)
        + c01 * (1.0 - wx) * wy
        + c11 * wx * wy
    )
    sampled[~valid] = 0.0
    return sampled


def _render_parallax_3d_frame(
    prepared: _PreparedImage,
    base_bg: np.ndarray,
    *,
    index: int,
    frames: int,
    size: int,
) -> Image.Image:
    """真 3D 视差景深 + 透视倾角 + 表面法线高光 + 漂浮柔和光斑。"""
    phase = 2.0 * math.pi * index / frames
    # 环形 3D 机位轨道：左右摆动幅度更大，上下微仰俯，立体感最自然。
    yaw = math.sin(phase)
    pitch = 0.55 * math.cos(phase)

    h, w = prepared.rgba.shape[:2]
    # 将主体按比例放置在画布中央，四周留出 3D 投影与微距漂浮空间。
    scale = (size * 0.78) / max(h, w, 1)
    out_y, out_x = np.mgrid[0:size, 0:size].astype(np.float32)

    # 相对画布中心的归一化坐标 [-1, 1]
    nx = (out_x - size * 0.5) / (size * 0.5)
    ny = (out_y - size * 0.5) / (size * 0.5)

    # 3D 透视倾斜（近大远小）
    persp = 1.0 / np.clip(1.0 - (nx * yaw * 0.14 + ny * pitch * 0.10), 0.78, 1.28)
    ux = (nx * persp) * (size * 0.5) / scale + (w - 1) * 0.5
    uy = (ny * persp) * (size * 0.5) / scale + (h - 1) * 0.5

    # 两步迭代深度视差反投影：前景高深度区相对背景产生真实 3D 视差位移。
    d_est = _bilinear_sample(prepared.depth[..., None], ux, uy)[..., 0]
    shift = max(h, w) * 0.085
    sx = ux - (d_est - 0.35) * yaw * shift
    sy = uy - (d_est - 0.35) * pitch * shift * 0.85
    d_est = _bilinear_sample(prepared.depth[..., None], sx, sy)[..., 0]
    sx = ux - (d_est - 0.35) * yaw * shift
    sy = uy - (d_est - 0.35) * pitch * shift * 0.85

    warped = _bilinear_sample(prepared.rgba, sx, sy)
    gx = _bilinear_sample(prepared.normal_x[..., None], sx, sy)[..., 0]
    gy = _bilinear_sample(prepared.normal_y[..., None], sx, sy)[..., 0]

    # 基于表面法线与动态光源方向计算柔和 3D 立体明暗与微弱高光。
    lx, ly = -yaw * 0.75 + 0.25, -pitch * 0.65 - 0.35
    shade = np.clip(1.0 + (gx * lx + gy * ly) * 1.45, 0.86, 1.16)[..., None]
    spec = np.clip((gx * lx + gy * ly) * 2.2 + 0.12 * d_est, 0.0, 1.0) ** 3
    warped_rgb = np.clip(warped[..., :3] * shade + spec[..., None] * 26.0, 0.0, 255.0)
    warped_alpha = np.clip(warped[..., 3] / 255.0, 0.0, 1.0)[..., None]

    # 动态 3D 投影（随镜头反方向偏移）
    shadow_dx = -yaw * size * 0.032
    shadow_dy = size * 0.032 - pitch * size * 0.020
    shadow_mask = _bilinear_sample(
        prepared.rgba[..., 3:4] / 255.0,
        ux - shadow_dx / scale,
        uy - shadow_dy / scale,
    )[..., 0]
    shadow_soft = _blur_array(shadow_mask, max(6.0, size * 0.032))[..., None]

    canvas = base_bg.copy()
    shadow_strength = 0.26 if prepared.is_cutout else 0.42
    canvas = canvas * (1.0 - shadow_soft * shadow_strength)

    # 柔和的 3D 景深光斑（少量低透明高斯光点，营造空间层次而不抢戏）
    bg_particles = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    p_draw = ImageDraw.Draw(bg_particles, "RGBA")
    for idx in range(10):
        depth_layer = 0.5 + (idx % 3) * 0.25
        px = size * (0.15 + ((idx * 37) % 70) / 100.0) - yaw * size * 0.05 * depth_layer
        py = size * (0.14 + ((idx * 53) % 72) / 100.0) - pitch * size * 0.04 * depth_layer
        r = size * (0.012 + (idx % 3) * 0.008)
        color = (255, 224, 130, 48) if not prepared.is_cutout else (160, 190, 255, 52)
        p_draw.ellipse((px - r, py - r, px + r, py + r), fill=color)
    bg_particles = bg_particles.filter(ImageFilter.GaussianBlur(size * 0.015))
    bp = np.asarray(bg_particles, dtype=np.float32)
    bp_a = (bp[..., 3:4] / 255.0)
    canvas = canvas * (1.0 - bp_a) + bp[..., :3] * bp_a

    # 合成 3D 视差主体
    canvas = canvas * (1.0 - warped_alpha) + warped_rgb * warped_alpha
    return Image.fromarray(np.uint8(np.clip(canvas, 0, 255)), mode="RGB")


def _build_splat_cloud(prepared: _PreparedImage, *, sample_step: int) -> _SplatCloud:
    h, w = prepared.rgba.shape[:2]
    mask = prepared.rgba[..., 3] >= 48
    ys, xs = np.mgrid[0:h:sample_step, 0:w:sample_step]
    valid = mask[ys, xs]
    sy = ys[valid].astype(np.float32)
    sx = xs[valid].astype(np.float32)
    if not len(sx):
        raise ValueError("输入图片没有可采样像素")

    yi, xi = sy.astype(int), sx.astype(int)
    colors = prepared.rgba[yi, xi, :3]
    alphas = np.clip(prepared.rgba[yi, xi, 3] / 255.0, 0.0, 1.0)
    depths = prepared.depth[yi, xi]

    cx = (w - 1) * 0.5
    cy = (h - 1) * 0.5
    extent = max(h, w, 1)
    x = (sx - cx) / extent * 2.0
    y = (sy - cy) / extent * 2.0
    # 深度映射到 [-0.35, +0.55]，前景显著凸起
    z = (depths - 0.35) * 0.92
    xyz = np.column_stack((x, y, z)).astype(np.float32)

    rng = np.random.default_rng(20261208)
    scatter = rng.normal(0.0, 0.035, xyz.shape).astype(np.float32)
    scatter[:, 2] += 0.02
    # 中心前景粒子更细腻，边缘粒子更柔和蓬松
    radius = (sample_step * 0.92 + (1.0 - depths) * 0.65) * rng.uniform(0.9, 1.15, len(xyz))
    return _SplatCloud(
        xyz=xyz,
        rgb=colors.astype(np.float32),
        alpha=(alphas * 0.82).astype(np.float32),
        radius=radius.astype(np.float32),
        scatter=scatter,
    )


def _gaussian_kernel(half: int) -> np.ndarray:
    grid = np.arange(-half, half + 1, dtype=np.float32)
    yy, xx = np.meshgrid(grid, grid, indexing="ij")
    sigma = max(half * 0.48, 0.8)
    return np.exp(-0.5 * (xx * xx + yy * yy) / (sigma * sigma)).astype(np.float32)


def _render_soft_gaussian_splat_frame(
    cloud: _SplatCloud,
    base_bg: np.ndarray,
    *,
    index: int,
    frames: int,
    size: int,
) -> Image.Image:
    """使用真实柔边二维高斯核做从后到前 alpha 混合泼溅。"""
    phase = 2.0 * math.pi * index / frames
    yaw = math.radians(24.0) * math.sin(phase)
    pitch = math.radians(10.0) * math.cos(phase)
    breathe = 0.5 - 0.5 * math.cos(phase)

    xyz = cloud.xyz + cloud.scatter * (breathe * 0.85)
    cy, sy = math.cos(yaw), math.sin(yaw)
    cp, sp = math.cos(pitch), math.sin(pitch)

    # 先绕 Y 轴（左右转），再绕 X 轴（上下俯仰）
    x1 = xyz[:, 0] * cy + xyz[:, 2] * sy
    z1 = -xyz[:, 0] * sy + xyz[:, 2] * cy
    y2 = xyz[:, 1] * cp - z1 * sp
    z2 = xyz[:, 1] * sp + z1 * cp

    focal = 3.2
    persp = focal / np.clip(focal - z2, 1.8, 5.0)
    scale = size * 0.39
    px = np.rint(size * 0.5 + x1 * scale * persp).astype(np.int32)
    py = np.rint(size * 0.5 + y2 * scale * persp).astype(np.int32)
    pr = np.clip(np.rint(cloud.radius * persp * (size / 220.0)), 2, 10).astype(np.int32)

    kernels = {r: _gaussian_kernel(r) for r in range(2, 11)}
    canvas = base_bg.copy()
    order = np.argsort(z2)

    for idx in order:
        cx_i = int(px[idx])
        cy_i = int(py[idx])
        r = int(pr[idx])
        x0 = cx_i - r
        y0 = cy_i - r
        x1_i = cx_i + r + 1
        y1_i = cy_i + r + 1
        if x1_i <= 0 or y1_i <= 0 or x0 >= size or y0 >= size:
            continue
        kx0 = max(0, -x0)
        ky0 = max(0, -y0)
        kx1 = (2 * r + 1) - max(0, x1_i - size)
        ky1 = (2 * r + 1) - max(0, y1_i - size)
        dx0 = max(0, x0)
        dy0 = max(0, y0)
        dx1 = min(size, x1_i)
        dy1 = min(size, y1_i)

        w_patch = kernels[r][ky0:ky1, kx0:kx1] * float(cloud.alpha[idx])
        w3 = w_patch[..., None]
        region = canvas[dy0:dy1, dx0:dx1]
        canvas[dy0:dy1, dx0:dx1] = region * (1.0 - w3) + cloud.rgb[idx] * w3

    return Image.fromarray(np.uint8(np.clip(canvas, 0, 255)), mode="RGB")


def render_gaussian_splat_gif(
    image_bytes: bytes,
    *,
    style: GaussianStyle = "full-sticker",
    size: int = DEFAULT_GIF_SIZE,
    frames: int = DEFAULT_GIF_FRAMES,
    duration_ms: int = DEFAULT_GIF_DURATION_MS,
    sample_step: int = DEFAULT_SAMPLE_STEP,
) -> bytes:
    """将图片字节渲染为伪 3D 视差 / 高斯泼溅循环 GIF 字节。"""
    if not 180 <= size <= 512:
        raise ValueError("输出尺寸需要在 180-512 像素之间")
    if not 8 <= frames <= 60:
        raise ValueError("帧数需要在 8-60 之间")
    if not 2 <= sample_step <= 10:
        raise ValueError("采样步长需要在 2-10 之间")

    if style == "point-cloud":
        prepared = _prepare_image(image_bytes, target_extent=168)
        cloud = _build_splat_cloud(prepared, sample_step=sample_step)
        base_bg = _studio_background(size, light=False)
        rendered = [
            _render_soft_gaussian_splat_frame(cloud, base_bg, index=i, frames=frames, size=size)
            for i in range(frames)
        ]
    else:
        prepared = _prepare_image(image_bytes, target_extent=min(280, size))
        base_bg = _studio_background(size, light=prepared.is_cutout)
        rendered = [
            _render_parallax_3d_frame(prepared, base_bg, index=i, frames=frames, size=size)
            for i in range(frames)
        ]

    output = io.BytesIO()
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
    return output.getvalue()


def render_gaussian_splat_frame(
    image_bytes: bytes,
    *,
    style: GaussianStyle = "full-sticker",
    size: int = DEFAULT_FRAME_SIZE,
    sample_step: int = 4,
) -> bytes:
    """渲染单张最具立体感的伪 3D / 高斯泼溅 PNG（用于 QQ 等静态预览平台）。"""
    if not 180 <= size <= 640:
        raise ValueError("输出尺寸需要在 180-640 像素之间")
    frames = 24
    hero_index = 6
    if style == "point-cloud":
        prepared = _prepare_image(image_bytes, target_extent=180)
        cloud = _build_splat_cloud(prepared, sample_step=sample_step)
        base_bg = _studio_background(size, light=False)
        frame = _render_soft_gaussian_splat_frame(
            cloud, base_bg, index=hero_index, frames=frames, size=size
        )
    else:
        prepared = _prepare_image(image_bytes, target_extent=min(300, size))
        base_bg = _studio_background(size, light=prepared.is_cutout)
        frame = _render_parallax_3d_frame(
            prepared, base_bg, index=hero_index, frames=frames, size=size
        )
    output = io.BytesIO()
    frame.save(output, format="PNG")
    return output.getvalue()
