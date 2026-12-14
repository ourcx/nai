"""将 QQ 机器人的结构化卡片/多行回复渲染为奶家手绘风 PNG 视觉卡片。

QQ 官方个人机器人通常没有自定义 Markdown / 交互卡片权限，纯文本信息密度高且观感扁平。
将卡片内容渲染为轻量 PNG（msg_type=7 富媒体），在 QQ 群聊与私聊中呈现近似飞书卡片的效果。
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

IMAGING_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
DISPLAY_FONT_PATH = IMAGING_ASSETS_DIR / "ZCOOLKuaiLe-Regular.ttf"
BODY_FONT_CANDIDATES: tuple[Path, ...] = (
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
    Path("/System/Library/Fonts/PingFang.ttc"),
    Path("/System/Library/Fonts/Hiragino Sans GB.ttc"),
    DISPLAY_FONT_PATH,
)

CARD_WIDTH = 760
MAX_CARD_HEIGHT = 2400
_NO_LINE_START = set("，。！？；：、,.!?;:」』）】》")
_KV_RE = re.compile(r"^([\u3400-\u9fffA-Za-z0-9· ]{1,12})[：:]\s*(.+)$")
_SCORE_RE = re.compile(r"(?<!\d)(\d{1,3})\s*(%|分|/100)(?!\d)")
_SECTION_NAMES = frozenset({
    "选择分类",
    "快捷入口",
    "常用指令",
    "最近留言",
    "奶名", "奶签", "识图", "表情", "游戏", "创作", "语音", "设置",
    "奶名与奶家人", "每日抽签与收藏", "识图与接奶", "群聊小游戏", "奶系创作", "群聊设置",
})
_TIP_PREFIXES = (
    "提示：", "试试", "输入 /", "输入/", "发送「", "想自定义", "想换一个", "留句话：", "打开方式：",
)


@dataclass(frozen=True)
class _CardTheme:
    tag: str
    avatar_file: str
    bg_top: tuple[int, int, int]
    bg_bottom: tuple[int, int, int]
    border: tuple[int, int, int]
    header_bg: tuple[int, int, int]
    pill_bg: tuple[int, int, int]
    pill_fg: tuple[int, int, int]
    panel_bg: tuple[int, int, int]
    panel_border: tuple[int, int, int]
    accent: tuple[int, int, int]
    title_fg: tuple[int, int, int]
    key_fg: tuple[int, int, int]
    body_fg: tuple[int, int, int]
    muted_fg: tuple[int, int, int]
    tip_bg: tuple[int, int, int]
    tip_fg: tuple[int, int, int]


_THEMES: dict[str, _CardTheme] = {
    "nailong": _CardTheme(
        tag="奶龙卡片",
        avatar_file="nailong-avatar.png",
        bg_top=(255, 248, 224),
        bg_bottom=(255, 238, 190),
        border=(244, 194, 78),
        header_bg=(255, 241, 194),
        pill_bg=(254, 197, 84),
        pill_fg=(74, 46, 12),
        panel_bg=(255, 250, 234),
        panel_border=(246, 217, 146),
        accent=(234, 158, 28),
        title_fg=(68, 42, 12),
        key_fg=(160, 92, 16),
        body_fg=(62, 48, 32),
        muted_fg=(138, 108, 66),
        tip_bg=(254, 236, 178),
        tip_fg=(108, 66, 14),
    ),
    "naiwa": _CardTheme(
        tag="奶蛙卡片",
        avatar_file="naiwa-avatar.png",
        bg_top=(238, 249, 230),
        bg_bottom=(218, 241, 206),
        border=(126, 194, 118),
        header_bg=(224, 244, 212),
        pill_bg=(130, 199, 118),
        pill_fg=(28, 66, 26),
        panel_bg=(244, 252, 239),
        panel_border=(186, 224, 176),
        accent=(84, 162, 78),
        title_fg=(32, 68, 30),
        key_fg=(48, 116, 46),
        body_fg=(44, 62, 44),
        muted_fg=(94, 126, 92),
        tip_bg=(214, 240, 200),
        tip_fg=(38, 86, 36),
    ),
    "bottle": _CardTheme(
        tag="奶家漂流瓶",
        avatar_file="nailong-avatar-3.png",
        bg_top=(234, 245, 255),
        bg_bottom=(212, 233, 252),
        border=(116, 176, 232),
        header_bg=(220, 239, 255),
        pill_bg=(102, 168, 230),
        pill_fg=(255, 255, 255),
        panel_bg=(243, 249, 255),
        panel_border=(182, 214, 244),
        accent=(68, 140, 212),
        title_fg=(28, 60, 102),
        key_fg=(42, 102, 168),
        body_fg=(42, 58, 78),
        muted_fg=(96, 122, 152),
        tip_bg=(208, 232, 252),
        tip_fg=(32, 78, 128),
    ),
    "pair": _CardTheme(
        tag="奶家CP",
        avatar_file="nailong-avatar-2.png",
        bg_top=(255, 239, 244),
        bg_bottom=(252, 224, 234),
        border=(236, 152, 178),
        header_bg=(255, 228, 238),
        pill_bg=(236, 126, 162),
        pill_fg=(255, 255, 255),
        panel_bg=(255, 246, 249),
        panel_border=(244, 196, 212),
        accent=(216, 86, 130),
        title_fg=(108, 34, 62),
        key_fg=(168, 56, 96),
        body_fg=(74, 44, 56),
        muted_fg=(142, 94, 112),
        tip_bg=(252, 218, 230),
        tip_fg=(128, 42, 74),
    ),
}


def _load_font(size: int, *, display: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates: Iterable[Path] = (
        (DISPLAY_FONT_PATH, *BODY_FONT_CANDIDATES) if display else BODY_FONT_CANDIDATES
    )
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _pick_theme(title: str, full_text: str) -> tuple[_CardTheme, str]:
    joined = f"{title}\n{full_text}"
    if "漂流瓶" in title or "瓶中信" in title:
        return _THEMES["bottle"], "漂流瓶"
    if any(k in title for k in ("配对", "CP", "缘分", "族谱")):
        return _THEMES["pair"], "奶家人"
    if "奶龙" in title and "奶蛙" not in title:
        return _THEMES["nailong"], _infer_pill(title, default="我是奶龙")
    if any(k in joined for k in ("奶蛙", "荷塘运", "荷叶")):
        return _THEMES["naiwa"], _infer_pill(title, default="我是奶蛙")
    # QQ 端默认奶蛙主题，仅显式奶龙标题使用暖黄奶龙主题。
    return _THEMES["naiwa"], _infer_pill(title, default="我是奶蛙")


def _infer_pill(title: str, *, default: str) -> str:
    for keyword, label in (
        ("今日奶运", "每日奶签"),
        ("奶签收藏册", "签面收藏"),
        ("奶签历史", "历史奶签"),
        ("奶签回看", "历史奶签"),
        ("奶蛙玩法", "奶蛙指南"),
        ("奶龙玩法", "玩法指南"),
        ("猜图", "盲盒猜图"),
        ("奶名", "奶名证书"),
        ("猎人榜", "排行榜"),
        ("含奶量", "群内统计"),
        ("盲盒", "奶家族盲盒"),
        ("热梗", "梗百科"),
        ("语录", "奶家语录"),
        ("表情", "表情库"),
        ("你是不是想用", "指令推荐"),
    ):
        if keyword in title:
            return label
    return default


def _extract_progress_ratio(value: str) -> float | None:
    """从「88 分」「95%」「80/100」等分值提取 0..1 进度条比例。"""
    match = _SCORE_RE.search(value)
    if not match:
        return None
    score = int(match.group(1))
    if not 0 <= score <= 100:
        return None
    return score / 100.0


def _paste_avatar_bytes(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    raw_bytes: bytes,
    x: int,
    y: int,
    size: int,
    border_color: tuple[int, int, int],
    inner_bg: tuple[int, int, int],
) -> bool:
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            im_rgba = im.convert("RGBA")
            side = min(im_rgba.size)
            left = (im_rgba.width - side) // 2
            top = (im_rgba.height - side) // 2
            av = im_rgba.crop((left, top, left + side, top + side)).resize(
                (size, size), Image.Resampling.LANCZOS
            )
    except Exception:
        return False
    bg = Image.new("RGBA", (size, size), inner_bg + (255,))
    bg.alpha_composite(av)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    b = 4
    draw.ellipse((x - b, y - b, x + size + b, y + size + b), fill=border_color)
    canvas.paste(bg.convert("RGB"), (x, y), mask)
    return True


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> int:
    if not text:
        return 0
    bbox = draw.textbbox((0, 0), text, font=font)
    return max(0, int(bbox[2] - bbox[0]))


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    max_width: int,
) -> list[str]:
    if not text:
        return []
    lines: list[str] = []
    for paragraph in text.splitlines():
        if not paragraph:
            continue
        current = ""
        for ch in paragraph:
            candidate = current + ch
            if _text_width(draw, candidate, font) <= max_width or not current:
                current = candidate
            else:
                if ch in _NO_LINE_START and len(current) > 1:
                    lines.append(current[:-1])
                    current = current[-1] + ch
                else:
                    lines.append(current)
                    current = ch
        if current:
            lines.append(current)
    return lines


def _parse_blocks(raw_lines: list[str]) -> tuple[str, str | None, list[tuple[str, object]]]:
    """把多行文案解析成 (标题, 副标题, 内容块列表)。"""
    title = raw_lines[0]
    rest = raw_lines[1:]
    subtitle: str | None = None
    if (
        rest
        and len(rest[0]) <= 28
        and not _KV_RE.match(rest[0])
        and rest[0] not in _SECTION_NAMES
        and not rest[0].startswith(_TIP_PREFIXES)
        and not rest[0].startswith("· ")
    ):
        subtitle = rest[0]
        rest = rest[1:]

    blocks: list[tuple[str, object]] = []
    kv_buffer: list[tuple[str, str]] = []
    tip_buffer: list[str] = []

    def flush_kv() -> None:
        if kv_buffer:
            blocks.append(("kv", list(kv_buffer)))
            kv_buffer.clear()

    for line in rest:
        if line in _SECTION_NAMES:
            flush_kv()
            blocks.append(("section", line))
            continue
        kv = _KV_RE.match(line)
        if kv:
            key, val = kv.group(1).strip(), kv.group(2).strip()
            if line.startswith(_TIP_PREFIXES):
                flush_kv()
                tip_buffer.append(line)
            else:
                kv_buffer.append((key, val))
            continue
        flush_kv()
        if line.startswith(_TIP_PREFIXES):
            tip_buffer.append(line)
        elif line.startswith(("· ", "- ", "• ")):
            blocks.append(("bullet", line[2:].strip()))
        else:
            blocks.append(("para", line))
    flush_kv()
    if tip_buffer:
        blocks.append(("tip", tip_buffer))
    return title, subtitle, blocks


def _paste_avatar(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    avatar_name: str,
    x: int,
    y: int,
    size: int,
    border_color: tuple[int, int, int],
    inner_bg: tuple[int, int, int],
) -> None:
    path = IMAGING_ASSETS_DIR / avatar_name
    if not path.is_file():
        path = IMAGING_ASSETS_DIR / "nailong-avatar.png"
    if not path.is_file():
        return
    with Image.open(path) as im:
        av = im.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
    bg = Image.new("RGBA", (size, size), inner_bg + (255,))
    bg.alpha_composite(av)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size, size), fill=255)
    b = 4
    draw.ellipse((x - b, y - b, x + size + b, y + size + b), fill=border_color)
    canvas.paste(bg.convert("RGB"), (x, y), mask)


def render_qq_card(
    text: str,
    *,
    avatars: Iterable[bytes] = (),
    footer: str = "我是奶蛙 · QQ奶家海报",
) -> bytes:
    """将结构化多行文本渲染为奶蛙海报风 PNG 视觉卡片（支持进度条与双头像展示带）。"""
    raw_lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not raw_lines:
        raise ValueError("Cannot render empty QQ card")

    avatar_list = [raw for raw in avatars if isinstance(raw, (bytes, bytearray)) and raw][:2]
    title, subtitle, blocks = _parse_blocks(raw_lines)
    theme, pill_label = _pick_theme(title, text)

    font_pill = _load_font(22, display=True)
    font_title = _load_font(38, display=True)
    font_sub = _load_font(24)
    font_sec = _load_font(28, display=True)
    font_key = _load_font(24, display=True)
    font_body = _load_font(24)
    font_tip = _load_font(22)
    font_footer = _load_font(18)

    pad_outer = 24
    card_x1, card_x2 = pad_outer, CARD_WIDTH - pad_outer
    inner_pad = 30
    content_x1 = card_x1 + inner_pad
    content_w = (card_x2 - card_x1) - inner_pad * 2

    # Dry-run measurement
    probe = Image.new("RGB", (CARD_WIDTH, 100), (255, 255, 255))
    pdraw = ImageDraw.Draw(probe)

    avatar_size = 86
    header_text_w = content_w - avatar_size - 24
    title_lines = _wrap_text(pdraw, title, font_title, header_text_w)[:2]
    sub_lines = _wrap_text(pdraw, subtitle, font_sub, header_text_w)[:2] if subtitle else []

    header_text_h = 34 + len(title_lines) * 46 + (len(sub_lines) * 32 + 6 if sub_lines else 0)
    header_h = max(avatar_size + 36, header_text_h + 36)

    # Pre-layout every block
    laid_out: list[tuple[str, object, int]] = []
    body_h = 22
    if avatar_list:
        showcase_h = 136
        laid_out.append(("avatars", avatar_list, showcase_h))
        body_h += showcase_h + 16
    for kind, data in blocks:
        if kind == "section":
            h = 46
            laid_out.append(("section", data, h))
            body_h += h + 10
        elif kind == "kv":
            rows = []
            panel_h = 20
            raw_pairs = list(data)  # type: ignore[arg-type]
            panel_kw = min(
                180,
                max(
                    (_text_width(pdraw, f"{k}：", font_key) + 14 for k, _ in raw_pairs),
                    default=80,
                ),
            )
            for key, val in raw_pairs:
                key_label = f"{key}："
                val_lines = _wrap_text(pdraw, val, font_body, content_w - 40 - panel_kw)
                ratio = _extract_progress_ratio(val)
                row_h = max(34, len(val_lines) * 34) + (18 if ratio is not None else 0)
                rows.append((key_label, panel_kw, val_lines, row_h, ratio))
                panel_h += row_h + 10
            panel_h += 10
            laid_out.append(("kv", rows, panel_h))
            body_h += panel_h + 16
        elif kind == "bullet":
            blines = _wrap_text(pdraw, str(data), font_body, content_w - 28)
            h = max(34, len(blines) * 34)
            laid_out.append(("bullet", blines, h))
            body_h += h + 8
        elif kind == "para":
            plines = _wrap_text(pdraw, str(data), font_body, content_w)
            h = max(34, len(plines) * 34)
            laid_out.append(("para", plines, h))
            body_h += h + 12
        elif kind == "tip":
            tlines: list[str] = []
            for t in data:  # type: ignore[union-attr]
                tlines.extend(_wrap_text(pdraw, t, font_tip, content_w - 36))
            h = len(tlines) * 30 + 24
            laid_out.append(("tip", tlines, h))
            body_h += h + 14

    footer_h = 34 if footer else 0
    card_h = header_h + body_h + footer_h + 18
    total_h = min(MAX_CARD_HEIGHT, pad_outer * 2 + card_h)

    # Render background gradient
    img = Image.new("RGB", (CARD_WIDTH, total_h), theme.bg_top)
    draw = ImageDraw.Draw(img)
    for y in range(total_h):
        t = y / max(1, total_h - 1)
        color = tuple(
            int(theme.bg_top[i] + (theme.bg_bottom[i] - theme.bg_top[i]) * t)
            for i in range(3)
        )
        draw.line([(0, y), (CARD_WIDTH, y)], fill=color)

    # Decorative background poster bubbles
    draw.ellipse((CARD_WIDTH - 140, -30, CARD_WIDTH + 30, 140), fill=theme.header_bg)
    draw.ellipse((-45, total_h - 120, 110, total_h + 35), fill=theme.header_bg)

    # Soft drop shadow + outer rounded poster card
    card_y1 = pad_outer
    card_y2 = total_h - pad_outer
    shadow_color = tuple(max(0, c - 20) for c in theme.bg_bottom)
    draw.rounded_rectangle(
        (card_x1 + 4, card_y1 + 6, card_x2 + 4, card_y2 + 6),
        radius=32,
        fill=shadow_color,
    )
    draw.rounded_rectangle(
        (card_x1, card_y1, card_x2, card_y2),
        radius=32,
        fill=(255, 254, 250),
        outline=theme.border,
        width=4,
    )

    # Top header band (rounded top corners) + poster top accent bar
    header_y2 = card_y1 + header_h
    draw.rounded_rectangle(
        (card_x1 + 3, card_y1 + 3, card_x2 - 3, header_y2),
        radius=28,
        fill=theme.header_bg,
    )
    draw.rectangle(
        (card_x1 + 3, header_y2 - 22, card_x2 - 3, header_y2),
        fill=theme.header_bg,
    )
    draw.line(
        [(card_x1 + 3, header_y2), (card_x2 - 3, header_y2)],
        fill=theme.panel_border,
        width=2,
    )
    # Decorative corner dots
    for idx in range(3):
        dot_x = card_x2 - 34 - idx * 18
        dot_y = card_y1 + 24
        draw.ellipse((dot_x, dot_y, dot_x + 9, dot_y + 9), fill=theme.pill_bg)

    # Avatar on left of header
    av_x = content_x1
    av_y = card_y1 + (header_h - avatar_size) // 2
    _paste_avatar(
        img, draw, theme.avatar_file, av_x, av_y, avatar_size, theme.border, theme.panel_bg
    )

    # Pill + Title + Subtitle
    tx = av_x + avatar_size + 22
    ty = card_y1 + 18
    pw = _text_width(draw, pill_label, font_pill) + 26
    draw.rounded_rectangle((tx, ty, tx + pw, ty + 32), radius=16, fill=theme.pill_bg)
    draw.text((tx + 13, ty + 4), pill_label, font=font_pill, fill=theme.pill_fg)
    ty += 40
    for line in title_lines:
        draw.text((tx, ty), line, font=font_title, fill=theme.title_fg)
        ty += 46
    for line in sub_lines:
        draw.text((tx, ty), line, font=font_sub, fill=theme.muted_fg)
        ty += 32

    # Body blocks
    cy = header_y2 + 22
    max_y = card_y2 - (footer_h + 20)
    for kind, data, h in laid_out:
        if cy + h > max_y and kind != "tip":
            break
        if kind == "avatars":
            draw.rounded_rectangle(
                (content_x1, cy, content_x1 + content_w, cy + h),
                radius=20,
                fill=theme.panel_bg,
                outline=theme.panel_border,
                width=2,
            )
            av_bytes_list: list[bytes] = list(data)  # type: ignore[arg-type]
            big_sz = 104
            av_top = cy + (h - big_sz) // 2
            cx_mid = content_x1 + content_w // 2
            if len(av_bytes_list) == 2:
                _paste_avatar_bytes(
                    img, draw, av_bytes_list[0], cx_mid - 156, av_top, big_sz,
                    theme.border, (255, 255, 255),
                )
                _paste_avatar_bytes(
                    img, draw, av_bytes_list[1], cx_mid + 52, av_top, big_sz,
                    theme.border, (255, 255, 255),
                )
                # Center CP connector badge
                draw.rounded_rectangle(
                    (cx_mid - 26, cy + h // 2 - 20, cx_mid + 26, cy + h // 2 + 20),
                    radius=18,
                    fill=theme.pill_bg,
                )
                badge_w = _text_width(draw, "CP", font_pill)
                draw.text(
                    (cx_mid - badge_w // 2, cy + h // 2 - 13),
                    "CP",
                    font=font_pill,
                    fill=theme.pill_fg,
                )
            else:
                _paste_avatar_bytes(
                    img, draw, av_bytes_list[0], cx_mid - big_sz // 2, av_top, big_sz,
                    theme.border, (255, 255, 255),
                )
            cy += h + 16
        elif kind == "section":
            draw.rounded_rectangle(
                (content_x1, cy + 7, content_x1 + 8, cy + 33),
                radius=4,
                fill=theme.accent,
            )
            draw.text((content_x1 + 18, cy + 4), str(data), font=font_sec, fill=theme.title_fg)
            cy += h + 10
        elif kind == "kv":
            draw.rounded_rectangle(
                (content_x1, cy, content_x1 + content_w, cy + h),
                radius=18,
                fill=theme.panel_bg,
                outline=theme.panel_border,
                width=2,
            )
            ry = cy + 16
            for idx, (key_label, kw, val_lines, row_h, ratio) in enumerate(data):  # type: ignore[arg-type]
                if idx > 0:
                    draw.line(
                        [(content_x1 + 18, ry - 5), (content_x1 + content_w - 18, ry - 5)],
                        fill=theme.panel_border,
                        width=1,
                    )
                draw.text((content_x1 + 20, ry), key_label, font=font_key, fill=theme.key_fg)
                vy = ry
                for vline in val_lines:
                    draw.text((content_x1 + 20 + kw, vy), vline, font=font_body, fill=theme.body_fg)
                    vy += 34
                if ratio is not None:
                    bar_x1 = content_x1 + 20 + kw
                    bar_x2 = content_x1 + content_w - 22
                    bar_y = vy + 2
                    bar_h = 10
                    if bar_x2 > bar_x1 + 40:
                        draw.rounded_rectangle(
                            (bar_x1, bar_y, bar_x2, bar_y + bar_h),
                            radius=5,
                            fill=theme.panel_border,
                        )
                        fill_w = max(10, int((bar_x2 - bar_x1) * ratio))
                        draw.rounded_rectangle(
                            (bar_x1, bar_y, min(bar_x2, bar_x1 + fill_w), bar_y + bar_h),
                            radius=5,
                            fill=theme.accent,
                        )
                ry += row_h + 10
            cy += h + 16
        elif kind == "bullet":
            draw.ellipse((content_x1 + 6, cy + 12, content_x1 + 15, cy + 21), fill=theme.accent)
            by = cy
            for bline in data:  # type: ignore[union-attr]
                draw.text((content_x1 + 26, by), bline, font=font_body, fill=theme.body_fg)
                by += 34
            cy += h + 8
        elif kind == "para":
            py = cy
            for pline in data:  # type: ignore[union-attr]
                draw.text((content_x1, py), pline, font=font_body, fill=theme.body_fg)
                py += 34
            cy += h + 12
        elif kind == "tip":
            ty_box = min(cy, max_y - h)
            draw.rounded_rectangle(
                (content_x1, ty_box, content_x1 + content_w, ty_box + h),
                radius=16,
                fill=theme.tip_bg,
            )
            ty_text = ty_box + 12
            for tline in data:  # type: ignore[union-attr]
                draw.text((content_x1 + 18, ty_text), tline, font=font_tip, fill=theme.tip_fg)
                ty_text += 30
            cy = ty_box + h + 14

    if footer:
        fw = _text_width(draw, footer, font_footer)
        draw.text(
            (card_x2 - inner_pad - fw, card_y2 - 34),
            footer,
            font=font_footer,
            fill=theme.muted_fg,
        )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
