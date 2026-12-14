"""一图流竖版年度报告纪念分享海报（2024 旷野风格，一屏清爽晒图版）。"""

from __future__ import annotations

import io
import math
from pathlib import Path
import random
import threading
import time
from typing import Iterable

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..domain.annual_report import GroupAnnualReport, HighlightAsset, PersonalAnnualReport

POSTER_WIDTH = 900
_RENDER_LOCK = threading.Lock()
_POSTER_CACHE: dict[tuple[object, ...], tuple[float, bytes]] = {}
_POSTER_CACHE_TTL_SECONDS = 300.0
_POSTER_CACHE_MAX_ITEMS = 48
IMAGING_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
DISPLAY_FONT_PATH = IMAGING_ASSETS_DIR / "ZCOOLKuaiLe-Regular.ttf"
BODY_FONT_CANDIDATES: tuple[Path, ...] = (
    Path("/System/Library/Fonts/PingFang.ttc"),
    Path("/System/Library/Fonts/Hiragino Sans GB.ttc"),
    Path("/System/Library/Fonts/STHeiti Medium.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
    DISPLAY_FONT_PATH,
)

_NO_LINE_START = set("，。！？；：、,.!?;:」』）】》")


def _load_font(
    size: int, *, display: bool = False
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates: Iterable[Path] = (
        (DISPLAY_FONT_PATH, *BODY_FONT_CANDIDATES)
        if display
        else BODY_FONT_CANDIDATES
    )
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> int:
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
            lines.append("")
            continue
        current = ""
        for ch in paragraph:
            candidate = current + ch
            if _text_width(draw, candidate, font) <= max_width or not current:
                current = candidate
            elif ch in _NO_LINE_START and len(current) >= 2:
                lines.append(current[:-1])
                current = current[-1] + ch
            else:
                lines.append(current)
                current = ch
        if current:
            lines.append(current)
    return lines


def _draw_gradient(
    canvas: Image.Image,
    stops: list[tuple[float, tuple[int, int, int]]],
) -> None:
    width, height = canvas.size
    draw = ImageDraw.Draw(canvas)
    for y in range(height):
        t = y / max(1, height - 1)
        color = stops[-1][1]
        for idx in range(len(stops) - 1):
            t0, c0 = stops[idx]
            t1, c1 = stops[idx + 1]
            if t0 <= t <= t1:
                local = (t - t0) / max(1e-6, t1 - t0)
                color = (
                    int(c0[0] + (c1[0] - c0[0]) * local),
                    int(c0[1] + (c1[1] - c0[1]) * local),
                    int(c0[2] + (c1[2] - c0[2]) * local),
                )
                break
        draw.line([(0, y), (width, y)], fill=color)


def _load_transparent_mascot(filename: str, size: int) -> Image.Image | None:
    path = IMAGING_ASSETS_DIR / filename
    if not path.is_file():
        return None
    try:
        with Image.open(path) as img:
            rgba = img.convert("RGBA")
            rgba.thumbnail((size, size), Image.Resampling.LANCZOS)
            return rgba
    except Exception:
        return None


def _load_square_thumb(path: Path | None, size: int) -> Image.Image | None:
    if path is None or not path.is_file():
        return None
    try:
        with Image.open(path) as img:
            img.seek(0)
            rgba = img.convert("RGBA")
            fitted = ImageOps.fit(rgba, (size, size), method=Image.Resampling.LANCZOS)
            mask = Image.new("L", (size, size), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, size, size), radius=18, fill=255)
            out = Image.new("RGBA", (size, size), (255, 255, 255, 0))
            out.paste(fitted, (0, 0), mask)
            return out
    except Exception:
        return None


def _draw_wilderness_header(
    canvas: Image.Image,
    *,
    year: int,
    kicker: str,
    hero_name: str,
    title: str,
    subtitle: str,
    tags: tuple[str, ...],
    is_naiwa: bool,
) -> int:
    hero_h = 430
    overlay = Image.new("RGBA", (POSTER_WIDTH, hero_h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    # 太阳柔光
    for r, a in ((170, 22), (118, 38), (72, 62)):
        odraw.ellipse((745 - r, 58 - r, 745 + r, 58 + r), fill=(255, 248, 205, a))

    # 轻柔蒲公英微粒
    rng = random.Random(year + len(hero_name))
    for _ in range(20):
        px = rng.randint(40, POSTER_WIDTH - 40)
        py = rng.randint(30, hero_h - 110)
        pr = rng.randint(2, 4)
        odraw.ellipse((px - pr, py - pr, px + pr, py + pr), fill=(255, 255, 255, rng.randint(90, 175)))

    # 三层起伏青草山丘
    hill_layers = (
        (316, 26, 0.009, 0.4, (124, 218, 146, 205)),
        (350, 20, 0.011, 2.2, (78, 196, 112, 230)),
        (382, 15, 0.013, 4.1, (48, 168, 86, 255)),
    )
    for base_y, amp, freq, phase, color in hill_layers:
        pts: list[tuple[int, int]] = [(0, hero_h)]
        for x in range(0, POSTER_WIDTH + 12, 12):
            pts.append((x, int(base_y + math.sin(x * freq + phase) * amp)))
        pts.append((POSTER_WIDTH, hero_h))
        odraw.polygon(pts, fill=color)
    canvas.alpha_composite(overlay, (0, 0))

    # 透明底小人站在草坡上
    mascot_file = "naiwa-avatar.png" if is_naiwa else "nailong-avatar.png"
    mascot = _load_transparent_mascot(mascot_file, 206)
    if mascot is not None:
        mx = POSTER_WIDTH - mascot.width - 46
        my = hero_h - mascot.height - 24
        shadow = Image.new("RGBA", (POSTER_WIDTH, hero_h), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).ellipse(
            (mx + 26, my + mascot.height - 14, mx + mascot.width - 26, my + mascot.height + 10),
            fill=(18, 72, 36, 65),
        )
        canvas.alpha_composite(shadow, (0, 0))
        canvas.alpha_composite(mascot, (mx, my))

    draw = ImageDraw.Draw(canvas)
    font_kicker = _load_font(21)
    font_slogan = _load_font(34, display=True)
    font_name = _load_font(44, display=True)
    font_title = _load_font(38, display=True)
    font_sub = _load_font(22)
    font_tag = _load_font(20)

    draw.text((52, 42), f"{year} · {kicker}", font=font_kicker, fill=(22, 68, 52))
    draw.text((52, 78), "人生是旷野，奶家也是", font=font_slogan, fill=(255, 255, 255))
    draw.text((52, 134), hero_name[:14], font=font_name, fill=(18, 46, 38))
    draw.text((52, 196), f"「{title}」", font=font_title, fill=(214, 58, 36))

    sy = 252
    for line in _wrap_text(draw, subtitle, font_sub, 550)[:2]:
        draw.text((52, sy), line, font=font_sub, fill=(32, 66, 52))
        sy += 30

    if tags:
        tx = 52
        ty = max(320, sy + 12)
        tag_overlay = Image.new("RGBA", (POSTER_WIDTH, hero_h), (0, 0, 0, 0))
        tdraw = ImageDraw.Draw(tag_overlay)
        placed: list[tuple[int, int, str]] = []
        for tag in tags[:3]:
            tw = _text_width(draw, tag, font_tag)
            pw = tw + 26
            if tx + pw > 620:
                break
            tdraw.rounded_rectangle((tx, ty, tx + pw, ty + 34), radius=17, fill=(255, 255, 255, 215))
            placed.append((tx + 13, ty + 5, tag))
            tx += pw + 10
        canvas.alpha_composite(tag_overlay, (0, 0))
        for px, py, tag in placed:
            draw.text((px, py), tag, font=font_tag, fill=(22, 74, 48))

    return hero_h


def _draw_three_metrics(
    draw: ImageDraw.ImageDraw,
    *,
    y: int,
    metrics: tuple[tuple[str, str, str], ...],
    accent: tuple[int, int, int],
) -> int:
    """无白框、极简三列大数字 + 细竖线分隔。"""
    pad = 52
    col_w = (POSTER_WIDTH - pad * 2) // 3
    font_num = _load_font(48, display=True)
    font_lbl = _load_font(21)
    font_sub = _load_font(19)

    for idx, (val, label, sub) in enumerate(metrics):
        cx = pad + idx * col_w
        if idx > 0:
            draw.line([(cx - 12, y + 12), (cx - 12, y + 116)], fill=(214, 206, 192), width=2)
        draw.text((cx + 8, y + 6), val, font=font_num, fill=accent)
        draw.text((cx + 8, y + 66), label, font=font_lbl, fill=(38, 42, 48))
        draw.text((cx + 8, y + 96), sub, font=font_sub, fill=(112, 110, 106))

    draw.line([(pad, y + 144), (POSTER_WIDTH - pad, y + 144)], fill=(218, 210, 196), width=2)
    return y + 172


def _draw_red_stamp(
    canvas: Image.Image,
    *,
    cx: int,
    cy: int,
    top_text: str = "奶家",
    bottom_text: str = "认证",
) -> None:
    stamp = Image.new("RGBA", (112, 112), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(stamp)
    red = (214, 56, 44, 215)
    sdraw.ellipse((6, 6, 106, 106), outline=red, width=4)
    sdraw.ellipse((14, 14, 98, 98), outline=red, width=2)
    f = _load_font(22, display=True)
    w1 = _text_width(sdraw, top_text, f)
    w2 = _text_width(sdraw, bottom_text, f)
    sdraw.text(((112 - w1) // 2, 26), top_text, font=f, fill=red)
    sdraw.text(((112 - w2) // 2, 54), bottom_text, font=f, fill=red)
    rotated = stamp.rotate(15, resample=Image.Resampling.BICUBIC, expand=True)
    canvas.alpha_composite(rotated, (cx - rotated.width // 2, cy - rotated.height // 2))


def _encode_png(canvas: Image.Image) -> bytes:
    buf = io.BytesIO()
    canvas.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _cache_get(key: tuple[object, ...]) -> bytes | None:
    now = time.monotonic()
    item = _POSTER_CACHE.get(key)
    if item is None:
        return None
    expires_at, data = item
    if expires_at < now:
        _POSTER_CACHE.pop(key, None)
        return None
    return data


def _cache_put(key: tuple[object, ...], data: bytes) -> None:
    now = time.monotonic()
    if len(_POSTER_CACHE) >= _POSTER_CACHE_MAX_ITEMS:
        expired = [k for k, (exp, _) in _POSTER_CACHE.items() if exp < now]
        for k in expired:
            _POSTER_CACHE.pop(k, None)
        while len(_POSTER_CACHE) >= _POSTER_CACHE_MAX_ITEMS:
            _POSTER_CACHE.pop(next(iter(_POSTER_CACHE)))
    _POSTER_CACHE[key] = (now + _POSTER_CACHE_TTL_SECONDS, data)


def render_personal_annual_poster(
    report: PersonalAnnualReport,
    *,
    assets_dir: Path | None = None,
) -> bytes:
    """渲染清爽一屏晒图版个人年度纪念海报（串行锁 + TTL 缓存防并发内存峰值）。"""
    cache_key = (
        "personal",
        report.year,
        report.user_hash,
        report.total_observations,
        report.discovered_count,
        report.pair_count,
        report.fortune_days,
        report.guess_wins,
        report.title,
    )
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached
    with _RENDER_LOCK:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached
        png = _render_personal_annual_poster_uncached(report, assets_dir=assets_dir)
        _cache_put(cache_key, png)
        return png


def _render_personal_annual_poster_uncached(
    report: PersonalAnnualReport,
    *,
    assets_dir: Path | None = None,
) -> bytes:
    is_naiwa = report.naiwa_count > report.nailong_count
    canvas = Image.new("RGBA", (POSTER_WIDTH, 1650), (255, 255, 255, 255))
    _draw_gradient(
        canvas,
        [
            (0.0, (82, 186, 252)),
            (0.26, (214, 244, 255)),
            (0.36, (255, 250, 238)),
            (1.0, (252, 238, 214)),
        ],
    )
    draw = ImageDraw.Draw(canvas)

    hero_name = report.milk_name or report.display_name
    y = _draw_wilderness_header(
        canvas,
        year=report.year,
        kicker="奶家年度纪念卡",
        hero_name=hero_name,
        title=report.title,
        subtitle=report.title_subtitle,
        tags=report.tags,
        is_naiwa=is_naiwa,
    )
    y += 34

    accent = (38, 152, 82) if is_naiwa else (228, 108, 28)
    ink = (38, 34, 30)
    muted = (110, 102, 94)
    font_sec = _load_font(26, display=True)
    font_body = _load_font(23)
    font_small = _load_font(20)
    pad = 52

    # 三列核心指标（清爽无白框）
    y = _draw_three_metrics(
        draw,
        y=y,
        metrics=(
            (f"{report.milk_percent:.1f}%", "年度含奶率", report.faction),
            (f"{report.discovered_count}", "全站首发入典", f"全群鉴图 {report.total_observations} 张"),
            (f"{report.companion_days}", "相伴天数", f"活跃 {report.active_days} 天"),
        ),
        accent=accent,
    )

    # 年度记忆摘要（最多 4 行精炼金句，无多余卡片）
    highlights: list[str] = [f"出没画像：{report.time_persona}"]
    if report.busiest_day:
        highlights.append(f"最狂热的一天：{report.busiest_day}，单日发了 {report.busiest_day_count} 张图")
    if report.best_partner:
        bp = report.best_partner
        highlights.append(f"年度最佳奶搭子：{bp.partner_name}（配对 {bp.pair_count} 次 · 均默契 {bp.avg_compatibility}%）")
    play_bits: list[str] = []
    if report.guess_wins:
        play_bits.append(f"猜图胜 {report.guess_wins} 局")
    if report.fortune_days:
        play_bits.append(f"抽奶签 {report.fortune_days} 天")
    if report.drift_sent_count:
        play_bits.append(f"漂流瓶 {report.drift_sent_count} 封")
    if report.invited_count:
        play_bits.append(f"拉新 {report.invited_count} 人")
    if play_bits:
        highlights.append("年度足迹：" + " · ".join(play_bits))

    draw.text((pad, y), "年度记忆切片", font=font_sec, fill=ink)
    y += 46
    for item in highlights[:4]:
        for line in _wrap_text(draw, "· " + item, font_body, POSTER_WIDTH - pad * 2):
            draw.text((pad, y), line, font=font_body, fill=ink)
            y += 38
    y += 12

    # 年度代表首发（精巧横条，不占大面积）
    hl: HighlightAsset | None = report.top_discovered_asset or report.rarest_discovered_asset
    if hl is not None:
        thumb = _load_square_thumb((assets_dir / hl.file_name) if assets_dir else None, 104)
        if thumb is not None:
            box_h = 132
            overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
            ImageDraw.Draw(overlay).rounded_rectangle(
                (pad, y, POSTER_WIDTH - pad, y + box_h),
                radius=20,
                fill=(255, 255, 255, 175),
                outline=(255, 255, 255, 235),
                width=2,
            )
            canvas.alpha_composite(overlay)
            canvas.alpha_composite(thumb, (pad + 14, y + 14))
            tx = pad + 138
            draw.text((tx, y + 22), f"年度代表首发 · {hl.label_cn}", font=font_body, fill=accent)
            draw.text((tx, y + 60), f"全库被围观 {hl.seen_count} 次", font=font_small, fill=muted)
            y += box_h + 26

    # 底部奶龙寄语 + 朱砂红印章
    draw.line([(pad, y), (POSTER_WIDTH - pad, y)], fill=(218, 210, 196), width=2)
    y += 24
    roast_lines = _wrap_text(draw, report.roast_comment, font_body, POSTER_WIDTH - pad * 2 - 132)
    roast_start = y
    for line in roast_lines:
        draw.text((pad, y), line, font=font_body, fill=ink)
        y += 38
    stamp_cy = roast_start + max(44, (y - roast_start) // 2)
    _draw_red_stamp(canvas, cx=POSTER_WIDTH - pad - 56, cy=stamp_cy)
    y = max(y + 18, stamp_cy + 70)

    footer = f"奶龙奶蛙二分器 · {report.year} 年度纪念卡"
    fw = _text_width(draw, footer, font_small)
    draw.text(((POSTER_WIDTH - fw) // 2, y), footer, font=font_small, fill=muted)
    final_h = y + 48

    return _encode_png(canvas.crop((0, 0, POSTER_WIDTH, final_h)))


def render_group_annual_poster(
    report: GroupAnnualReport,
    *,
    assets_dir: Path | None = None,
) -> bytes:
    """渲染清爽一屏晒图版群年度纪念海报（串行锁 + TTL 缓存防并发内存峰值）。"""
    cache_key = (
        "group",
        report.year,
        report.chat_hash,
        report.total_observations,
        report.member_count,
        report.guess_round_count,
        report.title,
    )
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached
    with _RENDER_LOCK:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached
        png = _render_group_annual_poster_uncached(report, assets_dir=assets_dir)
        _cache_put(cache_key, png)
        return png


def _render_group_annual_poster_uncached(
    report: GroupAnnualReport,
    *,
    assets_dir: Path | None = None,
) -> bytes:
    is_naiwa = report.naiwa_count > report.nailong_count
    canvas = Image.new("RGBA", (POSTER_WIDTH, 1650), (255, 255, 255, 255))
    _draw_gradient(
        canvas,
        [
            (0.0, (82, 186, 252)),
            (0.26, (214, 244, 255)),
            (0.36, (255, 250, 238)),
            (1.0, (252, 238, 214)),
        ],
    )
    draw = ImageDraw.Draw(canvas)

    y = _draw_wilderness_header(
        canvas,
        year=report.year,
        kicker="本群奶家年度纪念卡",
        hero_name=f"{report.year} 群年度报告",
        title=report.title,
        subtitle=report.title_subtitle,
        tags=report.tags,
        is_naiwa=is_naiwa,
    )
    y += 34

    accent = (38, 152, 82) if is_naiwa else (228, 108, 28)
    ink = (38, 34, 30)
    muted = (110, 102, 94)
    font_sec = _load_font(26, display=True)
    font_body = _load_font(23)
    font_small = _load_font(20)
    pad = 52

    y = _draw_three_metrics(
        draw,
        y=y,
        metrics=(
            (f"{report.milk_percent:.1f}%", "全群含奶率", report.faction),
            (f"{report.total_observations}", "全群鉴图数", f"活跃 {report.active_days} 天"),
            (f"{report.member_count}", "登记奶家人", f"猜图 {report.guess_round_count} 局"),
        ),
        accent=accent,
    )

    # 群名人堂精炼 4 行
    board: list[str] = []
    if report.busiest_day:
        board.append(f"年度爆奶日：{report.busiest_day}（单日 {report.busiest_day_count} 张）")
    if report.top_senders:
        board.append("发图王：" + " / ".join(f"{e.name}({e.value})" for e in report.top_senders[:3]))
    if report.top_hunters:
        board.append("首发猎人：" + " / ".join(f"{e.name}({e.value})" for e in report.top_hunters[:3]))
    if report.top_pairs:
        cp = report.top_pairs[0]
        board.append(f"年度天选 CP：{cp.left_name} × {cp.right_name}（{cp.pair_count}次 · {cp.avg_compatibility}%）")
    if not board:
        board.append("本群名人堂虚位以待，明年继续发图冲榜！")

    draw.text((pad, y), "本群年度名人堂", font=font_sec, fill=ink)
    y += 46
    for item in board[:4]:
        for line in _wrap_text(draw, "· " + item, font_body, POSTER_WIDTH - pad * 2):
            draw.text((pad, y), line, font=font_body, fill=ink)
            y += 38
    y += 16

    # 底部寄语 + 红章
    draw.line([(pad, y), (POSTER_WIDTH - pad, y)], fill=(218, 210, 196), width=2)
    y += 24
    roast_lines = _wrap_text(draw, report.roast_comment, font_body, POSTER_WIDTH - pad * 2 - 132)
    roast_start = y
    for line in roast_lines:
        draw.text((pad, y), line, font=font_body, fill=ink)
        y += 38
    stamp_cy = roast_start + max(44, (y - roast_start) // 2)
    _draw_red_stamp(canvas, cx=POSTER_WIDTH - pad - 56, cy=stamp_cy, top_text="奶家", bottom_text="授勋")
    y = max(y + 18, stamp_cy + 70)

    footer = f"奶龙奶蛙二分器 · {report.year} 群年度纪念卡"
    fw = _text_width(draw, footer, font_small)
    draw.text(((POSTER_WIDTH - fw) // 2, y), footer, font=font_small, fill=muted)
    final_h = y + 48

    return _encode_png(canvas.crop((0, 0, POSTER_WIDTH, final_h)))
