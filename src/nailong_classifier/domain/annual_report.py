"""年度报告领域模型、称号判定、HMAC 分享令牌与飞书卡片构造。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import asdict, dataclass
from typing import Any, Literal
from urllib.parse import urlencode

ReportScope = Literal["personal", "group"]

DEFAULT_ANNUAL_TOKEN_TTL_SECONDS = 30 * 24 * 3600
DEFAULT_WEB_BASE_URL = "http://10.36.7.51:8765"
DEFAULT_SECRET_FALLBACK = "nailong-annual-report-default-secret-v1"


@dataclass(frozen=True)
class HighlightAsset:
    """年度代表表情/图鉴资产。"""

    asset_id: int
    label: str
    seen_count: int
    file_name: str
    description: str | None = None
    discoverer_name: str | None = None

    @property
    def label_cn(self) -> str:
        return {"nailong": "奶龙", "naiwa": "奶蛙", "other": "其他"}.get(
            self.label, self.label
        )


@dataclass(frozen=True)
class PartnerSummary:
    """年度最佳奶搭子。"""

    partner_hash: str
    partner_name: str
    pair_count: int
    avg_compatibility: int
    max_compatibility: int


@dataclass(frozen=True)
class RankingEntry:
    """群年度榜单条目。"""

    name: str
    value: int
    extra: str = ""


@dataclass(frozen=True)
class PairRankingEntry:
    """群年度 CP 榜条目。"""

    left_name: str
    right_name: str
    pair_count: int
    avg_compatibility: int


@dataclass(frozen=True)
class PersonalAnnualReport:
    """个人年度报告聚合数据。"""

    year: int
    user_hash: str
    chat_hash: str | None
    display_name: str
    milk_name: str | None
    first_seen_at: str | None
    companion_days: int
    inviter_name: str | None
    invited_count: int

    # 识图与发图统计
    total_observations: int
    nailong_count: int
    naiwa_count: int
    other_count: int
    milk_percent: float
    active_days: int
    busiest_day: str | None
    busiest_day_count: int
    peak_hour: int | None
    hourly_counts: tuple[int, ...]  # 长度 24
    monthly_counts: tuple[int, ...]  # 长度 12

    # 图鉴贡献
    discovered_count: int
    weird_discovered_count: int
    top_discovered_asset: HighlightAsset | None
    rarest_discovered_asset: HighlightAsset | None
    favorite_sticker_count: int

    # 社交与玩法
    pair_count: int
    reroll_count: int
    best_partner: PartnerSummary | None
    fortune_days: int
    fortune_top_tier: str | None
    guess_wins: int
    guess_score: int
    drift_sent_count: int
    drift_comment_count: int
    contest_entry_count: int
    contest_cheer_count: int

    # 派生称号与评语
    faction: str
    faction_badge: str
    time_persona: str
    title: str
    title_subtitle: str
    roast_comment: str
    tags: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GroupAnnualReport:
    """群年度报告聚合数据。"""

    year: int
    chat_hash: str
    member_count: int
    total_observations: int
    nailong_count: int
    naiwa_count: int
    other_count: int
    milk_percent: float
    active_days: int
    busiest_day: str | None
    busiest_day_count: int
    peak_hour: int | None
    hourly_counts: tuple[int, ...]  # 长度 24
    monthly_counts: tuple[int, ...]  # 长度 12
    chain_reply_count: int
    guess_round_count: int
    fortune_count: int
    pair_record_count: int
    drift_bottle_count: int

    top_senders: tuple[RankingEntry, ...]
    top_hunters: tuple[RankingEntry, ...]
    top_guessers: tuple[RankingEntry, ...]
    top_inviters: tuple[RankingEntry, ...]
    top_pairs: tuple[PairRankingEntry, ...]
    top_assets: tuple[HighlightAsset, ...]

    faction: str
    title: str
    title_subtitle: str
    roast_comment: str
    tags: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AnnualTokenPayload:
    """H5 只读访问令牌载荷。"""

    year: int
    scope: ReportScope
    chat_hash: str | None
    user_hash: str | None
    exp: int


def resolve_annual_secret(secret: str | None = None) -> str:
    """解析用于签发 H5 年度报告链接的密钥。"""
    if secret:
        return secret
    for env_key in ("NAILONG_ANNUAL_SECRET", "ADMIN_TOKEN", "FEISHU_APP_SECRET"):
        value = os.getenv(env_key, "").strip()
        if value:
            return value
    return DEFAULT_SECRET_FALLBACK


def resolve_web_base_url(base_url: str | None = None) -> str:
    """解析 Web H5 基础地址。"""
    raw = (
        base_url
        or os.getenv("NAILONG_WEB_BASE_URL", "").strip()
        or DEFAULT_WEB_BASE_URL
    )
    return raw.rstrip("/")


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def encode_annual_token(
    *,
    year: int,
    scope: ReportScope,
    chat_hash: str | None = None,
    user_hash: str | None = None,
    secret: str | None = None,
    ttl_seconds: int = DEFAULT_ANNUAL_TOKEN_TTL_SECONDS,
    now_ts: int | None = None,
) -> str:
    """生成带 HMAC-SHA256 签名的只读年度报告访问令牌（纯字母数字 hex，免疫 QQ/Markdown 转义）。"""
    now = int(time.time()) if now_ts is None else int(now_ts)
    payload = {
        "y": int(year),
        "s": scope,
        "c": chat_hash or "",
        "u": user_hash or "",
        "e": now + max(60, int(ttl_seconds)),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body = raw.hex()
    key = resolve_annual_secret(secret).encode("utf-8")
    sig = hmac.new(key, body.encode("ascii"), hashlib.sha256).hexdigest()[:24]
    return f"{body}.{sig}"


def decode_annual_token(
    token: str,
    *,
    secret: str | None = None,
    now_ts: int | None = None,
) -> AnnualTokenPayload | None:
    """校验并解码年度报告访问令牌（同时兼容新版纯 hex 与旧版 base64url 及 QQ 转义 \\_）。"""
    cleaned = (token or "").strip().replace("\\_", "_").replace("\\-", "-")
    if not cleaned or "." not in cleaned:
        return None
    body, sig_part = cleaned.split(".", 1)
    if not body or not sig_part:
        return None
    key = resolve_annual_secret(secret).encode("utf-8")

    # 1. 新版纯 hex 格式
    is_hex = len(sig_part) == 24 and all(ch in "0123456789abcdefABCDEF" for ch in sig_part)
    raw_bytes: bytes | None = None
    if is_hex:
        expected_hex = hmac.new(key, body.encode("ascii"), hashlib.sha256).hexdigest()[:24]
        if not hmac.compare_digest(expected_hex, sig_part.lower()):
            return None
        try:
            raw_bytes = bytes.fromhex(body)
        except ValueError:
            return None
    else:
        # 2. 兼容旧版 base64url 格式（含已被 QQ 转义后还原的下划线）
        expected = hmac.new(key, body.encode("ascii"), hashlib.sha256).digest()[:16]
        try:
            actual = _b64url_decode(sig_part)
        except Exception:
            return None
        if not hmac.compare_digest(expected, actual):
            return None
        try:
            raw_bytes = _b64url_decode(body)
        except Exception:
            return None

    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    year = data.get("y")
    scope = data.get("s")
    exp = data.get("e")
    if not isinstance(year, int) or scope not in ("personal", "group") or not isinstance(exp, int):
        return None
    now = int(time.time()) if now_ts is None else int(now_ts)
    if exp < now:
        return None
    chat_hash = str(data.get("c") or "") or None
    user_hash = str(data.get("u") or "") or None
    if scope == "personal" and not user_hash:
        return None
    if scope == "group" and not chat_hash:
        return None
    return AnnualTokenPayload(
        year=year,
        scope=scope,
        chat_hash=chat_hash,
        user_hash=user_hash,
        exp=exp,
    )


def build_annual_web_url(
    *,
    year: int,
    scope: ReportScope,
    chat_hash: str | None = None,
    user_hash: str | None = None,
    base_url: str | None = None,
    secret: str | None = None,
) -> str:
    """构造 H5 年度报告翻页链接。"""
    token = encode_annual_token(
        year=year,
        scope=scope,
        chat_hash=chat_hash,
        user_hash=user_hash,
        secret=secret,
    )
    query = urlencode({"t": token})
    return f"{resolve_web_base_url(base_url)}/annual/{year}?{query}"


def classify_faction(nailong_count: int, naiwa_count: int) -> tuple[str, str]:
    """根据奶龙/奶蛙占比判定派系与徽章文案。"""
    milk_total = nailong_count + naiwa_count
    if milk_total == 0:
        return "神秘潜水派", "🫧 佛系观望中"
    nailong_ratio = nailong_count / milk_total
    if nailong_ratio >= 0.72:
        return "纯血奶龙党", "🦖 奶龙忠实信徒"
    if nailong_ratio <= 0.28:
        return "荷叶奶蛙党", "🐸 奶蛙头号护法"
    return "双修端水大师", "⚖️ 龙蛙雨露均沾"


def classify_time_persona(peak_hour: int | None) -> str:
    """根据最活跃小时判定作息画像。"""
    if peak_hour is None:
        return "行踪成谜的隐士"
    if 0 <= peak_hour <= 5:
        return f"凌晨 {peak_hour:02d} 点出没的深夜奶耗子"
    if 6 <= peak_hour <= 9:
        return f"早 {peak_hour:02d} 点打卡的元气早八奶"
    if 10 <= peak_hour <= 13:
        return f"{peak_hour:02d} 点准时开饭的干饭奶友"
    if 14 <= peak_hour <= 18:
        return f"下午 {peak_hour:02d} 点最活跃的工位摸鱼王"
    if 19 <= peak_hour <= 22:
        return f"晚间 {peak_hour:02d} 点准时上线的冲浪主力"
    return "23 点舍不得睡的熬夜水群人"


def derive_personal_persona(
    *,
    year: int,
    display_name: str,
    milk_name: str | None,
    total_observations: int,
    nailong_count: int,
    naiwa_count: int,
    milk_percent: float,
    discovered_count: int,
    weird_discovered_count: int,
    peak_hour: int | None,
    pair_count: int,
    reroll_count: int,
    best_partner: PartnerSummary | None,
    fortune_days: int,
    guess_wins: int,
    invited_count: int,
    drift_sent_count: int,
    contest_entry_count: int,
) -> tuple[str, str, str, str, str, str, tuple[str, ...]]:
    """计算个人年度派系、作息画像、专属称号、评语和标签。"""
    faction, faction_badge = classify_faction(nailong_count, naiwa_count)
    time_persona = classify_time_persona(peak_hour)
    milk_total = nailong_count + naiwa_count
    hero_name = milk_name or display_name

    # 称号判定（按含金量与特色优先）
    if milk_total == 0 and guess_wins == 0 and fortune_days == 0 and pair_count == 0:
        title = "奶家神秘潜水员"
        subtitle = "虽未频频现身，但早已在奶龙的通讯录里留名"
    elif discovered_count >= 15:
        title = "传奇奶图开拓者"
        subtitle = f"全年首发入典 {discovered_count} 张，图鉴因你而厚重"
    elif guess_wins >= 10:
        title = "盲盒猜图手速王"
        subtitle = f"一眼辨龙蛙，全年抢答拿下 {guess_wins} 场胜利"
    elif invited_count >= 3:
        title = "奶门首席引路人"
        subtitle = f"全年成功安利 {invited_count} 位新奶家人入坑"
    elif weird_discovered_count >= 3:
        title = "抽象怪图收藏家"
        subtitle = f"贡献了 {weird_discovered_count} 张让奶龙瞳孔地震的怪图"
    elif milk_total >= 50 and nailong_count > naiwa_count * 2:
        title = "炙热奶龙狂热粉"
        subtitle = f"全年发射 {nailong_count} 张奶龙，鸡腿浓度爆表"
    elif milk_total >= 50 and naiwa_count > nailong_count * 2:
        title = "荷叶首席奶蛙官"
        subtitle = f"全年发射 {naiwa_count} 张奶蛙，呱声响彻全群"
    elif fortune_days >= 20:
        title = "玄学奶签老饕"
        subtitle = f"全年虔诚抽签 {fortune_days} 天，每日运势全掌握"
    elif best_partner and best_partner.pair_count >= 5:
        title = "宿命奶搭子缔造者"
        subtitle = f"与 {best_partner.partner_name} 配对 {best_partner.pair_count} 次，缘分拉满"
    elif peak_hour is not None and (peak_hour <= 4 or peak_hour >= 23) and total_observations >= 10:
        title = "午夜奶图幽灵"
        subtitle = f"{peak_hour:02d} 点仍在群里发图，奶龙陪你熬过每个深夜"
    elif contest_entry_count >= 1:
        title = "奶家二创艺术家"
        subtitle = f"带着 {contest_entry_count} 件作品登上奶家大赛舞台"
    elif milk_total >= 10:
        title = f"{year} 奶家活跃主力"
        subtitle = f"全年贡献 {milk_total} 张奶图，含奶率 {milk_percent:.1f}%"
    else:
        title = "奶家元气新星"
        subtitle = "每一次发图与冒泡，都是奶家故事的新一页"

    # 标签
    tags: list[str] = [faction]
    if discovered_count > 0:
        tags.append(f"首发入典×{discovered_count}")
    if milk_percent >= 60 and total_observations >= 5:
        tags.append(f"高含奶率 {milk_percent:.0f}%")
    if guess_wins > 0:
        tags.append(f"猜图胜{guess_wins}局")
    if fortune_days >= 5:
        tags.append(f"抽签{fortune_days}天")
    if best_partner:
        tags.append(f"搭子:{best_partner.partner_name}")
    if reroll_count >= 3:
        tags.append("换搭子惯犯")
    if drift_sent_count > 0:
        tags.append(f"漂流瓶×{drift_sent_count}")
    if invited_count > 0:
        tags.append(f"拉新×{invited_count}")

    # 奶龙寄语
    if milk_total == 0:
        roast = f"「{hero_name}，{year} 年你潜水潜得比奶蛙还深！明年记得多发几张奶龙，鸡腿管够！」"
    elif nailong_count >= naiwa_count:
        roast = (
            f"「{hero_name}，{year} 年你一共发了 {milk_total} 张奶图，妥妥的{faction}！"
            f"明年继续和本奶龙一起承包全群的快乐吧！」"
        )
    else:
        roast = (
            f"「{hero_name}，{year} 年你发了 {naiwa_count} 张奶蛙，荷叶都快被你占满啦！"
            f"看在你这么捧场的份上，明年奶龙也给你留半只鸡腿！」"
        )

    return faction, faction_badge, time_persona, title, subtitle, roast, tuple(tags[:6])


def derive_group_persona(
    *,
    year: int,
    total_observations: int,
    nailong_count: int,
    naiwa_count: int,
    milk_percent: float,
    busiest_day: str | None,
    busiest_day_count: int,
    guess_round_count: int,
) -> tuple[str, str, str, str, tuple[str, ...]]:
    """计算群年度报告派系、称号与评语。"""
    faction, _ = classify_faction(nailong_count, naiwa_count)
    milk_total = nailong_count + naiwa_count
    if total_observations == 0:
        title = "蓄力中的神秘奶群"
        subtitle = "年度图鉴大门已敞开，等待群友们打响第一发奶图"
    elif milk_total >= 500:
        title = "超浓奶味核心大本营"
        subtitle = f"全年狂轰 {milk_total} 张奶图，含奶率高达 {milk_percent:.1f}%"
    elif naiwa_count > nailong_count * 1.6:
        title = "荷叶满塘·奶蛙圣地"
        subtitle = f"奶蛙以 {naiwa_count} 张压倒性胜出，全群呱声一片"
    elif nailong_count > naiwa_count * 1.6:
        title = "鸡腿飘香·奶龙大本营"
        subtitle = f"奶龙以 {nailong_count} 张稳居 C 位，含龙量爆表"
    elif guess_round_count >= 20:
        title = "高能盲盒竞技场"
        subtitle = f"全年激战 {guess_round_count} 局猜图，群友个个火眼金睛"
    else:
        title = f"{year} 快乐奶家联盟"
        subtitle = f"全年产出 {milk_total} 张奶图，龙蛙双修其乐融融"

    tags: list[str] = [faction, f"含奶率 {milk_percent:.1f}%"]
    if busiest_day:
        tags.append(f"爆奶日 {busiest_day[5:]}({busiest_day_count}张)")
    if guess_round_count > 0:
        tags.append(f"猜图{guess_round_count}局")

    if milk_total == 0:
        roast = f"「{year} 年本群还没留下奶图足迹，赶紧发一张奶龙或奶蛙开启新篇章吧！」"
    else:
        roast = (
            f"「{year} 年谢谢全群小伙伴的陪伴！一共鉴赏了 {total_observations} 张图，"
            f"其中 {milk_total} 张都是奶家人，明年继续斗图！」"
        )
    return faction, title, subtitle, roast, tuple(tags[:5])


def format_personal_report_text(report: PersonalAnnualReport, web_url: str | None = None) -> str:
    """生成个人年度报告纯文本摘要（QQ / 飞书卡片兜底）。"""
    hero = report.milk_name or report.display_name
    lines = [
        f"🎉 {report.year} 奶家个人年度报告 · {hero}",
        f"🏅 年度称号：{report.title}（{report.faction}）",
        f"💬 {report.title_subtitle}",
        "",
        f"📊 发图战绩：共识别 {report.total_observations} 张（奶龙 {report.nailong_count} / 奶蛙 {report.naiwa_count}，含奶率 {report.milk_percent:.1f}%）",
        f"🔍 图鉴贡献：首发入典 {report.discovered_count} 张 · 活跃 {report.active_days} 天 · 陪伴 {report.companion_days} 天",
        f"⏰ 出没画像：{report.time_persona}",
    ]
    social_parts: list[str] = []
    if report.best_partner:
        social_parts.append(
            f"最佳奶搭子 {report.best_partner.partner_name}（{report.best_partner.pair_count}次，均默契{report.best_partner.avg_compatibility}%）"
        )
    if report.guess_wins:
        social_parts.append(f"猜图胜 {report.guess_wins} 局")
    if report.fortune_days:
        social_parts.append(f"抽奶签 {report.fortune_days} 天")
    if report.invited_count:
        social_parts.append(f"拉新 {report.invited_count} 人")
    if social_parts:
        lines.append("✨ 奶家社交：" + " · ".join(social_parts))
    lines.append("")
    lines.append(report.roast_comment)
    if web_url:
        lines.append(f"📖 H5 翻页完整版：{web_url}")
    return "\n".join(lines)


def format_group_report_text(report: GroupAnnualReport, web_url: str | None = None) -> str:
    """生成群年度报告纯文本摘要。"""
    lines = [
        f"🏆 {report.year} 本群奶家年度报告",
        f"🎖️ 群称号：{report.title}（{report.faction}）",
        f"💬 {report.title_subtitle}",
        "",
        f"📊 全群数据：共鉴图 {report.total_observations} 张（奶龙 {report.nailong_count} / 奶蛙 {report.naiwa_count}，含奶率 {report.milk_percent:.1f}%）",
        f"👥 登记奶家人：{report.member_count} 位 · 活跃 {report.active_days} 天",
    ]
    if report.busiest_day:
        lines.append(f"🔥 年度爆奶日：{report.busiest_day}（单日 {report.busiest_day_count} 张）")
    if report.top_senders:
        top_str = " / ".join(f"{e.name}({e.value})" for e in report.top_senders[:3])
        lines.append(f"👑 发图王：{top_str}")
    if report.top_hunters:
        top_str = " / ".join(f"{e.name}({e.value})" for e in report.top_hunters[:3])
        lines.append(f"🎯 首发猎人：{top_str}")
    if report.top_pairs:
        cp = report.top_pairs[0]
        lines.append(f"💞 年度天选 CP：{cp.left_name} × {cp.right_name}（{cp.pair_count}次 · 均默契{cp.avg_compatibility}%）")
    lines.append("")
    lines.append(report.roast_comment)
    if web_url:
        lines.append(f"📖 H5 翻页完整版：{web_url}")
    return "\n".join(lines)


def build_personal_annual_card(
    report: PersonalAnnualReport,
    *,
    web_url: str | None = None,
    group_web_url: str | None = None,
) -> dict[str, Any]:
    """构建个人年度报告飞书 Card JSON 2.0 卡片（配合 card_banner 展示长图海报）。"""
    hero = report.milk_name or report.display_name
    tag_line = "  ".join(f"`{t}`" for t in report.tags) if report.tags else ""

    summary_lines = [
        f"**🏅 年度称号：{report.title}**  ·  {report.faction_badge}",
        f"{report.title_subtitle}",
    ]
    if tag_line:
        summary_lines.append(tag_line)

    metrics_lines = [
        f"- **鉴图战绩**：共 **{report.total_observations}** 张（奶龙 **{report.nailong_count}** · 奶蛙 **{report.naiwa_count}** · 含奶率 **{report.milk_percent:.1f}%**）",
        f"- **图鉴贡献**：首发入典 **{report.discovered_count}** 张 · 活跃 **{report.active_days}** 天 · 陪伴 **{report.companion_days}** 天",
        f"- **出没画像**：{report.time_persona}",
    ]
    if report.best_partner:
        metrics_lines.append(
            f"- **年度奶搭子**：**{report.best_partner.partner_name}**（配对 {report.best_partner.pair_count} 次，均默契 {report.best_partner.avg_compatibility}%）"
        )
    play_bits: list[str] = []
    if report.guess_wins:
        play_bits.append(f"猜图胜 {report.guess_wins} 局")
    if report.fortune_days:
        play_bits.append(f"抽签 {report.fortune_days} 天")
    if report.drift_sent_count:
        play_bits.append(f"漂流瓶 {report.drift_sent_count} 次")
    if report.invited_count:
        play_bits.append(f"拉新 {report.invited_count} 人")
    if play_bits:
        metrics_lines.append("- **玩法足迹**：" + " · ".join(play_bits))

    elements: list[dict[str, Any]] = [
        {"tag": "markdown", "content": "\n".join(summary_lines)},
        {"tag": "hr"},
        {"tag": "markdown", "content": "\n".join(metrics_lines)},
        {"tag": "markdown", "content": f"> {report.roast_comment}"},
    ]

    buttons: list[dict[str, Any]] = []
    if web_url:
        buttons.append(
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "📖 打开 H5 翻页年度报告"},
                "type": "primary",
                "behaviors": [{"type": "open_url", "default_url": web_url}],
            }
        )
    if group_web_url:
        buttons.append(
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "🏆 查看本群 H5 年度报告"},
                "type": "default",
                "behaviors": [{"type": "open_url", "default_url": group_web_url}],
            }
        )
    if buttons:
        elements.append(
            {
                "tag": "column_set",
                "flex_mode": "none",
                "columns": [
                    {
                        "tag": "column",
                        "width": "auto",
                        "elements": [btn],
                    }
                    for btn in buttons
                ],
            }
        )

    elements.append(
        {
            "tag": "markdown",
            "content": "💡 点击上方长图可全屏保存转发；发送「群年度报告」查看本群榜单",
        }
    )

    return {
        "schema": "2.0",
        "config": {
            "wide_screen_mode": True,
            "summary": {"content": f"{report.year} 奶家年度报告 · {hero}（{report.title}）"},
        },
        "header": {
            "template": "yellow" if report.nailong_count >= report.naiwa_count else "green",
            "title": {
                "tag": "plain_text",
                "content": f"🎉 {report.year} 奶家个人年度报告 · {hero}",
            },
            "subtitle": {
                "tag": "plain_text",
                "content": f"{report.title} · 含奶率 {report.milk_percent:.1f}%",
            },
        },
        "body": {"elements": elements},
    }


def build_group_annual_card(
    report: GroupAnnualReport,
    *,
    web_url: str | None = None,
) -> dict[str, Any]:
    """构建群年度报告飞书 Card JSON 2.0 卡片。"""
    tag_line = "  ".join(f"`{t}`" for t in report.tags) if report.tags else ""
    header_lines = [
        f"**🏆 群称号：{report.title}**",
        f"{report.title_subtitle}",
    ]
    if tag_line:
        header_lines.append(tag_line)

    stats_lines = [
        f"- **年度大盘**：共鉴图 **{report.total_observations}** 张（奶龙 **{report.nailong_count}** · 奶蛙 **{report.naiwa_count}** · 含奶率 **{report.milk_percent:.1f}%**）",
        f"- **群聊热度**：登记奶家人 **{report.member_count}** 位 · 活跃 **{report.active_days}** 天 · 接龙 **{report.chain_reply_count}** 次 · 猜图 **{report.guess_round_count}** 局",
    ]
    if report.busiest_day:
        stats_lines.append(
            f"- **年度爆奶日**：**{report.busiest_day}**（单日狂发 **{report.busiest_day_count}** 张）"
        )
    if report.top_senders:
        top_str = " / ".join(f"**{e.name}**({e.value})" for e in report.top_senders[:3])
        stats_lines.append(f"- **👑 发图王**：{top_str}")
    if report.top_hunters:
        top_str = " / ".join(f"**{e.name}**({e.value})" for e in report.top_hunters[:3])
        stats_lines.append(f"- **🎯 首发猎人**：{top_str}")
    if report.top_pairs:
        cp = report.top_pairs[0]
        stats_lines.append(
            f"- **💞 年度天选 CP**：**{cp.left_name} × {cp.right_name}**（{cp.pair_count} 次 · 均默契 {cp.avg_compatibility}%）"
        )

    elements: list[dict[str, Any]] = [
        {"tag": "markdown", "content": "\n".join(header_lines)},
        {"tag": "hr"},
        {"tag": "markdown", "content": "\n".join(stats_lines)},
        {"tag": "markdown", "content": f"> {report.roast_comment}"},
    ]
    if web_url:
        elements.append(
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "📖 打开本群 H5 翻页年度报告"},
                "type": "primary",
                "behaviors": [{"type": "open_url", "default_url": web_url}],
            }
        )
    elements.append(
        {
            "tag": "markdown",
            "content": "💡 点击上方长图可全屏保存转发；发送「我的年度报告」查看个人专属报告",
        }
    )

    return {
        "schema": "2.0",
        "config": {
            "wide_screen_mode": True,
            "summary": {"content": f"{report.year} 本群奶家年度报告 · {report.title}"},
        },
        "header": {
            "template": "orange" if report.nailong_count >= report.naiwa_count else "turquoise",
            "title": {
                "tag": "plain_text",
                "content": f"🏆 {report.year} 本群奶家年度报告",
            },
            "subtitle": {
                "tag": "plain_text",
                "content": f"{report.title} · 含奶率 {report.milk_percent:.1f}%",
            },
        },
        "body": {"elements": elements},
    }


def _clean_for_tts(name: str, fallback: str = "小伙伴") -> str:
    cleaned = "".join(ch for ch in (name or "") if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")
    return cleaned[:12] if cleaned else fallback


def build_personal_annual_speech_line(report: PersonalAnnualReport) -> tuple[str, str]:
    """生成个人年度报告 TTS 语音彩蛋，返回 (voice, spoken_text)。"""
    voice = "naiwa" if report.naiwa_count > report.nailong_count else "nailong"
    hero = _clean_for_tts(report.milk_name or report.display_name)
    milk_total = report.nailong_count + report.naiwa_count
    if milk_total == 0:
        if voice == "naiwa":
            text = f"呱，{hero}！{report.year}年你潜水潜得比我还深，明年记得多来荷叶上冒泡呀！"
        else:
            text = f"哈喽{hero}！{report.year}年你可是奶家神秘潜水员，明年多发点奶龙，我分你大鸡腿！"
        return voice, text[:120]

    partner_part = ""
    if report.best_partner:
        p_name = _clean_for_tts(report.best_partner.partner_name, "好搭子")
        partner_part = f"和{p_name}还是年度最佳奶搭子，"
    if voice == "naiwa":
        text = (
            f"呱呱！{hero}，{report.year}年你一共发了{report.naiwa_count}张奶蛙，"
            f"喜提{report.title}称号！{partner_part}新的一年也要继续在荷叶上快乐斗图呀！"
        )
    else:
        text = (
            f"哇哦！{hero}，{report.year}年你一共发了{milk_total}张奶图，"
            f"荣获{report.title}称号！{partner_part}明年继续和本奶龙一起承包全群的快乐，鸡腿管够！"
        )
    return voice, text[:120]


def build_group_annual_speech_line(report: GroupAnnualReport) -> tuple[str, str]:
    """生成群年度报告 TTS 语音彩蛋，返回 (voice, spoken_text)。"""
    voice = "naiwa" if report.naiwa_count > report.nailong_count else "nailong"
    milk_total = report.nailong_count + report.naiwa_count
    top_part = ""
    if report.top_senders:
        king = _clean_for_tts(report.top_senders[0].name, "发图王")
        top_part = f"特别表扬年度发图王{king}，"
    if milk_total == 0:
        text = f"大家好呀！{report.year}年本群年度报告出炉啦，快艾特我查查你的专属报告吧！"
        return voice, text[:120]

    if voice == "naiwa":
        text = (
            f"呱呱！{report.year}年本群年度报告来啦！全群一共发了{milk_total}张奶图，"
            f"荣获{report.title}！{top_part}快艾特我发送年度报告，领取你的专属记忆吧！"
        )
    else:
        text = (
            f"各位奶家人注意啦！{report.year}年本群年度报告新鲜出炉！全群狂发{milk_total}张奶图，"
            f"喜提{report.title}！{top_part}快艾特我发送年度报告，查收你的专属海报吧！"
        )
    return voice, text[:120]

