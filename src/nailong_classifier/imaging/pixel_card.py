"""将奶图转换为飞书 Card JSON 2.0 彩色像素画卡片与通用方块字符画。"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from typing import Any

from PIL import Image

DEFAULT_PIXEL_WIDTH = 28
MIN_PIXEL_WIDTH = 12
MAX_PIXEL_WIDTH = 36
DEFAULT_MAX_COLORS = 24
MIN_COLORS = 6
MAX_COLORS = 32
DEFAULT_CHAR_ASPECT = 1.85
MAX_CARD_JSON_BYTES = 26_000

_BLOCK_CHAR = "█"

_EMOJI_PALETTE: tuple[tuple[tuple[int, int, int], str], ...] = (
    ((228, 61, 48), "🟥"),
    ((242, 140, 40), "🟧"),
    ((247, 211, 54), "🟨"),
    ((76, 175, 80), "🟩"),
    ((47, 128, 237), "🟦"),
    ((155, 81, 224), "🟪"),
    ((139, 90, 43), "🟫"),
    ((34, 34, 34), "⬛"),
    ((242, 242, 242), "⬜"),
)


@dataclass(frozen=True)
class PixelArtCardResult:
    card: dict[str, Any]
    fallback_text: str
    width: int
    height: int
    color_count: int
    json_bytes: int


def _open_rgb_image(image_bytes: bytes) -> Image.Image:
    with Image.open(io.BytesIO(image_bytes)) as opened:
        opened.seek(0)
        if opened.mode in {"RGBA", "LA"} or (
            opened.mode == "P" and "transparency" in opened.info
        ):
            rgba = opened.convert("RGBA")
            canvas = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            canvas.alpha_composite(rgba)
            return canvas.convert("RGB")
        return opened.convert("RGB")


def _compute_grid_size(
    orig_width: int,
    orig_height: int,
    *,
    target_width: int,
    char_aspect: float = DEFAULT_CHAR_ASPECT,
    max_height: int = 32,
) -> tuple[int, int]:
    width = max(MIN_PIXEL_WIDTH, min(MAX_PIXEL_WIDTH, int(target_width)))
    safe_w = max(1, orig_width)
    safe_h = max(1, orig_height)
    height = round(width * (safe_h / safe_w) / char_aspect)
    height = max(8, min(max_height, height))
    return width, height


def _nearest_emoji(rgb: tuple[int, int, int]) -> str:
    r, g, b = rgb
    best_emoji = "⬜"
    best_dist = 1 << 30
    for (pr, pg, pb), emoji in _EMOJI_PALETTE:
        dr = r - pr
        dg = g - pg
        db = b - pb
        dist = dr * dr + dg * dg + db * db
        if dist < best_dist:
            best_dist = dist
            best_emoji = emoji
    return best_emoji


def _iter_pixels(image: Image.Image) -> list[Any]:
    getter = getattr(image, "get_flattened_data", None)
    if callable(getter):
        return list(getter())
    return list(image.getdata())


def image_to_emoji_pixel_art(
    image_bytes: bytes,
    *,
    width: int = 12,
    max_height: int = 12,
) -> str:
    """将图片转为通用彩色方块 Emoji 像素画，用于纯文本/QQ 兜底。"""
    rgb = _open_rgb_image(image_bytes)
    grid_w = max(6, min(16, int(width)))
    grid_h = max(6, min(max_height, round(grid_w * (rgb.height / max(1, rgb.width)))))
    resized = rgb.resize((grid_w, grid_h), Image.Resampling.LANCZOS)
    pixels = _iter_pixels(resized)
    lines: list[str] = []
    for y in range(grid_h):
        row_start = y * grid_w
        lines.append("".join(_nearest_emoji(pixels[row_start + x]) for x in range(grid_w)))
    return "\n".join(lines)


def _render_card_once(
    rgb: Image.Image,
    *,
    width: int,
    max_colors: int,
    caption: str | None = None,
) -> tuple[dict[str, Any], int, int, int, int]:
    grid_w, grid_h = _compute_grid_size(rgb.width, rgb.height, target_width=width)
    resized = rgb.resize((grid_w, grid_h), Image.Resampling.LANCZOS)
    quantized = resized.quantize(
        colors=max(MIN_COLORS, min(MAX_COLORS, int(max_colors))),
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.NONE,
    )
    raw_palette = quantized.getpalette() or []
    indices = _iter_pixels(quantized)

    used_to_token: dict[int, str] = {}
    color_styles: dict[str, dict[str, str]] = {}

    def token_for(palette_idx: int) -> str:
        existing = used_to_token.get(palette_idx)
        if existing is not None:
            return existing
        token = f"c{len(used_to_token)}"
        used_to_token[palette_idx] = token
        base = palette_idx * 3
        r = raw_palette[base] if base + 2 < len(raw_palette) else 128
        g = raw_palette[base + 1] if base + 2 < len(raw_palette) else 128
        b = raw_palette[base + 2] if base + 2 < len(raw_palette) else 128
        rgba = f"rgba({r},{g},{b},1)"
        color_styles[token] = {"light_mode": rgba, "dark_mode": rgba}
        return token

    rows: list[str] = []
    for y in range(grid_h):
        row_start = y * grid_w
        parts: list[str] = []
        run_idx = indices[row_start]
        run_len = 1
        for x in range(1, grid_w):
            cur = indices[row_start + x]
            if cur == run_idx:
                run_len += 1
            else:
                parts.append(f"<font color='{token_for(run_idx)}'>{_BLOCK_CHAR * run_len}</font>")
                run_idx = cur
                run_len = 1
        parts.append(f"<font color='{token_for(run_idx)}'>{_BLOCK_CHAR * run_len}</font>")
        rows.append("".join(parts))

    elements: list[dict[str, Any]] = [
        {
            "tag": "markdown",
            "content": "\n".join(rows),
        }
    ]
    if caption:
        elements.append(
            {
                "tag": "markdown",
                "content": f"<font color='grey'>{caption}</font>",
            }
        )

    card: dict[str, Any] = {
        "schema": "2.0",
        "config": {
            "width_mode": "default",
            "style": {
                "color": color_styles,
            },
        },
        "body": {
            "elements": elements,
        },
    }
    encoded = json.dumps(card, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return card, grid_w, grid_h, len(color_styles), len(encoded)


def build_pixel_art_card(
    image_bytes: bytes,
    *,
    width: int = DEFAULT_PIXEL_WIDTH,
    max_colors: int = DEFAULT_MAX_COLORS,
    caption: str | None = None,
    max_json_bytes: int = MAX_CARD_JSON_BYTES,
) -> PixelArtCardResult:
    """将图片转换为符合飞书 30KB 上限的 Card JSON 2.0 像素画卡片。"""
    rgb = _open_rgb_image(image_bytes)
    cur_width = max(MIN_PIXEL_WIDTH, min(MAX_PIXEL_WIDTH, int(width)))
    cur_colors = max(MIN_COLORS, min(MAX_COLORS, int(max_colors)))

    card: dict[str, Any]
    grid_w = cur_width
    grid_h = 8
    color_count = cur_colors
    json_bytes = 0

    while True:
        card, grid_w, grid_h, color_count, json_bytes = _render_card_once(
            rgb,
            width=cur_width,
            max_colors=cur_colors,
            caption=caption,
        )
        if json_bytes <= max_json_bytes or (
            cur_width <= MIN_PIXEL_WIDTH and cur_colors <= MIN_COLORS
        ):
            break
        if cur_colors > 12:
            cur_colors = max(MIN_COLORS, cur_colors - 4)
        elif cur_width > MIN_PIXEL_WIDTH:
            cur_width = max(MIN_PIXEL_WIDTH, cur_width - 4)
        else:
            cur_colors = max(MIN_COLORS, cur_colors - 2)

    fallback_art = image_to_emoji_pixel_art(image_bytes)
    fallback_text = f"{caption}\n{fallback_art}" if caption else fallback_art
    return PixelArtCardResult(
        card=card,
        fallback_text=fallback_text,
        width=grid_w,
        height=grid_h,
        color_count=color_count,
        json_bytes=json_bytes,
    )
