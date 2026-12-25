"""奶家族新玩法视觉渲染器：剪影猜猜看、108 位图鉴收集墙、大乱斗 VS 卡、群聊入典海报。"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from ..domain.milk_family import FAMILY_CHARACTERS, family_character_rarity

IMAGING_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
DEFAULT_MILK_FAMILY_DIR = Path(__file__).resolve().parents[1] / "assets" / "milk-family"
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


@lru_cache(maxsize=32)
def _load_font(size: int, *, display: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (DISPLAY_FONT_PATH, *BODY_FONT_CANDIDATES) if display else BODY_FONT_CANDIDATES
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    return ImageFont.load_default()


def _extract_foreground_mask(image: Image.Image) -> Image.Image:
    """基于四角局部背景色提取奶家族角色前景遮罩，兼容不同底色微差。"""
    rgb = image.convert("RGB")
    arr = np.asarray(rgb, dtype=np.int16)
    h, w, _ = arr.shape
    patch = max(4, min(12, h // 20, w // 20))
    corners = np.concatenate(
        [
            arr[:patch, :patch].reshape(-1, 3),
            arr[:patch, -patch:].reshape(-1, 3),
            arr[-patch:, :patch].reshape(-1, 3),
            arr[-patch:, -patch:].reshape(-1, 3),
        ],
        axis=0,
    )
    bg = np.median(corners, axis=0)
    diff = np.abs(arr - bg).max(axis=2)
    # 平滑软边缘，避免剪影锯齿。
    alpha = np.clip((diff - 10) * (255.0 / 18.0), 0, 255).astype(np.uint8)
    mask = Image.fromarray(alpha, mode="L")
    return mask.filter(ImageFilter.MedianFilter(size=3))


def _make_silhouette_rgba(
    image: Image.Image,
    *,
    fill: tuple[int, int, int] = (58, 42, 28),
    box_size: int = 380,
) -> Image.Image:
    mask = _extract_foreground_mask(image)
    bbox = mask.getbbox()
    if bbox is not None:
        mask = mask.crop(bbox)
    fitted = ImageOps.contain(mask, (box_size, box_size), Image.Resampling.LANCZOS)
    solid = Image.new("RGBA", fitted.size, (*fill, 255))
    solid.putalpha(fitted)
    return solid


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    *,
    max_lines: int = 12,
) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for ch in paragraph:
            trial = current + ch
            if draw.textlength(trial, font=font) <= max_width or not current:
                current = trial
            else:
                lines.append(current)
                current = ch
                if len(lines) >= max_lines:
                    break
        if current and len(lines) < max_lines:
            lines.append(current)
        if len(lines) >= max_lines:
            break
    if len(lines) == max_lines and text and not text.endswith(lines[-1]):
        lines[-1] = lines[-1][:-1] + "…"
    return lines or [""]


def render_silhouette_puzzle(
    character_png: Path,
    *,
    hint_series: str = "",
    hint_rarity: str = "",
    round_no: int | None = None,
) -> bytes:
    """将奶家族立绘转为纯黑剪影谜题卡片 PNG。"""
    width, height = 640, 720
    canvas = Image.new("RGB", (width, height), (255, 246, 222))
    draw = ImageDraw.Draw(canvas)

    # 外框与卡片主体
    draw.rounded_rectangle(
        (20, 20, width - 20, height - 20),
        radius=28,
        fill=(255, 252, 244),
        outline=(238, 184, 72),
        width=4,
    )
    # 顶部标题条
    draw.rounded_rectangle((44, 42, width - 44, 114), radius=18, fill=(254, 226, 148))
    title_font = _load_font(34, display=True)
    sub_font = _load_font(20)
    title = f"奶家族剪影猜猜看 #{round_no}" if round_no else "奶家族剪影猜猜看"
    tw = draw.textlength(title, font=title_font)
    draw.text(((width - tw) / 2, 58), title, fill=(78, 46, 14), font=title_font)

    # 中央聚光圆形舞台
    cx, cy, radius = width // 2, 378, 214
    draw.ellipse(
        (cx - radius, cy - radius, cx + radius, cy + radius),
        fill=(255, 242, 202),
        outline=(244, 204, 112),
        width=3,
    )
    with Image.open(character_png) as src:
        sil = _make_silhouette_rgba(src, fill=(56, 40, 26), box_size=345)
    canvas.paste(sil, (cx - sil.width // 2, cy - sil.height // 2), sil)

    # 四角神秘问号点缀
    q_font = _load_font(44, display=True)
    for qx, qy in ((68, 146), (width - 102, 146), (68, 540), (width - 102, 540)):
        draw.text((qx, qy), "?", fill=(238, 188, 92), font=q_font)

    # 底部提示条（过滤星号等 Linux 中文字体缺失符号，避免出现方块乱码）
    clean_rarity = hint_rarity.replace("★", "").replace("☆", "").strip()
    if clean_rarity and not clean_rarity.endswith("款"):
        clean_rarity = f"{clean_rarity}款"
    hints = [part for part in (hint_series, clean_rarity) if part]
    hint_text = (
        f"线索：{' · '.join(hints)}  |  卡片输入框抢答"
        if hints
        else "猜猜这是哪位奶家族？在卡片输入框抢答！"
    )
    hw = draw.textlength(hint_text, font=sub_font)
    draw.text(((width - hw) / 2, height - 80), hint_text, fill=(132, 92, 42), font=sub_font)

    out = io.BytesIO()
    canvas.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_family_album_wall(
    unlocked: dict[str, int],
    *,
    owner_name: str,
    asset_dir: Path = DEFAULT_MILK_FAMILY_DIR,
) -> bytes:
    """渲染个人 108 位奶家族图鉴收集墙：已解锁亮色展示，未解锁显示剪影。"""
    cols = 9
    total = len(FAMILY_CHARACTERS)
    rows = (total + cols - 1) // cols
    tile = 132
    label_h = 28
    gap = 10
    margin = 28
    header_h = 112
    card_w = tile
    card_h = tile + label_h
    width = margin * 2 + cols * card_w + (cols - 1) * gap
    height = margin * 2 + header_h + rows * card_h + (rows - 1) * gap

    canvas = Image.new("RGB", (width, height), (255, 249, 236))
    draw = ImageDraw.Draw(canvas)

    title_font = _load_font(34, display=True)
    sub_font = _load_font(20)
    name_font = _load_font(16)
    badge_font = _load_font(13)

    unlocked_count = sum(1 for c in FAMILY_CHARACTERS if unlocked.get(c, 0) > 0)
    pct = int(round(unlocked_count * 100 / total)) if total else 0

    draw.text(
        (margin, margin),
        f"{owner_name} 的奶家族图鉴",
        fill=(72, 44, 14),
        font=title_font,
    )
    draw.text(
        (margin, margin + 46),
        f"已解锁 {unlocked_count} / {total} 位（{pct}%） · 亮色为已收集，剪影待解锁",
        fill=(136, 98, 52),
        font=sub_font,
    )
    # 顶部进度条
    bar_x0, bar_y0 = margin, margin + 80
    bar_x1, bar_y1 = width - margin, margin + 96
    draw.rounded_rectangle((bar_x0, bar_y0, bar_x1, bar_y1), radius=8, fill=(242, 228, 198))
    if unlocked_count > 0:
        fill_w = max(16, int((bar_x1 - bar_x0) * (unlocked_count / total)))
        draw.rounded_rectangle(
            (bar_x0, bar_y0, bar_x0 + fill_w, bar_y1),
            radius=8,
            fill=(242, 168, 48),
        )

    for idx, character in enumerate(FAMILY_CHARACTERS):
        r, c = divmod(idx, cols)
        x = margin + c * (card_w + gap)
        y = margin + header_h + r * (card_h + gap)
        count = unlocked.get(character, 0)
        rarity_code, _ = family_character_rarity(character)
        if count > 0:
            if rarity_code == "easter_egg":
                border = (212, 68, 52)
                bg_fill = (255, 249, 234)
            elif rarity_code == "hidden":
                border = (232, 146, 36)
                bg_fill = (255, 253, 248)
            else:
                border = (238, 212, 158)
                bg_fill = (255, 253, 248)
        else:
            border = (224, 152, 92) if rarity_code == "easter_egg" else (228, 218, 200)
            bg_fill = (252, 242, 224) if rarity_code == "easter_egg" else (246, 239, 224)
        draw.rounded_rectangle(
            (x, y, x + card_w, y + card_h),
            radius=12,
            fill=bg_fill,
            outline=border,
            width=2,
        )
        img_path = asset_dir / f"{character}.png"
        if img_path.is_file():
            with Image.open(img_path) as src:
                if count > 0:
                    thumb = ImageOps.contain(
                        src.convert("RGB"),
                        (tile - 14, tile - 14),
                        Image.Resampling.LANCZOS,
                    )
                    canvas.paste(
                        thumb,
                        (x + (tile - thumb.width) // 2, y + (tile - thumb.height) // 2),
                    )
                else:
                    sil = _make_silhouette_rgba(
                        src,
                        fill=(146, 132, 114),
                        box_size=tile - 20,
                    )
                    canvas.paste(
                        sil,
                        (x + (tile - sil.width) // 2, y + (tile - sil.height) // 2),
                        sil,
                    )
        if count > 0:
            badge_text = f"彩蛋×{count}" if rarity_code == "easter_egg" else f"×{count}"
            bw = int(draw.textlength(badge_text, font=badge_font)) + 10
            bx0, by0 = x + card_w - bw - 6, y + 6
            if rarity_code == "easter_egg":
                badge_bg = (212, 68, 52)
            elif rarity_code == "hidden":
                badge_bg = (224, 116, 44)
            else:
                badge_bg = (240, 174, 62)
            draw.rounded_rectangle((bx0, by0, bx0 + bw, by0 + 18), radius=6, fill=badge_bg)
            draw.text((bx0 + 5, by0 + 1), badge_text, fill=(255, 255, 255), font=badge_font)
        elif rarity_code == "easter_egg":
            badge_text = "彩蛋"
            bw = int(draw.textlength(badge_text, font=badge_font)) + 10
            bx0, by0 = x + card_w - bw - 6, y + 6
            draw.rounded_rectangle((bx0, by0, bx0 + bw, by0 + 18), radius=6, fill=(214, 128, 56))
            draw.text((bx0 + 5, by0 + 1), badge_text, fill=(255, 255, 255), font=badge_font)

        label = character if count > 0 else "???"
        lw = draw.textlength(label, font=name_font)
        draw.text(
            (x + (card_w - lw) / 2, y + tile + 4),
            label,
            fill=(68, 44, 18) if count > 0 else (154, 138, 118),
            font=name_font,
        )

    out = io.BytesIO()
    canvas.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_brawl_vs_banner(
    *,
    left_character: str,
    left_name: str,
    right_character: str,
    right_name: str,
    winner_side: str,
    asset_dir: Path = DEFAULT_MILK_FAMILY_DIR,
) -> bytes:
    """渲染奶家族大乱斗双角色 VS 对战图。"""
    width, height = 880, 380
    canvas = Image.new("RGB", (width, height), (255, 248, 232))
    draw = ImageDraw.Draw(canvas)

    # 左右双阵营底板
    draw.rounded_rectangle(
        (20, 20, width // 2 - 26, height - 20),
        radius=24,
        fill=(255, 241, 204),
        outline=(240, 176, 56),
        width=4 if winner_side == "left" else 2,
    )
    draw.rounded_rectangle(
        (width // 2 + 26, 20, width - 20, height - 20),
        radius=24,
        fill=(232, 248, 224),
        outline=(118, 188, 108),
        width=4 if winner_side == "right" else 2,
    )

    name_font = _load_font(24)
    char_font = _load_font(28, display=True)
    win_font = _load_font(20)
    vs_font = _load_font(46, display=True)

    sides = [
        ("left", left_character, left_name, 20 + (width // 2 - 46) // 2),
        ("right", right_character, right_name, width // 2 + 26 + (width // 2 - 46) // 2),
    ]
    for side, character, owner, cx in sides:
        img_path = asset_dir / f"{character}.png"
        if img_path.is_file():
            with Image.open(img_path) as src:
                mask = _extract_foreground_mask(src)
                bbox = mask.getbbox()
                cropped = src.convert("RGBA")
                cropped.putalpha(mask)
                if bbox is not None:
                    cropped = cropped.crop(bbox)
                fitted = ImageOps.contain(cropped, (196, 196), Image.Resampling.LANCZOS)
                canvas.paste(fitted, (cx - fitted.width // 2, 178 - fitted.height // 2), fitted)
        if side == winner_side:
            badge = "WIN 胜者"
            bw = int(draw.textlength(badge, font=win_font)) + 26
            draw.rounded_rectangle(
                (cx - bw // 2, 28, cx + bw // 2, 60),
                radius=14,
                fill=(238, 128, 36),
            )
            draw.text((cx - bw // 2 + 13, 33), badge, fill=(255, 255, 255), font=win_font)

        cw = draw.textlength(character, font=char_font)
        draw.text((cx - cw / 2, 282), character, fill=(68, 42, 16), font=char_font)
        short_owner = owner[:12] + ("…" if len(owner) > 12 else "")
        ow = draw.textlength(short_owner, font=name_font)
        draw.text((cx - ow / 2, 320), short_owner, fill=(122, 92, 54), font=name_font)

    # 中央 VS 徽章
    vcx, vcy, vr = width // 2, height // 2, 46
    draw.ellipse(
        (vcx - vr, vcy - vr, vcx + vr, vcy + vr),
        fill=(236, 94, 48),
        outline=(255, 248, 232),
        width=6,
    )
    vw = draw.textlength("VS", font=vs_font)
    draw.text((vcx - vw / 2, vcy - 25), "VS", fill=(255, 255, 255), font=vs_font)

    out = io.BytesIO()
    canvas.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_hall_of_fame_poster(
    *,
    quote_text: str,
    author_name: str,
    author_milk_name: str,
    roast_text: str,
    day: str,
    entry_no: int,
    avatar_bytes: bytes | None = None,
    mascot_path: Path | None = None,
) -> bytes:
    """渲染群聊「入典」名场面复古奶家海报 PNG。"""
    width = 820
    margin = 40
    inner_w = width - margin * 2

    quote_font = _load_font(34)
    roast_font = _load_font(22)
    pill_font = _load_font(22)
    author_font = _load_font(26)
    sub_font = _load_font(19)
    mark_font = _load_font(86, display=True)

    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    quote_lines = _wrap_text(probe, quote_text.strip(), quote_font, inner_w - 84, max_lines=8)
    roast_lines = _wrap_text(probe, roast_text.strip(), roast_font, inner_w - 130, max_lines=3)

    quote_block_h = max(120, len(quote_lines) * 48 + 56)
    roast_block_h = max(84, len(roast_lines) * 32 + 34)
    height = 128 + quote_block_h + 104 + roast_block_h + 52

    canvas = Image.new("RGB", (width, height), (255, 247, 228))
    draw = ImageDraw.Draw(canvas)

    # 双层海报边框
    draw.rounded_rectangle(
        (18, 18, width - 18, height - 18),
        radius=28,
        fill=(255, 252, 244),
        outline=(236, 182, 74),
        width=4,
    )
    draw.rounded_rectangle(
        (30, 30, width - 30, height - 30),
        radius=20,
        outline=(246, 222, 168),
        width=2,
    )

    # 顶部编号徽章 + 日期
    pill_text = f"奶家典中典 · 第 #{entry_no} 号名场面"
    pw = int(draw.textlength(pill_text, font=pill_font)) + 34
    draw.rounded_rectangle((margin + 12, 48, margin + 12 + pw, 88), radius=18, fill=(246, 182, 54))
    draw.text((margin + 29, 55), pill_text, fill=(68, 40, 12), font=pill_font)
    dw = draw.textlength(day, font=sub_font)
    draw.text((width - margin - 14 - dw, 58), day, fill=(148, 114, 72), font=sub_font)

    # 金句卡片正文区
    q_top = 112
    draw.rounded_rectangle(
        (margin + 8, q_top, width - margin - 8, q_top + quote_block_h),
        radius=20,
        fill=(255, 246, 220),
        outline=(244, 212, 138),
        width=2,
    )
    draw.text((margin + 18, q_top + 6), "“", fill=(238, 178, 66), font=mark_font)
    ty = q_top + 38
    for line in quote_lines:
        draw.text((margin + 72, ty), line, fill=(58, 38, 18), font=quote_font)
        ty += 48

    # 右下角倾斜红色「已入典」印章
    stamp = Image.new("RGBA", (150, 150), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stamp)
    sd.ellipse((10, 10, 140, 140), outline=(214, 62, 48, 215), width=6)
    sd.ellipse((20, 20, 130, 130), outline=(214, 62, 48, 180), width=2)
    stamp_font = _load_font(30, display=True)
    st_w = sd.textlength("已入典", font=stamp_font)
    sd.text(((150 - st_w) / 2, 54), "已入典", fill=(214, 62, 48, 225), font=stamp_font)
    stamp = stamp.rotate(14, resample=Image.Resampling.BICUBIC, expand=True)
    sx = width - margin - stamp.width + 10
    sy = q_top + quote_block_h - stamp.height // 2 - 12
    canvas.paste(stamp, (sx, sy), stamp)

    # 当事人头像 + 署名
    auth_y = q_top + quote_block_h + 22
    av_size = 64
    avatar_img: Image.Image | None = None
    if avatar_bytes:
        try:
            with Image.open(io.BytesIO(avatar_bytes)) as raw_av:
                avatar_img = ImageOps.fit(
                    raw_av.convert("RGB"),
                    (av_size, av_size),
                    Image.Resampling.LANCZOS,
                )
        except OSError:
            avatar_img = None
    if avatar_img is None:
        fallback_path = mascot_path or (IMAGING_ASSETS_DIR / "nailong-avatar.png")
        if fallback_path.is_file():
            with Image.open(fallback_path) as raw_av:
                avatar_img = ImageOps.fit(
                    raw_av.convert("RGB"),
                    (av_size, av_size),
                    Image.Resampling.LANCZOS,
                )
    if avatar_img is not None:
        circle_mask = Image.new("L", (av_size, av_size), 0)
        ImageDraw.Draw(circle_mask).ellipse((0, 0, av_size - 1, av_size - 1), fill=255)
        draw.ellipse(
            (margin + 10, auth_y - 3, margin + 16 + av_size, auth_y + av_size + 3),
            fill=(242, 182, 62),
        )
        canvas.paste(avatar_img, (margin + 13, auth_y), circle_mask)

    display_title = author_milk_name or author_name or "神秘奶友"
    sub_label = (
        f"原昵称：{author_name}"
        if author_milk_name and author_name and author_milk_name != author_name
        else "本群永久认证名场面"
    )
    draw.text((margin + 92, auth_y + 4), f"—— {display_title}", fill=(72, 44, 16), font=author_font)
    draw.text((margin + 96, auth_y + 38), sub_label, fill=(144, 108, 66), font=sub_font)

    # 底部奶龙/奶蛙锐评区
    roast_y = auth_y + 82
    draw.rounded_rectangle(
        (margin + 8, roast_y, width - margin - 8, roast_y + roast_block_h),
        radius=16,
        fill=(248, 240, 218),
        outline=(232, 206, 152),
        width=2,
    )
    mascot_file = IMAGING_ASSETS_DIR / (
        "naiwa-avatar.png" if roast_text.startswith("奶蛙") else "nailong-avatar.png"
    )
    if mascot_file.is_file():
        with Image.open(mascot_file) as m_img:
            m_thumb = ImageOps.contain(m_img.convert("RGBA"), (58, 58), Image.Resampling.LANCZOS)
            canvas.paste(
                m_thumb,
                (margin + 22, roast_y + (roast_block_h - m_thumb.height) // 2),
                m_thumb,
            )
    ry = roast_y + 18
    for line in roast_lines:
        draw.text((margin + 94, ry), line, fill=(92, 62, 28), font=roast_font)
        ry += 32

    out = io.BytesIO()
    canvas.save(out, format="PNG", optimize=True)
    return out.getvalue()
