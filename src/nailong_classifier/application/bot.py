from __future__ import annotations

import argparse
import asyncio
import ctypes
from copy import deepcopy
from difflib import SequenceMatcher
import gc
import io
import json
import logging
import os
import re
import secrets
import time as time_module
from collections import Counter, deque
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import replace
from decimal import Decimal
from datetime import date, datetime, time, timedelta
from functools import lru_cache, partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

import httpx
from PIL import Image

from ..adapters.base import BotAdapter, CardAction, ErrorCode, ImageTarget, MembersAdded
from ..adapters.config import create_adapter, load_adapter_configs
from ..classification.doubao import DoubaoDetector
from ..classification.milk import combined_milk_concentration
from ..classification.model import NailongPredictor, Prediction
from ..domain.annual_report import (
    build_annual_web_url,
    build_group_annual_card,
    build_group_annual_speech_line,
    build_personal_annual_card,
    build_personal_annual_speech_line,
    format_group_report_text,
    format_personal_report_text,
)
from ..domain.milk_fortune import (
    FORTUNE_FACES,
    FORTUNE_SETS,
    FortuneCollection,
    MilkFortune,
)
from ..domain.abstract_quotes import ABSTRACT_QUOTES
from ..domain.contest import (
    CONTEST_DOC_URL,
    CONTEST_TRACKS,
    ContestDocumentWork,
    OFFICIAL_SAMPLE_WORKS,
    TRACK_BY_KEY,
    build_cheer_pitch,
    build_contest_overview_card,
    build_promo_card,
    build_work_showcase_card,
    get_contest_phase,
    pick_inspiration,
)
from ..domain.milk_family import (
    FAMILY_CHARACTERS, FAMILY_SERIES_MAP, REPEAT_PERCENT, REPEAT_COOLDOWN_SECONDS,
    COLD_PERCENT, REPEAT_PHRASES, COLD_REPLIES, SAFE_COLD_REPLIES,
    build_sticker_dub_line,
    build_voice_callout_line,
    build_voice_cold_line,
    build_voice_praise_line,
    describe_family_character,
    family_character_rarity,
    family_character_series,
    match_family_character_guess,
    match_family_easter_egg_trigger,
)
from ..domain.milk_brawl import run_milk_brawl
from ..domain.hall_of_fame import parse_hall_of_fame_command, pick_hall_of_fame_roast
from ..domain.milk_fortune import (
    make_milk_fortune as make_milk_fortune,
)
from ..domain.milk_kinship import pick_milk_kinship_dialogue
from ..domain.milk_name_long_words import (
    MILK_NAME_CHARACTERS,
    MILK_NAME_FOREIGN,
    MILK_NAME_PREFIXES,
    MILK_NAME_TITLES,
)
from ..domain.milk_name_words import (
    MILK_NAME_ANIMALS,
    MILK_NAME_LONG_PERCENT,
    MILK_NAME_MAX_LENGTH,
    MILK_NAME_SUFFIXES,
    MILK_NAME_VARIANTS,
)
from ..domain.meme_remix import MILK_NAME_MEME_COMBINATIONS, MILK_NAME_MEME_SEEDS, meme_milk_name
from ..domain.rarity import Rarity
from ..imaging.annual_report_poster import (
    render_group_annual_poster,
    render_personal_annual_poster,
)
from ..imaging.gaussian_splat import render_gaussian_splat_frame, render_gaussian_splat_gif
from ..imaging.hdr import (
    DEFAULT_HDR_PEAK_NITS,
    DEFAULT_HDR_PROBABILITY,
    random_milk_image_content,
    validate_hdr_settings,
)
from ..imaging.image_fingerprint import find_duplicate, try_content_hash, try_file_content_hash
from ..imaging.milk_avatar import render_milk_avatar
from ..imaging.milk_play import (
    render_brawl_vs_banner,
    render_family_album_wall,
    render_hall_of_fame_poster,
    render_silhouette_puzzle,
)
from ..imaging.milk_text import (
    MILK_TEXT_USAGE,
    parse_milk_meme_command,
    parse_milk_text_command,
    pick_random_meme_caption,
    render_milk_meme,
    render_milk_text,
)
from ..imaging.pixel_card import DEFAULT_PIXEL_WIDTH, build_pixel_art_card
from ..imaging.puzzle import try_make_puzzle_image
from ..domain.flux_roast import format_flux_roast
from ..domain.group_banter import InvitedPlay
from ..integrations.mention_chat import choose_chat_reply, select_mention_reply
from ..integrations.douyin import (
    SEARCH_KEYWORDS,
    DouyinSearchError,
    DouyinVideo,
    choose_douyin_video,
    download_douyin_cover,
    search_douyin_videos,
)
from ..integrations.speech import MAX_SPEECH_CHARS, NailongSpeechClient, SpeechError
from ..integrations.meme_knowledge import MemeKnowledgeClient, MemeKnowledgeError
from ..integrations.sticker_descriptions import (
    StickerDescriptionClient,
    StickerDescriptionError,
)
from ..integrations.social_media import SocialMediaError, find_social_link, iter_social_images
from ..persistence.storage import (
    LEGACY_NAME_FALLBACKS,
    LOCAL_TIMEZONE,
    AssetRecord,
    BotStore,
    CatalogStats,
    ContestEntryRecord,
    DailyStats,
    GuessRanking,
    GuessResult,
    GuessRound,
    HunterRanking,
    MilkFamilyMember,
    ObservationRecord,
)
from .chain_selector import ChainSelector
from .context import MentionRef, MessageContext, ResourceRef
from .features.drift_bottle import COMMENT_FIELD, OPEN_BOTTLE_ACTION, DriftBottleFeature
from .features.stickers import SEARCH_ACTIONS
from .sticker_search import StickerSearchService
from .dispatch import (
    AsyncTaskDegraded,
    DeliveryGateway,
    ResponseBundle,
    ResponseCoordinator,
    SpeechDispatcher,
)
from .inference_dispatch import InferenceDispatcher, InferenceTaskDegraded
from .features import (
    AdminFeature,
    AnnualReportFeature,
    AnnualReportRequest,
    CallbackFeature,
    ContestFeature,
    ContestRequest,
    FluxRoastFeature,
    FluxRoastRequest,
    GaussianSplatFeature,
    GaussianSplatRequest,
    HelpFeature,
    InitializationFeature,
    MilkNetworkFeature,
    MilkNetworkRequest,
    PixelArtFeature,
    PixelArtRequest,
    QuoteFeature,
    QuoteRequest,
    SocialImportFeature,
    SpeechFeature,
    SpeechRequest,
    StickerDubFeature,
    StickerDubRequest,
    StickerFeature,
    StickerRequest,
    Workload,
)
from .response import AsyncTask, MessageAction, ResponsePlan
from .router import FeatureRegistry, FeatureRouter
from .services import BackendServices, SerializedPredictor
from .work_scheduler import (
    LaneConfig,
    OverloadPolicy,
    TaskContext,
    WorkOutcome,
    WorkScheduler,
)

if TYPE_CHECKING:
    from ..integrations.catalog_document import CatalogDocumentClient

LOGGER = logging.getLogger(__name__)
ShowcaseWork = ContestEntryRecord | tuple[str, ContestDocumentWork]
MAX_IMAGE_BYTES = 20 * 1024 * 1024
CARD_ASSET_DIR = Path(__file__).resolve().parents[1] / "assets"
MILK_KINSHIP_BANNER = {
    "source": str(CARD_ASSET_DIR / "card-banner-milk-kinship.png"),
    "cache_key": "card-banner-milk-kinship-v1",
    "alt": "奶龙和奶蛙举起奶亲已结的证书",
}
DRIFT_BOTTLE_BANNERS = {
    "drift-bottle": {
        "source": str(CARD_ASSET_DIR / "card-banner-drift-bottle.png"),
        "cache_key": "card-banner-drift-bottle-v1",
        "alt": "奶龙趴在纸船上捞起一只漂流瓶",
    },
    "drift-bottle-naiwa": {
        "source": str(CARD_ASSET_DIR / "card-banner-drift-bottle-naiwa.png"),
        "cache_key": "card-banner-drift-bottle-naiwa-v1",
        "alt": "奶蛙坐在水盆里举起一只漂流瓶",
    },
}
CARD_BANNERS = {
    "nailong": {
        "source": str(CARD_ASSET_DIR / "nailong-card-banner.png"),
        "cache_key": "nailong-card-banner-v1",
        "alt": "奶龙奶家人横幅插画",
    },
    "naiwa": {
        "source": str(CARD_ASSET_DIR / "naiwa-card-banner.png"),
        "cache_key": "naiwa-card-banner-v1",
        "alt": "奶蛙奶家人横幅插画",
    },
    **{
        variant: {
            "source": str(CARD_ASSET_DIR / f"card-banner-{variant}.png"),
            "cache_key": f"card-banner-{variant}-v1",
            "alt": alt,
        }
        for variant, alt in {
            "nailong-portal": "奶龙从传送门探头挥手",
            "nailong-lotus": "奶龙躺在荷叶上翘脚",
            "nailong-drumstick": "奶龙举起一只大鸡腿",
            "naiwa-pilot": "奶蛙驾驶纸飞机飞船",
            "naiwa-laugh": "奶蛙拍桌大笑，奶杯弹起",
            "naiwa-umbrella": "奶蛙举着荷叶躲雨",
            "elevator": "奶龙、奶蛙和豆包挤电梯",
            "chicken-court": "豆包审鸡腿，奶龙奶蛙举证",
            "tentacle-band": "章鱼奶蛙伴奏，奶龙打奶瓶鼓",
            "synchronized-dance": "奶龙奶蛙和豆包跳同步舞",
            "ginkgo-harvest": "银杏树上长奶龙，奶蛙接住",
            "milk-audit": "西装豆包给奶蛙和奶龙验奶",
            "nailong-work": "奶龙抱鸡腿的工牌",
            "naiwa-work": "奶蛙托腮拿牛奶的工牌",
            "doubao-work": "豆包带笔电的工牌",
            "team-work": "奶龙、奶蛙和豆包的三人合照工牌",
        }.items()
    },
}
DISPLAY_LABELS = {
    "nailong": "奶龙",
    "naiwa": "奶蛙",
    "other": "其他",
}


def choose_card_banner(variant: str | None = None) -> tuple[str, dict[str, str]]:
    if variant not in CARD_BANNERS:
        variant = secrets.choice(tuple(CARD_BANNERS))
    return variant, dict(CARD_BANNERS[variant])
# “其他”图按现有奶含量分档接梗；偏奶时怀疑漏识别，文字和卡片共用文案。
OTHER_MILKY_THRESHOLD = 40
OTHER_MILKY_REACTIONS = (
    "这不是奶娃吧？！",
    "别吓我，这不会真是奶龙吧？！",
    "坏了，该不会是奶娃混进来了吧？！",
    "等会儿，我怎么越看越像奶龙？！",
    "救命，这奶味不对劲啊？！",
    "嘶……你最好真不是奶龙！",
    "完了，不会又让奶娃蒙混过关了吧？！",
    "别吧？！奶龙已经藏成这样了？！",
    "我有点慌，这张真不是奶娃？！",
    "不敢细看了，怎么有股奶龙味？！",
    "你别过来啊！该不会是奶娃吧？！",
    "先别笑，我怕这真是没认出来的奶龙！",
    "这是奶龙吗？！",
    "奶蛋救我",
    "你们奶家人",
    "等等，我天线怎么突然警报大响？！这不会是伪装奶龙吧！",
    "咪着眼睛看三秒，怎么越瞄越像奶蛙穿了马甲？！",
    "糟糕，雷达显示含奶量超标，你老实交代这是不是奶龙！",
    "嘶，空气里飘来一股熟悉的大肚肚气息，快说你是不是奶家人！",
    "我合理怀疑这是奶龙换了个滤镜混进群里的！",
    "这黄乎乎的配色，怎么看都像是奶家族失散多年的远房亲戚！",
    "快呼叫小七来验明正身，我总觉得它下一秒就要喊开饭了！",
    "别动！你再转个身让我看看，背影怎么这么像奶蛙？！",
    "警报拉响！疑似高浓度奶系生物潜伏在本图之中！",
    "我先不乱判，但我的直觉告诉我这图跟奶龙脱不了干系！",
    "好浓的可疑奶气，差一点就要给它发奶家族户口本了！",
)
OTHER_REACTIONS = (
    "等等，奶龙呢？奶蛙呢？！",
    "好家伙，奶龙奶蛙都没来？！",
    "不是，怎么还混进来一张别的？！",
    "嚯？！这位走错片场了吧！",
    "嗯？！说好的奶龙奶蛙呢？",
    "我奶呢？！那么大一口奶呢？！",
    "啊这？！查无此奶！",
    "等会儿？！奶龙奶蛙一个都没对上！",
    "你管这叫奶图？！我得再看一眼！",
    "救命？！奶龙奶蛙集体缺席！",
    "天线扫了三圈，报告：本图含奶量约等于纯矿泉水！",
    "奶龙探头看了一眼，确认不是自家人又缩回饭碗后面了！",
    "奶蛙蹲在荷叶上揉了揉眼：这位嘉宾不在池塘名单里呱！",
    "好清新的画风，可惜奶龙和奶蛙今天都没买这张票！",
    "翻遍六十五位奶家族花名册，也没找到这位新面孔！",
    "鉴定完毕：此图零添加零奶气，请放心食用！",
    "嗯？奶龙鸡腿雷达毫无波动，看来是友军路过！",
    "不是奶龙也不是奶蛙，但成功吸引了本龙两秒注意力！",
    "群聊巡检报告：未发现任何奶龙或奶蛙出没痕迹！",
    "奶龙戴上放大镜看了半天，宣布这是一张纯正的局外图！",
)
CORRECTION_PATTERN = re.compile(r"^(?:纠正(?:为|成)?|改成|这是)\s*(奶龙|奶蛙|其他)$")
COMMAND_LABELS = {
    "奶龙": "nailong",
    "奶蛙": "naiwa",
    "其他": "other",
}
# 猜图抢答：在奶龙/奶蛙/其他三类之间抢答。
GUESS_ANSWER_LABELS = {
    "奶龙": "nailong",
    "奶蛙": "naiwa",
    "其他": "other",
}
DEFAULT_DAILY_REPORT_TIME = time(hour=23, minute=55)
DEFAULT_CATALOG_SYNC_RETRY_SECONDS = 60
MAX_CATALOG_SYNC_RETRY_SECONDS = 60 * 60
CATALOG_SYNC_BATCH_LIMIT = 20
CATALOG_SYNC_MAX_ATTEMPTS = 12
CATALOG_SYNC_MAX_CONSECUTIVE_FAILURES = 3


def _trim_process_memory() -> None:
    """触发一次垃圾回收并归还 glibc 空闲堆内存，防止长驻进程 RSS 持续爬升。"""
    gc.collect()
    with suppress(OSError, AttributeError):
        ctypes.CDLL("libc.so.6").malloc_trim(0)
# 每日播报的轮询间隔：每分钟看一眼是否过了播报点，错过或重启都能靠下一次轮询补上。
DAILY_REPORT_POLL_SECONDS = 60
# 主动推送抽象奶图：群里有人正常聊天时，以此概率冷不丁丢一张图（只发图不说话）。
DEFAULT_RANDOM_PUSH_PROBABILITY = 0.03
# 两次主动推送之间的最小间隔（秒），同一个群内生效，避免连着刷屏。默认 2 小时。
DEFAULT_RANDOM_PUSH_COOLDOWN_SECONDS = 7200
# 普通群消息触发抖音奶龙/奶娃视频链接的概率；未配置 Cookie 搜索时功能关闭。
DEFAULT_DOUYIN_VIDEO_PUSH_PROBABILITY = 0.4
# 同一群在滚动一小时内最多发送两条链接。
DEFAULT_DOUYIN_VIDEO_PUSH_WINDOW_SECONDS = 3600
DEFAULT_DOUYIN_VIDEO_PUSH_MAX_PER_WINDOW = 2
DEFAULT_DOUYIN_SEARCH_CACHE_SECONDS = 900


def _decode_message_content(raw: dict[str, Any]) -> Any:
    body = raw.get("body")
    content = body.get("content") if isinstance(body, dict) else raw.get("content")
    if isinstance(content, str):
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return {}
    return content or {}


def _find_image_key(value: Any) -> str | None:
    if isinstance(value, dict):
        image_key = value.get("image_key")
        if isinstance(image_key, str) and image_key:
            return image_key
        for nested in value.values():
            found = _find_image_key(nested)
            if found:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = _find_image_key(nested)
            if found:
                return found
    return None


def _find_file_key(value: Any) -> str | None:
    if isinstance(value, dict):
        file_key = value.get("file_key")
        if isinstance(file_key, str) and file_key:
            return file_key
        for nested in value.values():
            found = _find_file_key(nested)
            if found:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = _find_file_key(nested)
            if found:
                return found
    return None


def _raw_parent_id(message) -> str | None:
    raw_value = getattr(message, "raw", None)
    raw = raw_value if isinstance(raw_value, dict) else {}
    nested = raw.get("message")
    if isinstance(nested, dict) and nested.get("parent_id"):
        return nested["parent_id"]
    parent_id = raw.get("parent_id")
    return parent_id if isinstance(parent_id, str) and parent_id else None


async def resolve_image_target(channel: BotAdapter, message) -> ImageTarget:
    return await channel.resolve_image_target(message)


async def download_target(channel: BotAdapter, target: ImageTarget) -> bytes | None:
    return await channel.download_target(target)


def format_prediction(prediction: Prediction) -> str:
    display_label = DISPLAY_LABELS.get(prediction.label, prediction.label)
    confidence = f"{prediction.confidence:.1%}"
    if not prediction.accepted:
        uncertainty = f"我不太确定。最高候选是「{display_label}」，置信度 {confidence}。"
        if is_milky_other(prediction):
            return f"{other_reaction(prediction)} {uncertainty}"
        return uncertainty
    if prediction.label == "other":
        return f"{other_reaction(prediction)} 识别结果：其他。置信度 {confidence}。"
    return f"识别结果：{display_label}。置信度 {confidence}。"


def quote_source_label(source: str) -> str:
    return {
        "naiva-abstract": "语录档案",
        "public-abstract": "公开语料蒸馏",
        "gengwiki": "梗Wiki",
        "cnmeme-remix": "梗大全二创",
    }.get(source, "语录档案")


def quote_attribution(*, source: str, speaker: str) -> str | None:
    """梗大全二创的虚构发言人只是生成素材，不作为署名展示。"""
    if source == "cnmeme-remix":
        return None
    return f"{speaker} · {quote_source_label(source)}"


def milk_concentration(prediction: Prediction) -> int:
    """用模型奶概率和可见黄色占比合成奶含量，所有文案与卡片使用同一读数。"""
    return combined_milk_concentration(prediction.scores, prediction.yellow_ratio)


def is_milky_other(prediction: Prediction) -> bool:
    """沿用“有点奶”的分界，以模型奶概率和黄色占比的加权读数判断疑似漏识别。

    “其他”也可能因置信度不足而未被接受，所以不以 accepted 限制这类怀疑语气。
    """
    return prediction.label == "other" and milk_concentration(prediction) >= OTHER_MILKY_THRESHOLD


def other_reaction(prediction: Prediction) -> str:
    reactions = OTHER_MILKY_REACTIONS if is_milky_other(prediction) else OTHER_REACTIONS
    return secrets.choice(reactions)


def format_concentration(prediction: Prediction, *, corrected: bool = False) -> str:
    """奶龙浓度检测仪：把识别置信度包装成一句分级吐槽，仅用于 @机器人 的娱乐回复。"""
    percent = milk_concentration(prediction)
    display_label = DISPLAY_LABELS.get(prediction.label, prediction.label)
    if is_milky_other(prediction):
        verdict = (
            "奶含量是娱乐读数，分类以人工纠正为准。"
            if corrected
            else "奶味有点可疑，可能是没认出来的奶龙或奶蛙。"
        )
    elif percent >= 90:
        verdict = f"纯度爆表！纯正{display_label}血统，建议立刻收藏。"
    elif percent >= 65:
        verdict = f"奶味浓郁，{display_label}认证通过。"
    elif percent >= 40:
        verdict = "有点奶，但不够纯，再加把劲。"
    else:
        verdict = "查无此奶，这含量约等于清水。"
    return f"🥛 奶龙浓度检测仪\n本图奶含量 {percent}%\n{verdict}"


def format_rarity(rarity: Rarity) -> str:
    """把稀有度评级拼成一行展示，附带这张图在群里出现过多少次。"""
    return (
        f"稀有度：{rarity.stars_text} {rarity.name}"
        f"（{rarity.note}，群里出现过 {rarity.seen_count} 次）"
    )


def format_mention_reply(
    observation: ObservationRecord,
    prediction: Prediction,
    rarity: Rarity | None,
) -> str:
    """@机器人识别一张图时的完整回复：识别结论 + 奶龙浓度，奶图再附稀有度。

    识别结论尊重人工纠正和模型置信度，浓度和稀有度作为附加娱乐信息。
    """
    lines = [
        format_existing_observation(observation, prediction),
        format_concentration(prediction, corrected=observation.asset.corrected),
    ]
    if rarity is not None:
        lines.append(format_rarity(rarity))
    return "\n".join(lines)


def parse_correction_command(text: str) -> str | None:
    match = CORRECTION_PATTERN.fullmatch(text.strip())
    return COMMAND_LABELS[match.group(1)] if match else None


def is_daily_stats_command(text: str) -> bool:
    return text.strip() in {"今日含奶量", "含奶量"}


def is_catalog_command(text: str) -> bool:
    return text.strip() in {"奶龙图鉴", "查看奶龙图鉴", "打开奶龙图鉴"}


def is_random_milk_command(text: str) -> bool:
    return text.strip() in {"随机奶图", "来张奶图", "来张随机奶图"}


def is_hdr_milk_command(text: str) -> bool:
    return text.strip().lower() in {"hdr奶图", "hdr奶龙", "来张hdr奶图"}


def parse_milk_avatar_command(text: str) -> str | None:
    match = re.search(r"(?:^|\s)(奶龙化|奶蛙化)(?:\s|$)", text.strip())
    if match is None:
        return None
    return "nailong" if match.group(1) == "奶龙化" else "naiwa"


def parse_speech_command(text: str) -> str | None:
    match = re.fullmatch(r"奶龙说(?:[\s：:]+(.*))?", text.strip(), flags=re.DOTALL)
    return (match.group(1) or "").strip() if match else None


def parse_naiwa_speech_command(text: str) -> str | None:
    stripped = text.strip()
    if stripped == "奶蛙大笑":
        return "哈哈哈哈哈哈哈哈！"
    match = re.fullmatch(r"奶蛙说(?:[\s：:]+(.*))?", stripped, flags=re.DOTALL)
    return (match.group(1) or "").strip() if match else None


def parse_nainiang_speech_command(text: str) -> str | None:
    match = re.fullmatch(r"奶娘说(?:[\s：:]+(.*))?", text.strip(), flags=re.DOTALL)
    return (match.group(1) or "").strip() if match else None


def is_help_command(text: str) -> bool:
    return text.strip().lower() in {"help", "/help", "帮助", "/帮助", "使用帮助", "奶龙帮助"}


def is_help_request(text: str, *, mentioned_bot: bool, chat_type: str = "group") -> bool:
    return (mentioned_bot or chat_type == "p2p") and is_help_command(text)


def mentioned_user_ids(
    message,
    *,
    body_text: str | None = None,
) -> list[tuple[str, str | None]]:
    """取同条消息里被 @ 的普通用户，排除机器人和无身份的 mention。

    飞书 SDK 会把 @ 解析成带 open_id 的 Mention，不依赖正文里的显示名或占位符。
    个别事件会漏标机器人 mention 的 is_bot；此时 body_text 已去掉当前机器人的
    @，只保留仍出现在正文中的目标用户，避免把机器人自己当成查询对象。
    """
    users: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    visible_text = body_text if getattr(message, "mentioned_bot", False) else None
    mentions = tuple(getattr(message, "mentions", ()))
    for mention in mentions:
        open_id = getattr(mention, "open_id", None)
        name = getattr(mention, "name", None)
        if (
            not isinstance(open_id, str)
            or not open_id
            or getattr(mention, "is_bot", False)
            or (
                getattr(message, "mentioned_bot", False)
                and len(mentions) == 1
            )
            or (
                visible_text is not None
                and isinstance(name, str)
                and name
                and name not in visible_text
            )
            or open_id in seen
        ):
            continue
        seen.add(open_id)
        users.append((open_id, name if isinstance(name, str) and name else None))
    return users


def format_milk_family_check(
    display_name: str,
    member: MilkFamilyMember | None,
) -> str:
    if member is None:
        return f"{display_name} 还没被我认到是奶家人，先在群里冒个泡吧。"
    return f"{display_name} 是奶家人，接一张奶图。"


def milk_nickname_variants(display_name: str) -> tuple[str, ...]:
    """奶字可以替换任意位置，也可以加在名字前后；已有奶字保留主体。"""
    name = "".join(display_name.split())
    if not name:
        return ()
    if "奶" in name:
        return (name,)
    if len(name) == 1:
        return (f"奶{name}",)
    replaced = (
        "".join("奶" if index == chosen else char for index, char in enumerate(name))
        for chosen in range(len(name))
    )
    return tuple(dict.fromkeys((*replaced, f"奶{name}", f"{name}奶")))


def make_milk_name(display_name: str) -> str | None:
    """随机选一种奶字位置，入群和主动求赐名使用同一规则。"""
    variants = milk_nickname_variants(display_name)
    return secrets.choice(variants) if variants else None


def is_milk_name_command(text: str) -> bool:
    compact = "".join(text.split())
    if compact == "求赐名":
        return True
    if not compact or len(compact) > 28 or "@" in compact:
        return False
    if compact.startswith("取奶名") or is_milk_name_grant_for_other_command(text):
        return False
    # 兼容自然口语求换奶名，例如「给我换个奶名呢 神经一点的」「帮我换个奶名」「重新赐个名」。
    return bool(
        re.search(
            r"(?:给我|帮我|替我|我要|我想|来个|再)?(?:换|改|重抽|重新取|重新起|重新赐|赐|取|起)(?:一?个)?(?:新)?(?:奶名|名)",
            compact,
        )
        and ("奶名" in compact or "赐" in compact)
    )


def parse_custom_milk_name_command(text: str) -> str | None:
    """识别自选名字命令；保留名字内空格，单独发送命令时返回空串提示用法。"""
    text = text.strip()
    if text == "取奶名":
        return ""
    match = re.fullmatch(r"取奶名(?:\s+|[：:]\s*)(.*)", text, re.DOTALL)
    return match.group(1).strip() if match else None


def is_milk_name_grant_for_other_command(text: str) -> bool:
    """只认“给某人求赐名”，避免普通 @ 群友时意外替对方换名。"""
    compact = "".join(text.split())
    return "给" in compact and compact.endswith("求赐名")


def milk_name_options(
    original_name: str, *, meme_titles: tuple[str, ...] = (), meme_names: tuple[str, ...] = (),
) -> Iterator[str]:
    """有安全梗素材时 35% 抽互联网二创，其余保留原长短名分布。

    梗名候选随机排序后逐个查重，全部占用时回到普通长短名分布。
    存储层继续排除当前和历史奶名；是否换已有名由 replace_existing 决定。
    """
    if not milk_nickname_variants(original_name):
        raise ValueError("Original name must not be empty")
    seen: set[str] = set()
    if (meme_titles or meme_names) and secrets.randbelow(100) < 35:
        meme_candidates = list(dict.fromkeys((*map(meme_milk_name, meme_titles), *meme_names)))
        secrets.SystemRandom().shuffle(meme_candidates)
        seen.update(meme_candidates)
        yield from meme_candidates
    long_form = secrets.randbelow(100) < MILK_NAME_LONG_PERCENT
    styles = (
        ("prefix", "foreign", "foreign_milk", "title", "title_name")
        if long_form else ("animal", "suffix", "nickname", "variant")
    )
    for _ in range(96):
        style = secrets.choice(styles)
        if long_form:
            base_name = make_milk_name(original_name)
            if style == "prefix":
                candidate = f"{secrets.choice(MILK_NAME_PREFIXES)} {base_name}"
            elif style == "foreign":
                candidate = (
                    f"{secrets.choice(MILK_NAME_FOREIGN)}·"
                    f"{secrets.choice(MILK_NAME_CHARACTERS)}·{base_name}"
                )
            elif style == "foreign_milk":
                candidate = f"{secrets.choice(MILK_NAME_FOREIGN)}·{secrets.choice(MILK_NAME_TITLES)}"
            elif style == "title":
                candidate = secrets.choice(MILK_NAME_TITLES)
            else:
                candidate = f"{secrets.choice(MILK_NAME_TITLES)}·{base_name}"
        elif style == "animal":
            candidate = secrets.choice(MILK_NAME_ANIMALS)
        elif style == "suffix":
            candidate = secrets.choice(MILK_NAME_SUFFIXES)
        elif style == "nickname":
            candidate = make_milk_name(original_name)
            # 保留首次原昵称的映射，但不把一大串昵称直接当作新奶名。
            if candidate is None or not 2 <= len(candidate) <= MILK_NAME_MAX_LENGTH:
                candidate = secrets.choice(MILK_NAME_VARIANTS)
        else:
            candidate = secrets.choice(MILK_NAME_VARIANTS)
        # 单次分配不反复查询同一个候选；数据库仍负责跨用户、跨请求的去重。
        if candidate not in seen:
            seen.add(candidate)
            yield candidate


def format_milk_name_grant(
    original_name: str, milk_name: str, *, original_name_known: bool = True,
) -> str:
    mapping = (
        f"{original_name} → {milk_name}，已经记住啦。"
        if original_name_known else "奶名已经记住啦。"
    )
    return (
        f"你的奶名是「{milk_name}」🥛\n"
        f"{mapping}\n"
        "想换一个，再求赐名就行。"
    )


def format_milk_name_for_other(display_name: str, milk_name: str, *, existing: bool) -> str:
    if existing:
        return f"{display_name} 是奶家人，是你【{milk_name}】。"
    return f"{display_name} 已入奶籍，奶名是【{milk_name}】。"


def build_milk_name_image_request(open_id: str, milk_name: str) -> dict[str, Any]:
    """飞书富文本必须使用真实 open_id，不能使用业务层命名空间后的用户 ID。"""
    return {
        "zh_cn": {
            "title": "",
            "content": [[
                {"tag": "at", "user_id": open_id, "user_name": "神笔奶良"},
                {"tag": "text", "text": f" 请生成「{milk_name}」这个奶名的图片。"},
            ]],
        },
    }


def format_milk_name_welcome(entries: list[tuple[str, str]]) -> str:
    """合并同一批入群事件，避免转群或批量拉人时刷屏。"""
    if len(entries) == 1:
        display_name, milk_name = entries[0]
        if display_name == milk_name:
            return f"新奶友「{display_name}」进群，本来就带奶，奶名不用改。"
        return f"新奶友「{display_name}」进群，奶名已定：{milk_name}。"
    shown = "、".join(f"{display_name}→{milk_name}" for display_name, milk_name in entries[:5])
    suffix = f"等 {len(entries)} 位" if len(entries) > 5 else ""
    return f"新奶友进群，今日奶名：{shown}{suffix}。"


def format_milk_name_speech(milk_name: str) -> str:
    return secrets.choice((
        f"奶龙赐名！从今天起，你的奶名就是，{milk_name}！",
        f"鸡腿敲章，奶籍生效！以后就叫你，{milk_name}！",
        f"奶龙认真想了一下，决定赐你奶名，{milk_name}！",
        f"欢迎加入奶家人！你的新名字是，{milk_name}！",
        f"天线灵光一闪！奶龙宣布你正式获封，{milk_name}！",
        f"小七已经帮你写进奶家族花名册啦，以后你就是，{milk_name}！",
        f"拍拍圆肚肚，好运大放送！从今往后就叫你，{milk_name}！",
        f"全群奶家人鼓掌欢迎，新登场的这位名叫，{milk_name}！",
        f"奶龙嚼完半根鸡腿想出的神仙好名，请签收，{milk_name}！",
        f"含奶量质检通过！今日特赐闪亮奶名，{milk_name}！",
    ))


def build_milk_kinship_card(
    inviter: str, newcomers: str, welcome: str, dialogue: tuple[str, str],
) -> dict[str, Any]:
    pairing = f"{inviter} × {newcomers}"
    nailong, naiwa = dialogue
    return {
        "schema": "2.0",
        "config": {"summary": {"content": f"结奶亲 · {pairing}"[:60]}},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": "奶亲见证"},
        },
        "body": {"elements": [
            {"tag": "markdown", "text_size": "heading", "content": "**结奶亲啦！**"},
            {"tag": "div", "text": {"tag": "plain_text", "content": f"邀请人  {inviter}"}},
            {"tag": "div", "text": {"tag": "plain_text", "content": f"新奶友  {newcomers}"}},
            *([{"tag": "div", "text_size": "notation",
                "text": {"tag": "plain_text", "text_color": "grey", "content": welcome}}]
              if welcome else []),
            {"tag": "hr"},
            {"tag": "markdown", "content": f"**奶龙**　{nailong}"},
            {"tag": "markdown", "content": f"**奶蛙**　{naiwa}"},
        ]},
    }


def format_milk_kinship_speech(
    inviter: tuple[str | None, str], newcomers: list[tuple[str | None, str]], blessing: str,
) -> str:
    inviter_real, inviter_milk = inviter
    spoken = f"结奶亲啦！邀请人{inviter_real}，奶名{inviter_milk}。" if inviter_real else (
        f"结奶亲啦！邀请人的奶名是{inviter_milk}。"
    )
    for index, (real_name, milk_name) in enumerate(newcomers):
        entry = f"新奶友{real_name}，奶名{milk_name}。" if real_name else f"新奶友，奶名{milk_name}。"
        remaining = len(newcomers) - index
        suffix = f"还有{remaining}位新奶友，请看卡片。"
        if len(spoken + entry) > MAX_SPEECH_CHARS or (
            remaining > 1 and len(spoken + entry + suffix) > MAX_SPEECH_CHARS
        ):
            spoken += suffix
            break
        spoken += entry
    if len(spoken + blessing) <= MAX_SPEECH_CHARS:
        spoken += blessing
    return spoken[:MAX_SPEECH_CHARS]


def format_milk_name_welcome_speech(
    entries: list[tuple[str, str]], voice: str = "nailong",
) -> str:
    prefixes = {
        "nailong": (
            "欢迎新奶友！奶龙赐名：",
            "新朋友来啦！鸡腿敲章，今日奶名是：",
            "奶龙点名！从今天起，你们就叫：",
            "奶龙带着鸡腿来迎接新朋友啦！你们的奶名是：",
            "欢迎来到奶家人！奶龙宣布，你们的新名字是：",
            "让奶龙看看是谁来啦！今天赐名：",
            "奶龙抱紧鸡腿跑来迎新啦！今日奶名是：",
            "鸡腿还没吃完，新朋友先安排上！你们就叫：",
            "奶龙从圆滚滚的肚皮后面探出头来，宣布：",
            "奶龙听说有新人，端着饭碗就赶来了！赐名：",
            "今天不减肥，先给新奶友取名字！你们叫：",
            "奶龙把小七喊来一起见证，新奶友名叫：",
            "奶龙摇着小尾巴欢迎大家！今日奶名：",
            "一口鸡腿一口奶名，奶龙宣布你们叫：",
            "奶龙肚子咕噜一声，灵感来了！赐名：",
            "奶龙从表情包里滚出来迎新啦！你们叫：",
            "奶龙端起小饭碗，郑重宣布新奶友名叫：",
            "奶龙的鸡腿雷达发现新朋友！今日赐名：",
            "谁把新奶友带来啦？奶龙决定叫你们：",
            "奶龙拍了拍圆肚皮，新名字已经想好啦：",
            "奶龙胖嘟嘟地挤到前排，宣布你们叫：",
            "奶龙决定少吃一口，把时间留给赐名！你们叫：",
            "奶龙守住鸡腿，也守住新奶友！今日奶名是：",
        ),
        "naiwa": (
            "呱！奶蛙来欢迎新朋友啦！你们的奶名是：",
            "新奶友到啦！奶蛙蹲在荷叶上宣布：",
            "奶蛙点名！从今天起，你们就叫：",
            "欢迎加入奶家人！奶蛙为你们赐名：",
            "荷叶晃一晃，新朋友登场！今日奶名是：",
            "奶蛙已经笑着等半天啦！你们的新名字是：",
            "奶蛙捧腹大笑着来迎新啦！你们就叫：",
            "奶蛙一个蛙跳落在群里，宣布今日奶名：",
            "呱声一响，新奶友登场！奶蛙赐名：",
            "奶蛙蹲稳荷叶，认真给大家取名：",
            "奶蛙笑得肚子疼，也没忘记欢迎新人！你们叫：",
            "奶蛙开启战斗模式，只为抢先赐名：",
            "上掌下拳准备完毕，奶蛙宣布新名字：",
            "奶蛙似笑非笑地看了一眼，决定叫你们：",
            "荷叶今天有点挤，因为新奶友叫：",
            "奶蛙从池塘边飞奔而来，呱一声赐名：",
            "奶蛙把笑声收一收，郑重宣布你们叫：",
            "一声呱，两声呱，新奶友的名字是：",
            "奶蛙抱着肚子滚了一圈，灵感来了！赐名：",
            "奶蛙占好最佳荷叶位置，欢迎新朋友：",
            "奶蛙呱呱点名，今天来的新奶友叫：",
            "奶蛙蹲了半天，终于等到你们啦！赐名：",
            "奶蛙笑声已经就位，新奶友名字也定了：",
        ),
    }
    prefix = secrets.choice(prefixes[voice])
    invitation = secrets.choice((
        "！欢迎加入奶家人，鸡腿和荷叶都给你留位置啦！",
        "！快来抽奶签，看看今天是鸡腿运还是荷叶运！",
        "！有空来猜图，看看你能不能分清奶龙和奶蛙！",
        "！先领一张随机奶图，正式开启含奶生活吧！",
        "！从今天起一起吃鸡腿、蹲荷叶、捧腹大笑吧！",
        "！奶家族现在足足有六十五位成员，快来开个盲盒认识一下！",
        "！想看今天守护你的奶家人是谁，记得发一句今日奶运哦！",
        "！平时没事多冒泡，奶龙和奶蛙随时准备陪你斗嘴！",
        "！群里好玩的功能超多，发个帮助就能解锁全部奶系玩法！",
        "！快把压箱底的表情包掏出来，咱们一起把含奶量拉满！",
    ))
    spoken: list[str] = []
    for _, milk_name in entries:
        candidate = "、".join((*spoken, milk_name))
        remaining = len(entries) - len(spoken) - 1
        suffix = f"，还有{remaining}位奶友" if remaining else ""
        if len(prefix + candidate + suffix + invitation) > MAX_SPEECH_CHARS:
            break
        spoken.append(milk_name)
    remaining = len(entries) - len(spoken)
    suffix = f"，还有{remaining}位奶友" if remaining else ""
    return f"{prefix}{'、'.join(spoken)}{suffix}{invitation}"


def is_guess_start_command(text: str) -> bool:
    return text.strip() in {"猜图", "盲盒猜图", "来一局", "猜一猜"}


def is_guess_reveal_command(text: str) -> bool:
    return text.strip() in {"公布答案", "揭晓答案", "公布"}


def is_guess_ranking_command(text: str) -> bool:
    return text.strip() in {"猜图榜", "猜图排行榜", "猜图积分榜"}


def is_hunter_ranking_command(text: str) -> bool:
    return text.strip() in {"奶龙猎人榜", "猎人榜", "奶图猎人榜"}


def is_milk_fortune_command(text: str) -> bool:
    # 两种角色的别名都抽同一份日签，不用换命令刷角色或刷分。
    return text.strip() in {"今日奶运", "奶运", "奶龙签", "奶蛙签", "抽奶签"}


def format_milk_fortune(
    fortune: MilkFortune,
    *,
    day: str,
    milk_name: str | None = None,
    quote_text: str | None = None,
    quote_source: str | None = None,
) -> str:
    headline = f"{milk_name}，{fortune.headline}" if milk_name else fortune.headline
    quote = ""
    if quote_text:
        quote = f"今日语录：{quote_text}\n"
        if quote_source:
            quote += f"{quote_source}\n"
        quote += "\n"
    extras: list[str] = []
    if fortune.keyword:
        extras.append(f"关键词：{fortune.keyword}")
    if fortune.mood:
        extras.append(f"今日状态：{fortune.mood}")
    if fortune.lucky_companion:
        extras.append(f"守护奶家人：{fortune.lucky_companion}")
    if fortune.lucky_color:
        extras.append(f"幸运色：{fortune.lucky_color}")
    extra_block = ("\n".join(extras) + "\n") if extras else ""
    message_line = f"签语：{fortune.message}\n" if fortune.message else ""
    return (
        f"今日奶运：{fortune.title}\n"
        f"{day} · {fortune.character}签 · {fortune.set_name}「{fortune.face}」\n"
        f"{headline}\n\n"
        f"{quote}"
        f"奶气值 {fortune.score} · 接梗力 {fortune.banter} · "
        f"{fortune.special_luck_label} {fortune.special_luck}\n"
        f"宜：{fortune.good}\n"
        f"忌：{fortune.avoid}\n"
        f"幸运物：{fortune.lucky_item}\n"
        f"{extra_block}"
        f"{message_line}\n"
        f"今日小事件：{fortune.daily_event}\n\n"
        "已存入本群收藏册 · 同一天结果固定 · 仅供娱乐"
    )


def format_fortune_collection(
    collection: FortuneCollection, *, history: bool = False, milk_name: str | None = None,
) -> str:
    title = "奶签历史" if history else "奶签收藏册"
    greeting = f"\n{milk_name}，这是你的奶签收藏。" if milk_name else ""
    if not collection.total:
        return f"{title}{greeting}\n还没有收藏的奶签。发送「今日奶运」，抽到的签会自动保存。"
    lines = [
        f"{title}{greeting}",
        f"累计抽签 {collection.total} 天 · 签面 {len(collection.faces)}/{len(FORTUNE_FACES)}",
        f"当前连签 {collection.streak} 天 · 最长连签 {collection.longest_streak} 天", "",
    ]
    if not history:
        for name, faces in FORTUNE_SETS.items():
            collected = [face for face in faces if face in collection.faces]
            missing = [face for face in faces if face not in collection.faces]
            lines.append(f"{name} {len(collected)}/{len(faces)}")
            lines.append("已收：" + ("、".join(collected) or "暂无"))
            if missing:
                lines.append("待收：" + "、".join(missing))
            lines.append("")
        badges = []
        if collection.longest_streak >= 3:
            badges.append("三日奶友")
        if collection.longest_streak >= 7:
            badges.append("一周不掉奶")
        if collection.longest_streak >= 30:
            badges.append("满月奶友")
        badges.extend(f"{name}集齐" for name in collection.completed_sets)
        lines.extend(["收藏徽章：" + ("、".join(badges) or "继续抽签，集签面或连签可解锁。"), ""])
    lines.append(f"最近奶签 · 第 {collection.page}/{collection.pages} 页")
    lines.extend(
        f"{entry.day}  {entry.fortune.face} · {entry.fortune.title} · {entry.fortune.score} 分"
        for entry in collection.entries
    )
    lines.extend(["", "发送「奶签历史 2」翻页；「奶签详情 2026-11-04」回看完整签文。"])
    return "\n".join(lines)


def parse_fortune_collection_command(text: str) -> tuple[str, str] | None:
    match = re.fullmatch(r"(奶签收藏册|收藏册|奶签历史|奶签详情)(?:\s+(.*))?", text.strip())
    return (match[1], (match[2] or "").strip()) if match else None


SILHOUETTE_GUESS_FIELD = "silhouette_guess_answer"
SILHOUETTE_REVEAL_ACTION = "silhouette_reveal"
SILHOUETTE_NEXT_ACTION = "silhouette_next"


def build_silhouette_card(
    *,
    round_id: int,
    series: str,
    rarity_label: str,
    image_key: str | None,
    state: str = "open",
    character: str = "",
    bio: str = "",
    attempts: tuple[str, ...] = (),
    initiator_label: str = "",
    initiator_open_id: str | None = None,
    winner_label: str = "",
    winner_open_id: str | None = None,
    score: int = 0,
    unlock_note: str = "",
    revealer_label: str = "",
    revealer_open_id: str | None = None,
) -> dict[str, Any]:
    """构建奶家族剪影猜猜看飞书 2.0 交互卡片（内置输入框 + 原地刷新 + 防误触）。"""
    elements: list[dict[str, Any]] = []
    if image_key:
        alt_text = (
            f"奶家族剪影 #{round_id}"
            if state == "open"
            else f"奶家族角色：{character}"
        )
        elements.append({
            "tag": "img",
            "img_key": image_key,
            "scale_type": "fit_horizontal",
            "preview": True,
            "alt": {"tag": "plain_text", "content": alt_text},
        })

    if state == "open":
        header_template = "yellow"
        header_title = f"奶家族剪影猜猜看 #{round_id}"
        summary_text = f"奶家族剪影猜猜看 #{round_id}（{series} · {rarity_label}）"
        initiator_line = ""
        if initiator_open_id or initiator_label:
            who = (
                f"<at id={initiator_open_id}></at>"
                if initiator_open_id
                else initiator_label
            )
            initiator_line = f"发起人：{who}\n"
        elements.append({
            "tag": "markdown",
            "content": (
                f"{initiator_line}"
                f"**线索**：{series} · {rarity_label}（共 {len(FAMILY_CHARACTERS)} 位成员）\n"
                "在下方输入框输入角色名即可抢答（支持 `奶幽灵` / `幽灵` / `幽灵奶`），答对 +1 分并自动解锁图鉴！"
            ),
        })
        if attempts:
            log_lines = "\n".join(f"· {line}" for line in attempts)
            elements.append({
                "tag": "markdown",
                "content": f"**本题抢答记录**\n{log_lines}",
                "text_size": "notation",
            })
        elements.append({
            "tag": "form",
            "name": f"silhouette_guess_form_{round_id}",
            "direction": "horizontal",
            "horizontal_spacing": "8px",
            "vertical_align": "center",
            "elements": [
                {
                    "tag": "input",
                    "name": SILHOUETTE_GUESS_FIELD,
                    "required": True,
                    "max_length": 24,
                    "width": "fill",
                    "placeholder": {
                        "tag": "plain_text",
                        "content": "输入角色名（如 奶幽灵 / 幽灵）",
                    },
                },
                {
                    "tag": "button",
                    "name": f"silhouette_guess_submit_{round_id}",
                    "form_action_type": "submit",
                    "type": "primary",
                    "text": {"tag": "plain_text", "content": "猜！"},
                },
            ],
        })
        elements.append({
            "tag": "button",
            "type": "default",
            "size": "small",
            "text": {"tag": "plain_text", "content": "公布本题答案"},
            "behaviors": [{
                "type": "callback",
                "value": {"action": SILHOUETTE_REVEAL_ACTION, "round_id": round_id},
            }],
        })
    elif state == "solved":
        header_template = "green"
        header_title = f"奶家族剪影猜猜看 #{round_id} · 已答出"
        summary_text = f"第 #{round_id} 题已被 {winner_label} 猜中：{character}"
        winner_tag = (
            f"<at id={winner_open_id}></at>（{winner_label}）"
            if winner_open_id
            else f"**{winner_label}**"
        )
        detail = (
            f"🎉 **答对者**：{winner_tag}\n"
            f"✨ **本题答案**：**【{character}】**（{series} · {rarity_label}）\n"
            f"🏆 剪影榜积分 +1（当前 **{score}** 分）"
        )
        if unlock_note:
            detail += f"\n{unlock_note.strip()}"
        if bio:
            detail += f"\n\n{bio}"
        detail += "\n\n发「@我 猜剪影」可开启下一题。"
        elements.append({"tag": "markdown", "content": detail})
        if attempts:
            log_lines = "\n".join(f"· {line}" for line in attempts)
            elements.append({
                "tag": "markdown",
                "content": f"**本题抢答记录**\n{log_lines}",
                "text_size": "notation",
            })
    else:
        header_template = "grey"
        header_title = f"奶家族剪影猜猜看 #{round_id} · 已揭晓"
        summary_text = f"第 #{round_id} 题答案已揭晓：{character}"
        revealer_tag = (
            f"<at id={revealer_open_id}></at>（{revealer_label}）"
            if revealer_open_id
            else (revealer_label or "群友")
        )
        detail = (
            f"🔍 **本题答案**：**【{character}】**（{series} · {rarity_label}）\n"
            f"由 {revealer_tag} 公布答案，本局无人得分。"
        )
        if bio:
            detail += f"\n\n{bio}"
        detail += "\n\n发「@我 猜剪影」可开启下一题。"
        elements.append({"tag": "markdown", "content": detail})
        if attempts:
            log_lines = "\n".join(f"· {line}" for line in attempts)
            elements.append({
                "tag": "markdown",
                "content": f"**本题抢答记录**\n{log_lines}",
                "text_size": "notation",
            })

    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "default",
            "summary": {"content": summary_text},
        },
        "header": {
            "template": header_template,
            "title": {"tag": "plain_text", "content": header_title},
        },
        "body": {"elements": elements},
    }


def _strip_mention_tokens(text: str, message) -> str:
    """清除飞书 @_user_N 占位符与 @昵称 文本，只保留指令后的纯参数内容。"""
    cleaned = re.sub(r"@_user_\d+", "", text)
    for mention in getattr(message, "mentions", ()) or ():
        key = getattr(mention, "key", None)
        if key:
            cleaned = cleaned.replace(key, "")
        name = getattr(mention, "name", None)
        if name:
            cleaned = cleaned.replace(f"@{name}", "")
    return cleaned.strip()


def parse_milk_family_album_command(text: str) -> tuple[str, str] | None:
    stripped = text.strip()
    if stripped in {"奶家族图鉴", "我的奶家族", "盲盒图鉴", "图鉴收集册", "奶家族收集册"}:
        return ("album", "")
    if stripped in {"图鉴榜", "奶家族榜", "盲盒榜", "收集榜"}:
        return ("board", "")
    gift_match = re.fullmatch(
        r"(?:送盲盒|赠送盲盒|送奶家族)(?:(?:[\s：:]+|(?=@))(.*))?",
        stripped,
        flags=re.DOTALL,
    )
    if gift_match:
        return ("gift", (gift_match.group(1) or "").strip())
    return None


def parse_silhouette_command(text: str) -> str | None:
    stripped = text.strip()
    if stripped in {"猜剪影", "剪影猜猜看", "剪影猜奶家族", "剪影猜角色", "来局剪影"}:
        return "start"
    if stripped in {"公布剪影答案", "揭晓剪影", "剪影答案", "公布剪影"}:
        return "reveal"
    if stripped in {"剪影榜", "猜剪影榜", "剪影排行"}:
        return "board"
    return None


def parse_milk_brawl_command(text: str) -> tuple[str, str] | None:
    stripped = text.strip()
    if stripped in {"鸡腿榜", "大乱斗榜", "决斗榜", "鸡腿富豪榜", "乱斗榜"}:
        return ("board", "")
    match = re.fullmatch(
        r"(?:(?:@\S+\s+)*)(?:奶家族大乱斗|大乱斗|决斗|抢鸡腿|打一架|PK|pk)(?:(?:[\s：:]+|(?=@))(.*))?",
        stripped,
        flags=re.DOTALL,
    )
    if match:
        return ("brawl", (match.group(1) or "").strip())
    return None


GUESS_ANSWER_PATTERN = re.compile(r"^(?:猜|是|答案是?)?\s*(奶龙|奶蛙|其他)$")


def parse_guess_answer(text: str) -> str | None:
    """把「奶龙」「猜奶蛙」「是奶龙」这类抢答解析成内部标签，其它文本返回 None。"""
    match = GUESS_ANSWER_PATTERN.fullmatch(text.strip())
    return GUESS_ANSWER_LABELS[match.group(1)] if match else None


def format_guess_prompt(*, mentioned_answers: bool = False) -> str:
    answer_instruction = "@我后发" if mentioned_answers else "直接发"
    return (
        "🎲 盲盒猜图开始！\n"
        "这是打了码的局部，猜猜它是奶龙、奶蛙还是其他？"
        f"{answer_instruction}「奶龙」「奶蛙」或「其他」抢答，首答对者得 1 分。"
    )


def format_guess_correct(result: GuessResult, display_name: str) -> str:
    answer = DISPLAY_LABELS.get(result.answer, result.answer)
    return f"🎉 {display_name} 抢答正确！答案是{answer}，积 1 分。发「猜图」再来一局。"


def format_guess_wrong() -> str:
    return "答错了，再想想～（答案保密，让别人也猜猜）"


def format_guess_already_settled() -> str:
    return "这一局已经被抢答啦，发「猜图」开新的一局。"


def format_guess_no_assets() -> str:
    return "图鉴里还没有可用的奶图，先让大家多发几张再来玩吧。"


def format_guess_reveal(round_: GuessRound) -> str:
    answer = DISPLAY_LABELS.get(round_.answer, round_.answer)
    return f"本局答案揭晓：这是{answer}（图鉴 #{round_.asset.id:04d}）。发「猜图」开新的一局。"


def format_guess_no_open_round() -> str:
    return "现在没有进行中的猜图，发「猜图」开一局吧。"


def format_guess_ranking(rankings: list[GuessRanking]) -> str:
    if not rankings:
        return "还没有人上榜，发「猜图」开一局，抢答得分。"
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 猜图积分榜"]
    for index, ranking in enumerate(rankings):
        prefix = medals[index] if index < len(medals) else f"{index + 1}."
        lines.append(f"{prefix} {ranking.display_name}：{ranking.score} 分")
    return "\n".join(lines)


def format_hunter_ranking(rankings: list[HunterRanking]) -> str:
    if not rankings:
        return "还没有人上榜。发奶龙或奶蛙图被收进图鉴，就能成为首发猎人。"
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏹 奶龙猎人榜（首发入典数）"]
    for index, ranking in enumerate(rankings):
        prefix = medals[index] if index < len(medals) else f"{index + 1}."
        lines.append(f"{prefix} {ranking.display_name}：{ranking.discovered} 张")
    return "\n".join(lines)


DEFAULT_ANNUAL_BROADCAST_MONTH = 12
DEFAULT_ANNUAL_BROADCAST_DAY = 30
DEFAULT_ANNUAL_BROADCAST_TIME = time(10, 30)


def should_broadcast_annual_report(now: datetime) -> bool:
    """判断当前时间是否到达年度报告全群定时推送窗口（默认 12 月 30 日 10:30 起）。"""
    date_override = os.getenv("ANNUAL_REPORT_BROADCAST_DATE", "").strip()
    month = DEFAULT_ANNUAL_BROADCAST_MONTH
    day = DEFAULT_ANNUAL_BROADCAST_DAY
    if re.fullmatch(r"\d{2}-\d{2}", date_override):
        try:
            m, d = (int(part) for part in date_override.split("-", 1))
            if 1 <= m <= 12 and 1 <= d <= 31:
                month, day = m, d
        except ValueError:
            pass
    if now.month != month or now.day != day:
        return False
    time_override = os.getenv("ANNUAL_REPORT_BROADCAST_TIME", "").strip()
    trigger_time = DEFAULT_ANNUAL_BROADCAST_TIME
    if time_override:
        try:
            trigger_time = parse_daily_report_time(time_override)
        except ValueError:
            pass
    return now.time() >= trigger_time


def parse_daily_report_time(value: str) -> time:
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError as error:
        raise argparse.ArgumentTypeError("daily report time must use HH:MM") from error


def parse_asset_ids(value: str) -> list[int]:
    if not value.strip():
        return []
    try:
        asset_ids = [int(item.strip()) for item in value.split(",") if item.strip()]
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "catalog baseline asset IDs must be comma-separated integers"
        ) from error
    if any(asset_id <= 0 for asset_id in asset_ids):
        raise argparse.ArgumentTypeError(
            "catalog baseline asset IDs must be positive integers"
        )
    return list(dict.fromkeys(asset_ids))


def parse_douyin_search_keywords(value: str) -> tuple[str, ...]:
    """解析逗号或换行分隔的话题；# 前缀仅作展示习惯，不传入抖音搜索接口。"""
    keywords = tuple(
        dict.fromkeys(
            item.strip().lstrip("#").strip()
            for item in re.split(r"[\n,]+", value)
            if item.strip().lstrip("#").strip()
        )
    )
    if not keywords:
        raise argparse.ArgumentTypeError("at least one Douyin search keyword is required")
    if len(keywords) > 10:
        raise argparse.ArgumentTypeError("at most 10 Douyin search keywords are allowed")
    return keywords


DOUYIN_TOPIC_PATTERN = re.compile(r"(?<!\S)#([^\s#，。！？、,.!?]{1,30})")


def parse_douyin_topic_request(text: str) -> tuple[str, ...]:
    """提取 @机器人消息中的 #话题；最多三项，避免一次请求过多搜索词。"""
    return tuple(dict.fromkeys(match.group(1) for match in DOUYIN_TOPIC_PATTERN.finditer(text)))[:3]


def has_direct_image(message) -> bool:
    return any(resource.type in {"image", "sticker"} for resource in message.resources)


def _transcode_fallback_image(path: Path) -> bytes | None:
    """原图上传失败（如 .bin/MPO/异常 WebP 或超限）时转码成兼容 PNG/JPEG 兜底发送。"""
    try:
        with Image.open(path) as image:
            image.seek(0)
            frame = image.convert("RGBA")
            frame.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            background = Image.new("RGBA", frame.size, "white")
            merged = Image.alpha_composite(background, frame).convert("RGB")
            output = io.BytesIO()
            merged.save(output, format="JPEG", quality=90)
            return output.getvalue()
    except (OSError, ValueError):
        return None


def gif_recognition_frame(image_bytes: bytes) -> bytes:
    """GIF 用中间帧识别，避免封面或透明过渡帧导致漏识别；保存时仍保留原图。"""
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            if getattr(image, "n_frames", 1) <= 1:
                return image_bytes
            image.seek(image.n_frames // 2)
            frame = image.convert("RGBA")
            background = Image.new("RGBA", frame.size, "white")
            background.alpha_composite(frame)
            output = io.BytesIO()
            background.convert("RGB").save(output, format="JPEG", quality=95)
            return output.getvalue()
    except (OSError, ValueError):
        return image_bytes


def should_reply_media_error(*, mentioned_bot: bool, chat_type: str) -> bool:
    # 群聊里没 @ 机器人的图片属于自动识别，出错时只记日志，避免在群里刷报错。
    return mentioned_bot or chat_type == "p2p"


def media_response_mode(
    *,
    mentioned_bot: bool,
    chat_type: str,
    label: str,
) -> Literal["prediction", "chain", "silent"]:
    if mentioned_bot:
        return "prediction"
    if label in {"nailong", "naiwa"}:
        return "chain"
    if chat_type == "p2p":
        return "prediction"
    return "silent"


def format_daily_stats(stats: DailyStats) -> str:
    return (
        f"今日含奶量：{stats.milk_percent}%\n"
        f"奶龙 {stats.nailong} · 奶蛙 {stats.naiwa} · 其他 {stats.other}\n"
        f"今日共识别 {stats.total} 张图片/表情，新收录奶龙 {stats.new_nailong} 张。"
    )


CARD_THEME_COLORS = {
    "wb_handdrawn_vibes_canvas": {
        "light_mode": "rgba(255,250,238,1)",
        "dark_mode": "rgba(25,25,24,1)",
    },
    "wb_handdrawn_vibes_body": {
        "light_mode": "rgba(255,250,238,1)",
        "dark_mode": "rgba(25,25,24,1)",
    },
    "wb_handdrawn_vibes_panel": {
        "light_mode": "rgba(255,255,246,1)",
        "dark_mode": "rgba(38,38,36,1)",
    },
    "wb_handdrawn_vibes_ink": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_muted": {
        "light_mode": "rgba(95,94,90,1)",
        "dark_mode": "rgba(184,181,173,1)",
    },
    "wb_handdrawn_vibes_secondary": {
        "light_mode": "rgba(221,214,200,1)",
        "dark_mode": "rgba(70,69,65,1)",
    },
    "wb_handdrawn_vibes_accent": {
        "light_mode": "rgba(173,222,255,1)",
        "dark_mode": "rgba(45,91,111,1)",
    },
    "wb_handdrawn_vibes_accent_2": {
        "light_mode": "rgba(254,197,84,1)",
        "dark_mode": "rgba(112,82,24,1)",
    },
    "wb_handdrawn_vibes_button": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(231,228,218,1)",
    },
    "wb_handdrawn_vibes_button_text": {
        "light_mode": "rgba(255,250,238,1)",
        "dark_mode": "rgba(25,25,24,1)",
    },
    "wb_handdrawn_vibes_button_secondary": {
        "light_mode": "rgba(255,255,246,1)",
        "dark_mode": "rgba(38,38,36,1)",
    },
    "wb_handdrawn_vibes_button_secondary_text": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_icon_surface": {
        "light_mode": "rgba(255,250,238,1)",
        "dark_mode": "rgba(38,38,36,1)",
    },
    "wb_handdrawn_vibes_icon_border": {
        "light_mode": "rgba(31,35,41,0.10)",
        "dark_mode": "rgba(242,240,234,0.14)",
    },
    "wb_handdrawn_vibes_on_canvas": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_on_body": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_on_panel": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_on_accent": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
    "wb_handdrawn_vibes_on_accent_2": {
        "light_mode": "rgba(15,15,14,1)",
        "dark_mode": "rgba(242,240,234,1)",
    },
}


def _theme_token(name: str) -> str:
    return f"wb_handdrawn_vibes_{name}"


def _theme_text(
    text: str,
    *,
    color: str = "on_canvas",
    size: str = "normal",
    bold: bool = False,
    align: str = "left",
    margin: str | None = None,
) -> dict[str, Any]:
    content = f"<font color='{_theme_token(color)}'>{text}</font>"
    if bold:
        content = f"**{content}**"
    node: dict[str, Any] = {
        "tag": "markdown",
        "content": content,
        "text_align": align,
        "text_size": size,
    }
    if margin:
        node["margin"] = margin
    return node


def _theme_pill(text: str) -> dict[str, Any]:
    return {
        "tag": "column_set",
        "flex_mode": "none",
        "columns": [
            {
                "tag": "column",
                "width": "auto",
                "elements": [
                    {
                        "tag": "interactive_container",
                        "behaviors": [],
                        "width": "auto",
                        "height": "auto",
                        "corner_radius": "999px",
                        "has_border": True,
                        "border_color": _theme_token("icon_border"),
                        "background_style": _theme_token("panel"),
                        "padding": "3px 8px 3px 8px",
                        "horizontal_align": "center",
                        "disabled": False,
                        "elements": [
                            _theme_text(
                                text,
                                color="muted",
                                size="notation",
                                align="center",
                            )
                        ],
                    }
                ],
            }
        ],
    }


def _theme_highlights(items: list[tuple[str, str, str, str]]) -> dict[str, Any]:
    return {
        "tag": "column_set",
        "flex_mode": "bisect" if len(items) == 2 else "trisect",
        "horizontal_spacing": "8px",
        "columns": [
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "background_style": _theme_token(background),
                "padding": "14px 12px 14px 12px",
                "horizontal_align": "left",
                "vertical_spacing": "0px",
                "elements": [
                    _theme_text(label, color=foreground, size="notation"),
                    _theme_text(
                        value,
                        color=foreground,
                        size="heading-2",
                        bold=True,
                        margin="4px 0px 0px 0px",
                    ),
                ],
            }
            for label, value, background, foreground in items
        ],
    }


def _theme_image(image_key: str, *, alt: str) -> dict[str, Any]:
    return {
        "tag": "img",
        "img_key": image_key,
        "alt": {"tag": "plain_text", "content": alt, "text_align": "left"},
        "preview": True,
        "transparent": False,
        "scale_type": "crop_center",
        "corner_radius": "16px",
    }


def _theme_panel(lines: list[tuple[str, str, bool]]) -> dict[str, Any]:
    return {
        "tag": "interactive_container",
        "behaviors": [],
        "background_style": _theme_token("panel"),
        "has_border": True,
        "border_color": _theme_token("icon_border"),
        "corner_radius": "14px",
        "padding": "12px 14px 12px 14px",
        "vertical_spacing": "0px",
        "disabled": False,
        "elements": [
            _theme_text(
                text,
                color=color,
                size="normal" if bold else "notation",
                bold=bold,
                margin="4px 0px 0px 0px" if index else None,
            )
            for index, (text, color, bold) in enumerate(lines)
        ],
    }


def _handdrawn_card(
    *,
    summary: str,
    pill: str,
    title: str,
    subtitle: str,
    elements: list[dict[str, Any]],
) -> dict[str, Any]:
    shell_elements = [
        _theme_pill(pill),
        _theme_text(title, size="heading", bold=True, margin="4px 0px 0px 0px"),
        _theme_text(subtitle, color="muted", size="notation", margin="2px 0px 8px 0px"),
        *elements,
    ]
    return {
        "schema": "2.0",
        "config": {
            "compact_width": False,
            "enable_forward": True,
            "summary": {"content": summary},
            "style": {"color": CARD_THEME_COLORS},
        },
        "body": {
            "padding": "0px 0px 0px 0px",
            "elements": [
                {
                    "tag": "interactive_container",
                    "behaviors": [],
                    "background_style": _theme_token("canvas"),
                    "padding": "18px 18px 18px 18px",
                    "corner_radius": "0px",
                    "has_border": False,
                    "direction": "vertical",
                    "vertical_spacing": "10px",
                    "disabled": False,
                    "elements": shell_elements,
                }
            ],
        },
    }


def build_banner_reply_card(
    card: dict[str, Any],
    *,
    mention_open_id: str | None,
    banner_variant: str,
    collapsible: bool = True,
) -> dict[str, Any]:
    """把用户触发的飞书卡片统一成横幅、叠压标题和正文 @ 结构。"""
    result = deepcopy(card)
    body = dict(result.get("body") or {})
    original_elements = list(body.get("elements") or ())
    title: dict[str, Any] | None = None
    content_elements = original_elements

    header = result.pop("header", None)
    if isinstance(header, dict):
        header_title = header.get("title")
        title_text = header_title.get("content") if isinstance(header_title, dict) else None
        if isinstance(title_text, str) and title_text:
            title = {
                "tag": "markdown",
                "content": f"**{title_text}**",
                "text_align": "left",
                "text_size": "heading",
            }
    elif (
        original_elements
        and isinstance(original_elements[0], dict)
        and original_elements[0].get("tag") == "interactive_container"
    ):
        shell_elements = list(original_elements[0].get("elements") or ())
        if len(shell_elements) >= 2:
            title = shell_elements[1]
            content_elements = shell_elements[2:]

    if title is None:
        title = {
            "tag": "markdown",
            "content": "**奶家人**",
            "text_align": "left",
            "text_size": "heading",
        }

    summary = result.get("config", {}).get("summary", {}).get("content")
    if not isinstance(summary, str) or not summary:
        summary = "奶家人卡片"
    mention_elements = (
        [{
            "tag": "markdown",
            "content": f"<at id={mention_open_id}></at>",
            "text_align": "left",
        }]
        if mention_open_id else []
    )
    if collapsible:
        detail_elements: list[dict[str, Any]] = [
            {
                "tag": "markdown",
                "content": summary,
                "text_align": "left",
            },
            {
                "tag": "collapsible_panel",
                "expanded": False,
                "padding": "0px 0px 0px 0px",
                "margin": "8px 0px 0px 0px",
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": "查看详情",
                        "text_align": "left",
                    },
                    "expanded_title": {
                        "tag": "plain_text",
                        "content": "收起详情",
                        "text_align": "left",
                    },
                    "padding": "8px 0px 8px 0px",
                    "icon": {
                        "tag": "standard_icon",
                        "token": "down_outlined",
                        "color": "grey",
                    },
                    "icon_position": "right",
                    "icon_expanded_angle": -180,
                },
                "elements": content_elements,
            },
        ]
    else:
        detail_elements = list(content_elements)

    body["padding"] = "0px 0px 0px 0px"
    body["elements"] = [
        {
            "tag": "interactive_container",
            "behaviors": [],
            "has_border": False,
            "width": "fill",
            "height": "auto",
            "background_style": "default",
            "padding": "0px 12px 12px 12px",
            "elements": [
                {
                    "tag": "column_set",
                    "margin": "-50px 0px 50px 0px",
                    "flex_mode": "none",
                    "columns": [
                        {
                            "tag": "column",
                            "width": "weighted",
                            "weight": 1,
                            "elements": [title],
                        },
                        {
                            "tag": "column",
                            "width": "weighted",
                            "weight": 1,
                            "elements": [],
                        },
                    ],
                },
                *mention_elements,
                *detail_elements,
            ],
        }
    ]
    result["body"] = body
    if mention_open_id:
        def attach_mention(value: Any) -> None:
            if isinstance(value, dict):
                behaviors = value.get("behaviors")
                if isinstance(behaviors, list):
                    for behavior in behaviors:
                        if (
                            isinstance(behavior, dict)
                            and behavior.get("type") == "callback"
                            and isinstance(behavior.get("value"), dict)
                        ):
                            behavior["value"]["_mention_open_id"] = mention_open_id
                            behavior["value"]["_banner_variant"] = banner_variant
                for nested in value.values():
                    attach_mention(nested)
            elif isinstance(value, list):
                for nested in value:
                    attach_mention(nested)

        attach_mention(result)
    return result


def _milk_progress_chart(percent: int | float, *, accent: str) -> dict[str, Any]:
    """用 Card 2.0 原生图表画一条奶含量进度条。"""
    value = max(0.0, min(100.0, float(percent)))
    return {
        "tag": "chart",
        "height": "48px",
        "color_theme": "primary",
        "preview": False,
        "chart_spec": {
            "type": "bar",
            "background": "rgba(0,0,0,0)",
            "direction": "horizontal",
            "data": {
                "values": [
                    {"metric": "奶含量", "segment": "奶含量", "value": value},
                    {"metric": "奶含量", "segment": "剩余", "value": 100.0 - value},
                ]
            },
            "xField": "value",
            "yField": "metric",
            "seriesField": "segment",
            "stack": True,
            "color": [accent, "rgba(143,149,158,0.18)"],
            "bar": {"style": {"cornerRadius": 12}},
            "label": {"visible": False},
            "axes": [
                {"orient": "bottom", "visible": False, "min": 0, "max": 100},
                {"orient": "left", "visible": False},
            ],
            "legends": {"visible": False},
            "tooltip": {"visible": False},
            "padding": {"top": 2, "right": 0, "bottom": 2, "left": 0},
        },
    }


def build_daily_stats_card(
    stats: DailyStats,
    *,
    title: str = "今日含奶量",
    image_key: str | None = None,
) -> dict[str, Any]:
    percent = f"{stats.milk_percent}"
    summary = f"{title} {percent}%，共识别 {stats.total} 张"
    elements: list[dict[str, Any]] = [
        _theme_highlights(
            [
                ("今日含奶量", f"{percent}%", "accent_2", "on_accent_2"),
                ("今日奶图", f"{stats.milk} 张", "accent", "on_accent"),
            ]
        )
    ]
    if image_key:
        elements.append(_theme_image(image_key, alt="奶龙图鉴主视觉"))
    elements.extend(
        [
            _milk_progress_chart(float(stats.milk_percent), accent="#FEC554"),
            _theme_highlights(
                [
                    ("奶龙", str(stats.nailong), "accent_2", "on_accent_2"),
                    ("奶蛙", str(stats.naiwa), "accent", "on_accent"),
                    ("其他", str(stats.other), "panel", "on_panel"),
                ]
            ),
            _theme_panel(
                [
                    (f"今日新收录奶龙 {stats.new_nailong} 张", "muted", False),
                ]
            ),
        ]
    )
    return _handdrawn_card(
        summary=summary,
        pill="MILK DAILY",
        title=title,
        subtitle=f"今日共识别 {stats.total} 张图片或表情",
        elements=elements,
    )


def build_milk_fortune_card(
    fortune: MilkFortune,
    *,
    day: str,
    historical: bool = False,
    milk_name: str | None = None,
    quote_text: str | None = None,
    quote_source: str | None = None,
) -> dict[str, Any]:
    advice = {
        "tag": "column_set",
        "flex_mode": "bisect",
        "horizontal_spacing": "8px",
        "columns": [
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "background_style": _theme_token(background),
                "padding": "12px 10px 12px 10px",
                "vertical_spacing": "0px",
                "elements": [
                    _theme_text(label, color=foreground, size="notation"),
                    _theme_text(
                        value,
                        color=foreground,
                        size="normal",
                        bold=True,
                        margin="4px 0px 0px 0px",
                    ),
                ],
            }
            for label, value, background, foreground in (
                ("宜", fortune.good, "accent", "on_accent"),
                ("忌", fortune.avoid, "panel", "on_panel"),
            )
        ],
    }
    detail_lines: list[tuple[str, str, bool]] = []
    if fortune.headline:
        detail_lines.append((fortune.headline, "on_panel", True))
    if fortune.message:
        detail_lines.append((f"签语：{fortune.message}", "on_panel", False))
    meta_parts: list[str] = []
    if fortune.keyword:
        meta_parts.append(f"关键词：{fortune.keyword}")
    if fortune.lucky_companion:
        meta_parts.append(f"守护奶家人：{fortune.lucky_companion}")
    if fortune.lucky_color:
        meta_parts.append(f"幸运色：{fortune.lucky_color}")
    if meta_parts:
        detail_lines.append((" · ".join(meta_parts), "on_panel", False))
    if fortune.mood:
        detail_lines.append((f"今日状态：{fortune.mood}", "on_panel", False))
    detail_lines.extend([
        (f"幸运物：{fortune.lucky_item}", "on_panel", False),
        (f"今日小事件：{fortune.daily_event}", "on_panel", False),
        ("已存入本群收藏册 · 同一天结果固定 · 仅供娱乐", "muted", False),
    ])
    return _handdrawn_card(
        summary=f"今日奶运 {fortune.score} 分，称号是{fortune.title}",
        pill=f"每日一签 · {fortune.character}",
        title=f"{'奶签回看' if historical else '今日奶运'}：{fortune.title}",
        subtitle=" · ".join(filter(None, (milk_name, day, fortune.set_name, fortune.face))),
        elements=[
            *([_theme_panel([
                (f"今日语录：{quote_text}", "on_panel", True),
                *([(quote_source, "muted", False)] if quote_source else []),
            ])] if quote_text and not historical else []),
            _theme_highlights(
                [
                    ("奶气值", str(fortune.score), "accent_2", "on_accent_2"),
                    ("接梗力", str(fortune.banter), "accent", "on_accent"),
                    (fortune.special_luck_label, str(fortune.special_luck), "panel", "on_panel"),
                ]
            ),
            advice,
            _theme_panel(detail_lines),
        ],
    )


def _correction_buttons(
    observation_id: int,
    *,
    image_key: str | None,
) -> dict[str, Any]:
    buttons: list[tuple[str, str, str, str]] = [
        ("奶龙", "nailong", "accent_2", "on_accent_2"),
        ("奶蛙", "naiwa", "accent", "on_accent"),
        ("其他", "other", "button", "button_text"),
    ]
    columns: list[dict[str, Any]] = []
    for text, label, background, foreground in buttons:
        value: dict[str, Any] = {
            "action": "correct_label",
            "observation_id": observation_id,
            "label": label,
        }
        if image_key:
            value["image_key"] = image_key
        columns.append(
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "elements": [
                    {
                        "tag": "interactive_container",
                        "behaviors": [{"type": "callback", "value": value}],
                        "background_style": _theme_token(background),
                        "has_border": True,
                        "border_color": _theme_token("icon_border"),
                        "corner_radius": "14px",
                        "padding": "10px 8px 10px 8px",
                        "horizontal_align": "center",
                        "disabled": False,
                        "confirm": {
                            "title": {"tag": "plain_text", "content": f"确认是{text}？"},
                            "text": {
                                "tag": "plain_text",
                                "content": "确认后会更新图鉴与后续统计。",
                            },
                        },
                        "elements": [
                            _theme_text(
                                text,
                                color=foreground,
                                size="normal",
                                bold=True,
                                align="center",
                            )
                        ],
                    }
                ],
            }
        )
    return {
        "tag": "column_set",
        "flex_mode": "trisect",
        "horizontal_spacing": "8px",
        "margin": "6px 0px 0px 0px",
        "columns": columns,
    }


def build_prediction_card(
    observation: ObservationRecord,
    prediction: Prediction,
    rarity: Rarity | None,
    *,
    image_key: str | None = None,
) -> dict[str, Any]:
    label = DISPLAY_LABELS.get(prediction.label, prediction.label)
    confidence = f"{prediction.confidence:.1%}"
    concentration = milk_concentration(prediction)

    if observation.asset.corrected:
        title = f"已确认是{DISPLAY_LABELS[observation.asset.label]}"
        conclusion = f"图鉴编号 #{observation.asset.id:04d}"
    elif not prediction.accepted:
        if is_milky_other(prediction):
            title = other_reaction(prediction)
            conclusion = f"识别结果暂不确定，最高候选是「{label}」，可能漏识别了奶龙或奶蛙"
        else:
            title = "识别结果暂不确定"
            conclusion = f"最高候选是「{label}」"
    elif prediction.label == "other":
        title = other_reaction(prediction)
        conclusion = (
            "识别结果：其他，可能漏识别了奶龙或奶蛙"
            if is_milky_other(prediction)
            else "识别结果：其他，这张图不像奶龙或奶蛙"
        )
    else:
        title = f"识别结果：{label}"
        conclusion = f"这是一张{label}图"

    summary = f"{title}，置信度 {confidence}，奶含量 {concentration}%"
    elements: list[dict[str, Any]] = [
        _theme_highlights(
            [
                ("模型置信度", confidence, "accent", "on_accent"),
                ("奶含量", f"{concentration}%", "accent_2", "on_accent_2"),
            ]
        ),
    ]
    if image_key:
        elements.append(_theme_image(image_key, alt="本次识别的图片"))
    elements.extend(
        [
            _theme_panel([(conclusion, "on_panel", True)]),
            _milk_progress_chart(concentration, accent="#FEC554"),
        ]
    )
    if rarity is not None:
        elements.append(
            _theme_panel(
                [
                    (f"稀有度：{rarity.stars_text} {rarity.name}", "on_panel", True),
                    (f"{rarity.note} · 群里出现过 {rarity.seen_count} 次", "muted", False),
                ]
            )
        )
    if not observation.asset.corrected:
        elements.extend(
            [
                _theme_text("识别不对？点一下直接纠正", color="muted", size="notation"),
                _correction_buttons(observation.id, image_key=image_key),
            ]
        )
    return _handdrawn_card(
        summary=summary,
        pill="AI 识别",
        title=title,
        subtitle=f"置信度 {confidence} · 奶含量 {concentration}%",
        elements=elements,
    )


def build_correction_confirmation_card(
    observation: ObservationRecord,
    rarity: Rarity | None,
    *,
    image_key: str | None = None,
) -> dict[str, Any]:
    label = DISPLAY_LABELS[observation.asset.label]
    elements: list[dict[str, Any]] = [
        _theme_highlights(
            [
                ("确认分类", label, "accent_2", "on_accent_2"),
                ("图鉴编号", f"#{observation.asset.id:04d}", "accent", "on_accent"),
            ]
        )
    ]
    if image_key:
        elements.append(_theme_image(image_key, alt=f"已确认是{label}的图片"))
    if rarity is not None:
        elements.append(
            _theme_panel(
                [
                    (f"稀有度：{rarity.stars_text} {rarity.name}", "on_panel", True),
                    (f"{rarity.note} · 群里出现过 {rarity.seen_count} 次", "muted", False),
                ]
            )
        )
    elements.append(
        _theme_panel(
            [
                ("人工校正已生效", "on_panel", True),
                ("后续识别、图鉴和统计会使用新分类。", "muted", False),
            ]
        )
    )
    return _handdrawn_card(
        summary=f"图鉴 #{observation.asset.id:04d} 已确认是{label}",
        pill="已确认",
        title=f"已确认：{label}",
        subtitle=f"图鉴 #{observation.asset.id:04d} · 分类已更新",
        elements=elements,
    )


def parse_correction_card_action(
    value: Any,
) -> tuple[int, str, str | None] | None:
    if not isinstance(value, dict) or value.get("action") != "correct_label":
        return None
    observation_id = value.get("observation_id")
    label = value.get("label")
    if isinstance(observation_id, bool) or not isinstance(observation_id, int):
        return None
    if observation_id <= 0 or label not in COMMAND_LABELS.values():
        return None
    image_key = value.get("image_key")
    if not isinstance(image_key, str) or not image_key.startswith("img_"):
        image_key = None
    return observation_id, label, image_key


HELP_SECTION_ALIASES = {
    "奶名": ("奶名", "取名", "赐名", "奶家人"),
    "奶签": ("奶签", "抽签", "奶运", "运势", "收藏", "语录"),
    "识图": ("识图", "图片", "接奶", "图鉴", "怪图", "纠正"),
    "表情": ("表情", "找图", "梗", "百科"),
    "游戏": ("游戏", "猜图", "排行榜", "排行", "积分", "漂流瓶"),
    "创作": ("创作", "奶字", "文字图", "生成器"),
    "语音": ("语音", "说话", "奶龙说", "奶蛙说", "奶娘说"),
    "设置": ("设置", "统计", "日报", "安静", "初始化"),
}

COMMAND_INTENTS = (
    ("奶家族盲盒", "随机抽一位奶家族角色并记录是否首次解锁", "游戏", ("奶家族", "家族盲盒")),
    ("奶家族图鉴", "查看个人 65 位奶家族图鉴收集墙与进度", "游戏", ("我的奶家族", "盲盒图鉴", "图鉴榜", "送盲盒")),
    ("猜剪影", "开启一局奶家族剪影猜猜看，答对解锁图鉴", "游戏", ("剪影猜猜看", "剪影猜角色", "剪影榜", "公布剪影答案")),
    ("大乱斗 @群友", "派出奶家族角色进行 3 回合抢鸡腿大乱斗", "游戏", ("奶家族大乱斗", "决斗", "抢鸡腿", "鸡腿榜")),
    ("入典", "回复消息将群友神发言做成「奶家典中典」名场面海报", "创作", ("记小本本", "群聊黑历史", "随机入典", "入典榜")),
    ("奶家人配对", "抽取今天的群友搭子", "奶名", ("配对", "今日搭子", "奶家人 配对")),
    ("配对换一个", "每天可换一次群友搭子", "奶名", ("换搭子",)),
    ("奶CP榜", "查看本群奶家人关系网与CP排行", "奶名", ("奶家人关系网", "关系网", "CP榜")),
    ("我的奶族谱", "查看自己的历史奶搭子记录", "奶名", ("奶族谱", "配对记录")),
    ("我和 @群友 缘分", "查看和指定群友的奶缘分", "奶名", ("查缘分", "奶缘分")),
    ("取奶名 奶狗", "自选奶名", "奶名", ("取名", "改名", "自定义奶名", "换个名字")),
    ("求赐名", "随机换一个奶名", "奶名", ("赐名", "随机名字", "随机奶名", "重新取名")),
    ("今日奶运", "抽今天的奶签", "奶签", ("抽签", "今日运势", "今天运气", "奶运")),
    ("语录", "随机抽取一条语录", "奶签", ("随机语录", "来句语录", "抽象语录")),
    ("黑flux", "随机吐槽一句 Flux（可加主题：身份/误报/重复/范围）", "奶签", ("吐槽flux", "骂flux", "flux笑话")),
    ("奶签收藏册", "查看奶签收藏", "奶签", ("看奶签", "收藏奶签", "签册", "奶签图鉴")),
    ("奶签历史", "查看历史奶签", "奶签", ("历史签", "以前的奶签", "奶签记录")),
    ("随机奶图", "随机领取一张奶图", "识图", ("随机图片", "来张图", "发奶图", "给张奶龙")),
    ("奶龙图鉴", "查看最近收录的奶图", "识图", ("图库", "看图鉴", "奶图列表")),
    ("标怪图", "把回复的图片加入怪图池", "识图", ("怪图", "加入怪图", "收藏怪图")),
    ("纠正为奶龙", "修正回复图片的分类", "识图", ("识别错了", "改分类", "纠正识别")),
    ("找图 一只很无语的奶蛙", "用一句话搜索表情", "表情", ("找表情", "表情搜索", "搜图")),
    ("表情信息", "查看回复图片的描述", "表情", ("图片描述", "表情描述", "标注信息")),
    ("标注表情 描述", "修改回复图片的描述", "表情", ("改描述", "人工标注", "描述表情")),
    ("表情标注台", "打开 Web 图库和多维表格", "表情", ("表情后台", "标注后台")),
    ("查梗 关键词", "查询梗百科", "表情", ("查梗", "梗百科", "什么梗")),
    ("热梗", "查看本地缓存的热门梗", "表情", ("最近的梗", "热门梗", "梗排行")),
    ("猜图", "开始一局盲盒猜图", "游戏", ("猜图片", "猜一猜", "开一局", "盲盒")),
    ("公布答案", "揭晓当前猜图答案", "游戏", ("答案", "揭晓", "看答案")),
    ("猜图榜", "查看猜图积分排行", "游戏", ("积分榜", "猜图排行", "排行榜")),
    ("奶峰生成器 文字", "制作奶系文字图或奶图梗图", "创作", ("文字图", "做表情包", "奶字", "生成图片")),
    ("随机梗图", "用真实奶图配搞笑短文案生成表情包梗图", "创作", ("来张梗图", "奶龙梗图", "奶蛙梗图", "配梗", "配字")),
    ("奶龙化 @群友", "把群友头像套入奶龙模板", "创作", ("奶蛙化", "头像奶龙化", "头像奶蛙化")),
    ("像素奶图", "把奶图转换成彩色像素消息卡片", "创作", ("像素化", "像素图", "字符奶图", "字符画")),
    ("高斯泼溅", "把表情包转换成伪 3D 高斯泼溅动图", "创作", ("高斯点云", "伪3d", "3d化", "高斯3d")),
    ("奶蛙大赛", "查看第一届奶蛙创作大赛规则、赛道与展播", "创作", ("活动", "创作大赛", "投稿通道", "推广活动", "创作灵感", "登记作品", "展示作品", "冠名播放")),
    ("奶龙说 你好", "用奶龙声音读出台词", "语音", ("奶龙语音", "读一下", "说句话")),
    ("奶蛙说 你好", "用奶蛙声音读出台词", "语音", ("奶蛙语音", "奶蛙说话")),
    ("奶娘说 你好", "用奶娘声音读出台词", "语音", ("奶娘语音", "奶娘说话")),
    ("语音冷暴力 @群友", "用奶龙/奶蛙语音阴阳冷暴力", "语音", ("冷暴力", "阴阳", "奶龙骂他")),
    ("语音夸夸 @群友", "用奶龙/奶蛙语音彩虹屁夸夸", "语音", ("夸夸", "夸我", "奶龙夸夸")),
    ("语音喊人 @群友 写代码", "用奶龙/奶蛙语音催人冒泡", "语音", ("喊人", "帮我催", "催一下")),
    ("奶图配音", "回复图片用对应角色音色看图配音", "语音", ("给这张图配音", "配音", "看图配音")),
    ("今日含奶量", "查看本群今日统计", "设置", ("统计", "日报", "群数据", "含奶量")),
    ("安静一点", "关闭主动推送", "设置", ("闭嘴", "少说话", "别主动发")),
    ("开始说话", "恢复主动推送", "设置", ("恢复说话", "活跃一点", "继续推送")),
    ("初始化", "登记群成员并扫描历史表情", "设置", ("初始化群聊", "扫描群聊", "登记成员")),
)


def _normalize_command_intent(text: str) -> str:
    normalized = re.sub(r"[\s，。,.！!？?：:/_#@\-]+", "", text.casefold())
    for filler in ("帮我", "给我", "我想", "请", "一下", "怎么", "如何", "命令", "指令"):
        normalized = normalized.replace(filler, "")
    return normalized


def parse_help_section(text: str) -> str | None:
    topic = re.sub(
        r"^(?:/?help|/?帮助|使用帮助|奶龙帮助)[\s：:]*",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    )
    normalized = _normalize_command_intent(topic)
    if not normalized:
        return None
    for section, aliases in HELP_SECTION_ALIASES.items():
        if any(
            normalized == _normalize_command_intent(alias)
            or _normalize_command_intent(alias) in normalized
            for alias in aliases
        ):
            return section
    return None


def suggest_command(
    text: str,
    *,
    exclude_commands: frozenset[str] | set[str] = frozenset(),
    min_score: float = 0.58,
) -> tuple[str, str, str] | None:
    normalized = _normalize_command_intent(text)
    if len(normalized) < 2 or len(normalized) > 40 or "http" in text.casefold():
        return None
    best: tuple[float, str, str, str] | None = None
    for command, description, section, aliases in COMMAND_INTENTS:
        if command in exclude_commands:
            continue
        for candidate in (command, *aliases):
            target = _normalize_command_intent(candidate)
            score = (
                1.0
                if normalized == target
                else 0.9
                if min(len(normalized), len(target)) >= 2
                and (normalized in target or target in normalized)
                else SequenceMatcher(None, normalized, target).ratio()
            )
            if best is None or score > best[0]:
                best = (score, command, description, section)
    if best is None or best[0] < min_score:
        return None
    return best[1], best[2], best[3]


# 高频口语短句直接映射为标准指令，只在被 @ 或私聊且精确匹配短句时生效，避免抢走正常聊天。
COLLOQUIAL_COMMAND_ALIASES: dict[str, str] = {
    "抽签": "今日奶运",
    "抽个签": "今日奶运",
    "抽奶签": "今日奶运",
    "算命": "今日奶运",
    "今日运势": "今日奶运",
    "看看运势": "今日奶运",
    "测运势": "今日奶运",
    "开盲盒": "奶家族盲盒",
    "抽盲盒": "奶家族盲盒",
    "开个盲盒": "奶家族盲盒",
    "抽个盲盒": "奶家族盲盒",
    "看奶家族": "奶家族图鉴",
    "收集册": "奶家族图鉴",
    "剪影": "猜剪影",
    "玩剪影": "猜剪影",
    "奶家族决斗": "大乱斗",
    "来场乱斗": "大乱斗",
    "记本本": "入典",
    "看黑历史": "随机入典",
    "看名场面": "随机入典",
    "配对": "奶家人配对",
    "找搭子": "奶家人配对",
    "今日搭子": "奶家人配对",
    "抽搭子": "奶家人配对",
    "捞瓶子": "找漂流瓶",
    "捡瓶子": "找漂流瓶",
    "捡漂流瓶": "找漂流瓶",
    "捞个瓶子": "找漂流瓶",
    "来张图": "随机奶图",
    "来张奶龙": "随机奶图",
    "来张奶蛙": "随机奶图",
    "发张奶图": "随机奶图",
    "发奶图": "随机奶图",
    "看图鉴": "奶龙图鉴",
    "图库": "奶龙图鉴",
    "奶图列表": "奶龙图鉴",
    "换名字": "求赐名",
    "换个名": "求赐名",
    "赐名": "求赐名",
    "随机取名": "求赐名",
    "看年报": "年度报告",
    "年报": "年度报告",
    "年度总结": "年度报告",
    "我的年报": "年度报告",
    "群年报": "群年度报告",
    "群年度总结": "群年度报告",
    "随机语录": "语录",
    "来句语录": "语录",
    "热门梗": "热梗",
    "最近的梗": "热梗",
    "来张表情包": "随机梗图",
    "做个表情包": "随机梗图",
    "来个梗图": "随机梗图",
    "表情包梗图": "随机梗图",
}
ZERO_ARG_MILK_TEXT_SAMPLES = (
    "鸡腿拿来！",
    "我是奶龙！",
    "今天摸鱼",
    "笑得肚子疼",
    "干饭第一名",
)
ZERO_ARG_SPEECH_SAMPLES: dict[str, tuple[str, ...]] = {
    "nailong": (
        "我是奶龙，我才是奶龙！今天的鸡腿都是我的！",
        "干啥啥不行，干饭第一名，鸡腿快端上来！",
        "我的大肚肚真的很酷酷，快夸我两句！",
        "今夜星光闪闪，我爱你的心满满，我的特长是卖萌！",
        "小七别藏零食啦，奶龙的鼻子比雷达还灵！",
        "拍拍大肚肚，烦恼统统弹飞，今天也要开心干饭！",
        "社会我龙哥，霸气侧漏，谁不服咱俩比比谁吃得多！",
        "奶龙天线信号满格，检测到本群今天含奶量严重超标！",
        "暴暴龙又来找茬？哼，看我一个圆肚肚把他弹回老家！",
        "别卷啦别卷啦，先跟着奶龙去吃顿热乎的大餐吧！",
    ),
    "naiwa": (
        "哦齁齁齁哈哈哈哈，今天也要在荷叶上躺平！",
        "别催了别催了，奶蛙刚扣完篮正在歇着呢！",
        "呱！池塘前排荷叶给你留好了，有空过来一起吃瓜！",
        "西格玛奶蛙从不回头看爆炸，只管优雅地斜眼看世界呱！",
        "听见好笑的事就大声笑出来，奶蛙陪你笑到下班！",
        "下雨听雨，天晴晒背，今天荷塘不考核蛙跳，安心摸鱼呱！",
        "奶龙负责在食堂抢鸡腿，奶蛙负责在群里给大家捧场呱！",
        "小蹦一下就能过关，今天不用跳得最远，落地稳就行呱！",
        "池塘水波平静，奶蛙已经开启低功耗省电模式啦！",
        "哦齁齁齁，今天群里谁最会整活，奶蛙先给你鼓个掌！",
    ),
}


def normalize_colloquial_command(text: str) -> str:
    """剥离不可见字符与单个前导 / 并将高频短口语归一化为标准指令，减轻飞书与 QQ 背指令负担。"""
    stripped = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text).strip()
    if stripped != text:
        text = stripped
    if stripped.startswith("/") and not stripped.startswith("//"):
        stripped = stripped[1:].strip()
        text = stripped
    if not stripped or len(stripped) > 12:
        return text
    cleaned = re.sub(r"^(?:帮我|给我|我想|来个|请)", "", stripped)
    cleaned = re.sub(r"[！!。？?~～\s]+$", "", cleaned)
    return COLLOQUIAL_COMMAND_ALIASES.get(cleaned, text)


def format_help_message(
    report_time: time,
    *,
    platform: str = "feishu",
    allow_proactive: bool = False,
    speech_enabled: bool = False,
    section: str | None = None,
) -> str:
    """默认展示分类目录，指定分类时只展示对应命令。"""
    qq = platform == "qq"
    intro = (
        "奶蛙玩法\nQQ群里先 @我，私聊直接发。"
        if qq else "奶龙玩法\n群聊先 @我，私聊直接发。"
    )
    image_note = (
        "发图或回复图片时 @机器人。识别后会显示结果；QQ 表情需要先保存成图片。"
        if qq else
        "群里直接发图或表情。识别为奶龙或奶蛙后，机器人会接一张同类奶图。"
    )
    family_note = (
        "发送「接奶」或「奶家人」，随机领一张奶图。"
        if qq else "@我和群友：查看奶名；给 @群友 求赐名：替对方随机换名。"
    )
    report_note = (
        "仅支持手动查询，不自动播报。"
        if qq else f"每天 {report_time.strftime('%H:%M')} 自动播报。"
    )
    generator_note = "QQ 返回静态 PNG。" if qq else "飞书支持动态 GIF。"
    avatar_note = (
        "奶龙化 / 奶蛙化\n"
        "发送图片时附带指令，或回复一张图片发送指令，生成对应头像框。"
        if qq else
        "奶龙化 @群友 / 奶蛙化 @群友\n"
        "自动读取群友头像并套入对应头像框；不 @群友时处理自己的头像。"
    )
    video_note = "视频还需要通过 QQ 审核。" if qq else ""
    speech_section = (
        "奶龙说 你好 / 奶蛙说 你好 / 奶娘说 你好：用对应声音读出台词，最多 200 字。\n"
        "奶蛙大笑：直接播放奶蛙笑声。"
        if speech_enabled else "当前未启用语音功能。"
    )
    sections = {
        "奶名": (
            "取奶名 奶狗\n"
            "把「奶狗」换成你想要的名字。自选奶名每 7 天可以成功一次。\n\n"
            "求赐名\n"
            "随机换一个奶名，不限次数。\n\n"
            f"{'接奶 / 奶家人' if qq else '查看群友奶名'}\n"
            f"{family_note}"
            "\n\n奶家人配对\n"
            "从本群已登记成员里抽一位搭子，返回对方头像、双方奶名和今日默契度。当天固定。\n"
            "配对换一个：每天可成功换一次。\n\n"
            "奶CP榜 / 我的奶族谱 / 我和 @群友 缘分\n"
            "查看本群奶家人关系网、个人常配搭子与双人历史缘分。"
        ),
        "奶签": (
            "今日奶运\n"
            "抽取今天的奶签，并附一条今日语录。同一天结果不变，第二天零点更新。\n\n"
            "语录 / 语录 关键词\n"
            f"从 {len(ABSTRACT_QUOTES)} 条语录档案或梗Wiki人物语录中随机抽取。\n\n"
            "黑flux / 黑flux 主题\n"
            "随机来一句奶龙毒舌黑 Flux 吐槽；可指定 身份 / 误报 / 重复 / 范围，或发「黑flux 列表」。\n\n"
            "奶签收藏册\n"
            f"查看已经抽到的签面、套装和连签徽章。签面共 {len(FORTUNE_FACES)} 张。\n\n"
            "奶签历史 2\n"
            "查看历史奶签；末尾数字是页码。\n\n"
            "奶签详情 2026-11-04\n"
            "查看指定日期收藏的奶签，日期按「年-月-日」填写。"
        ),
        "识图": (
            f"{'识图与接奶' if qq else '自动接奶'}\n"
            f"{image_note}\n\n"
            "@我识图\n"
            "发图时 @机器人，或者回复一张图再 @机器人。机器人会返回分类、奶含量和稀有度。\n\n"
            "随机奶图 / 来张奶图\n"
            "随机领取一张奶龙或奶蛙图片。\n\n"
            "标怪图 / 取消怪图\n"
            "先回复一张已识别的图片，再发送对应指令，把它加入或移出怪图池。\n\n"
            "纠正为奶龙 / 纠正为奶蛙 / 纠正为其他\n"
            "先回复原图，再发送正确分类。\n\n"
            "奶龙图鉴\n"
            "查看最近收录的奶图。\n\n"
            "HDR奶图\n"
            "获取一张静态高亮奶图。亮度效果取决于客户端和屏幕。\n\n"
            "#奶龙 / #奶蛙 / #话题\n"
            f"@机器人后发送话题。搜到抖音视频后返回链接。{video_note}"
        ),
        "表情": (
            "找图 一只很无语的奶蛙\n"
            "按角色、情绪和场景搜索，优先返回最贴合的一张图。\n\n"
            "换一张 / 更阴阳怪气一点\n"
            "15 分钟内继续找图，同一轮不重复；调整语气时保留原话题。\n\n"
            "收藏这张 / 我的表情 / 发表情 12\n"
            "收藏最近的找图结果或回复的图片，按收藏编号重发。\n\n"
            "不贴切 / 取消收藏 12\n"
            "排除当前查询下不合适的结果，或移除收藏；只影响你在当前聊天的记录。\n\n"
            "表情信息\n"
            "回复一张已收录图片，查看 Aily 或人工生成的描述。\n\n"
            "标注表情 一只奶蛙翻白眼\n"
            "回复图片后修改描述，后续搜索立即生效。\n\n"
            + (
                ""
                if qq else
                "自动打标\n"
                "新收录的飞书图片会自动调用 Aily 生成描述，无需额外指令。\n\n"
                "表情标注台\n"
                "打开 Web 图库和多维表格审核台，查看全部素材与标注状态。\n\n"
            )
            + "查梗 关键词 / 热梗\n"
            "查询本地梗百科缓存；未命中时再查询公开百科。\n\n"
            "补全表情描述 / 刷新梗库\n"
            "补齐旧图库描述，或立即更新梗和人物语录。"
        ),
        "游戏": (
            "奶家族盲盒 / 奶家族图鉴 / 图鉴榜 / 送盲盒 @群友 奶水豚\n"
            "随机抽 65 位奶家族角色（标记首次解锁与全群首发），查看个人 65 格图鉴收集墙，重复款可送给群友。\n\n"
            "猜剪影 / 公布剪影答案 / 剪影榜\n"
            "把奶家族立绘变成纯黑剪影抢答角色名，答对加分并解锁该角色图鉴。\n\n"
            "大乱斗 @群友 / 抢鸡腿 @群友 / 鸡腿榜\n"
            "派出你的奶家族角色进行 3 回合抽象技能对决，赢取虚拟鸡腿冲击群富豪榜。\n\n"
            "猜图\n"
            + (
                "开始一局盲盒猜图。群里 @我后发「奶龙」「奶蛙」或「其他」抢答。\n\n"
                if qq else
                "开始一局盲盒猜图。直接发送「奶龙」「奶蛙」或「其他」抢答。\n\n"
            )
            + "公布答案\n"
            "结束当前回合并显示正确答案。\n\n"
            "猜图榜\n"
            "查看本群猜图积分排行。\n\n"
            + "奶龙猎人榜\n"
            "查看奶图首发收录排行。"
            + ("\n\n扔漂流瓶 加一句话\n"
               "把这句话匿名扔进瓶池，等别人随机捡到。\n"
               "发「找漂流瓶」，点「拾取漂流瓶」打开，也可以在卡片里留言。\n"
               "私聊发「我的漂流瓶」查看自己扔出的瓶子和留言。\n"
               "私聊偶尔会收到漂流瓶，可以发「取消订阅漂流瓶」关闭。"
               if not qq else
               "\n\n扔漂流瓶 加一句话\n"
               "把一句话扔进瓶子里，等别人捡到。\n"
               "发「找漂流瓶」捞瓶，按提示发「拾取漂流瓶 编号」打开并留言。\n"
               "在原会话发「我的漂流瓶」查看状态和留言。")
        ),
        "创作": (
            "入典 / 记小本本 / 随机入典 / 入典榜\n"
            "回复群友发言发「入典」（或直接发「入典 @群友 原话」），生成带印章与奶龙锐评的典中典海报；发「随机入典」随时翻群聊黑历史。\n\n"
            "随机梗图 / 奶龙梗图 / 奶蛙梗图\n"
            "随机挑一张真实奶图配上简短搞笑文案，直接生成表情包梗图；也可发「配字 你的文案」或回复图片发「配梗」。\n\n"
            "奶峰生成器 鸡腿拿来！\n"
            "制作奶龙文字图（加 `--底图 奶图` 可叠在真实奶图上；直接发「奶峰生成器」会随机出一张奶图梗图）。\n\n"
            "奶蛙字 笑得肚子疼\n"
            "制作奶蛙文字图。把「笑得肚子疼」换成你要写的内容。\n\n"
            f"{avatar_note}\n\n"
            "奶峰生成器 帮助\n"
            f"查看配色、底图、头像、动作等高级参数。文字最多 60 字、四行。{generator_note}\n\n"
            "像素奶图 / 回复图片 像素化\n"
            "把回复的图片或随机奶图转成彩色像素字符消息（可加列数，如「像素化 24」）。\n\n"
            "高斯泼溅 / 回复图片 伪3d / 高斯点云\n"
            f"把回复的图片或随机奶图转成伪 3D 高斯泼溅效果（默认保留完整表情并叠加粒子光晕，加「点云」生成纯点云版；{generator_note}）。"
            + (
                ""
                if qq else
                "\n\n奶蛙大赛 / 推广活动 / 创作灵感 / 登记作品 / 冠名播放\n"
                "查看第一届奶蛙创作大赛赛道与倒计时、抽脑洞选题、登记作品上墙，优质作品支持群内冠名播放与定时轮播。"
            )
        ),
        "语音": (
            "奶龙说 你好\n"
            "把「你好」换成台词，用奶龙声音朗读。\n\n"
            "奶蛙说 你好\n"
            "把「你好」换成台词，用奶蛙声音朗读。\n\n"
            "奶娘说 你好\n"
            "把「你好」换成台词，用奶娘声音朗读。\n\n"
            "语音冷暴力 / 语音夸夸 / 语音喊人 @群友 事由\n"
            "可用奶龙/奶蛙/奶娘语音阴阳冷暴力、花式夸夸或催群友干活。\n\n"
            "奶图配音\n"
            "随机发一张奶图并配对应角色语音（也可回复指定图片配音，或指定奶龙配音/奶蛙配音）。\n\n"
            "奶蛙大笑\n"
            "直接播放奶蛙笑声。台词最多 200 字。"
            if speech_enabled else speech_section
        ),
        "设置": (
            "今日含奶量\n"
            f"查看本群今天的识图和收录统计。{report_note}\n\n"
            "安静一点\n"
            "关闭本群的随机奶图和抖音视频主动推送。\n\n"
            "开始说话\n"
            "恢复本群的主动推送。\n\n"
            "初始化\n"
            "登记当前群成员，并扫描近期历史消息里的表情包。"
        ),
    }
    if section in sections:
        footer = (
            "\n\n输入 / 可从指令面板一键点选，或发送「help」返回目录。"
            if qq else ""
        )
        return f"{intro}\n\n{section}\n\n{sections[section]}{footer}"
    categories = " / ".join(HELP_SECTION_ALIASES)
    if qq:
        quick_lines = [
            "快捷入口",
            "每日抽签：/今日奶运 · /奶家族盲盒 · /猜图",
            "发图配对：/随机梗图 · /随机奶图 · /奶家人配对",
        ]
        if speech_enabled:
            quick_lines.append("奶家语音：/奶蛙大笑 · /奶图配音 · 奶蛙说 你好")
        quick_block = "\n".join(quick_lines)
        return (
            f"{intro}\n\n"
            f"{quick_block}\n\n"
            f"选择分类\n{categories}\n\n"
            "输入 / 可直接从指令面板点选；发送「help 奶名」「help 语音」查看详细玩法。"
        )
    return (
        f"{intro}\n\n"
        f"选择分类\n{categories}\n\n"
        "点击下方分类按钮查看详情。"
    )


def build_qq_help_buttons(
    section: str | None = None,
    *,
    speech_enabled: bool = False,
) -> tuple[tuple[tuple[str, str, bool], ...], ...]:
    """为 QQ 帮助目录与各分类页生成指令按钮（满足 QQ 每行最多 5 个、最多 5 行限制）。"""
    all_sections = tuple(HELP_SECTION_ALIASES)
    if section not in HELP_SECTION_ALIASES:
        return (
            tuple((name, f"help {name}", True) for name in all_sections[:4]),
            tuple((name, f"help {name}", True) for name in all_sections[4:8]),
            (
                ("今日奶运", "今日奶运", True),
                ("随机奶图", "随机奶图", True),
                ("奶家族盲盒", "奶家族盲盒", True),
                ("找漂流瓶", "找漂流瓶", True),
            ),
        )
    section_rows: dict[str, tuple[tuple[tuple[str, str, bool], ...], ...]] = {
        "奶名": (
            (("求赐名", "求赐名", True), ("奶家人配对", "奶家人配对", True), ("接奶", "接奶", True)),
            (("取奶名…", "取奶名 ", False), ("奶CP榜", "奶CP榜", True), ("我的奶族谱", "我的奶族谱", True)),
        ),
        "奶签": (
            (("今日奶运", "今日奶运", True), ("奶签收藏册", "奶签收藏册", True), ("奶签历史", "奶签历史", True)),
            (("随机语录", "语录", True), ("搜语录…", "语录 ", False)),
        ),
        "识图": (
            (("随机奶图", "随机奶图", True), ("奶龙图鉴", "奶龙图鉴", True), ("HDR奶图", "HDR奶图", True)),
            (("搜#奶龙", "#奶龙", True), ("搜#奶蛙", "#奶蛙", True)),
        ),
        "表情": (
            (("找图…", "找图 ", False), ("换一张", "换一张", True), ("我的表情", "我的表情", True)),
            (("热梗", "热梗", True), ("查梗…", "查梗 ", False)),
        ),
        "游戏": (
            (
                ("猜图", "猜图", True),
                ("猜图榜", "猜图榜", True),
                ("奶家族盲盒", "奶家族盲盒", True),
                ("奶龙猎人榜", "奶龙猎人榜", True),
            ),
            (
                ("找漂流瓶", "找漂流瓶", True),
                ("扔漂流瓶…", "扔漂流瓶 ", False),
                ("我的漂流瓶", "我的漂流瓶", True),
            ),
        ),
        "创作": (
            (
                ("随机梗图", "随机梗图", True),
                ("奶蛙梗图", "奶蛙梗图", True),
                ("奶峰生成器…", "奶峰生成器 ", False),
                ("配字…", "配字 ", False),
            ),
            (
                ("奶蛙字…", "奶蛙字 ", False),
                ("高斯泼溅", "高斯泼溅", True),
                ("像素奶图", "像素奶图", True),
            ),
        ),
        "语音": (
            (
                (("奶蛙大笑", "奶蛙大笑", True), ("奶图配音", "奶图配音", True)),
                (
                    ("奶龙说…", "奶龙说 ", False),
                    ("奶蛙说…", "奶蛙说 ", False),
                    ("奶娘说…", "奶娘说 ", False),
                ),
            )
            if speech_enabled
            else ((("奶蛙大笑", "奶蛙大笑", True),),)
        ),
        "设置": (
            (
                ("今日含奶量", "今日含奶量", True),
                ("安静一点", "安静一点", True),
                ("开始说话", "开始说话", True),
            ),
        ),
    }
    index = all_sections.index(section)
    others = [name for name in (*all_sections[index + 1:], *all_sections[:index])][:3]
    nav_row = (("返回目录", "help", True), *((name, f"help {name}", True) for name in others))
    return (*section_rows[section], nav_row)


def _help_navigation(selected: str | None) -> list[dict[str, Any]]:
    labels = ("全部", *HELP_SECTION_ALIASES)
    rows: list[dict[str, Any]] = []
    for start in range(0, len(labels), 3):
        columns = []
        for label in labels[start:start + 3]:
            section = None if label == "全部" else label
            active = selected == section
            columns.append({
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "elements": [{
                    "tag": "button",
                    "type": "primary" if active else "default",
                    "size": "medium",
                    "width": "fill",
                    "text": {
                        "tag": "plain_text",
                        "content": label,
                        "text_align": "center",
                    },
                    "behaviors": [{
                        "type": "callback",
                        "value": {"action": "help_section", "section": section or ""},
                    }],
                }],
            })
        rows.append({
            "tag": "column_set",
            "flex_mode": "trisect",
            "horizontal_spacing": "8px",
            "columns": columns,
        })
    return rows


def build_help_card(text: str, *, section: str | None = None) -> dict[str, Any]:
    """帮助卡通过分类按钮切换内容，减少命令输入。"""
    navigation = _help_navigation(section)
    elements = list(navigation) if section else []
    for index, paragraph in enumerate(text.split("\n\n")):
        lines = paragraph.splitlines()
        if index and lines:
            lines[0] = f"**{lines[0]}**"
        content = "\n".join(lines)
        content = re.sub(r"^([^：\n]{1,32})：", r"**\1**：", content, flags=re.MULTILINE)
        elements.append({"tag": "markdown", "content": content})
    if not section:
        elements.extend(navigation)
    return {
        "schema": "2.0",
        "config": {"enable_forward": True, "summary": {"content": "奶龙玩法"}},
        "header": {
            "title": {
                "tag": "plain_text",
                "content": f"奶龙玩法 · {section}" if section else "奶龙玩法",
            },
            "template": "yellow",
        },
        "body": {"vertical_spacing": "12px", "elements": elements},
    }


def format_catalog_caption(stats: CatalogStats, shown: int) -> str:
    return (
        f"共收录 {stats.total} 张：奶龙 {stats.nailong} · 奶蛙 {stats.naiwa}。"
        f"今日新增 {stats.today_new} 张，"
        f"当前展示最近 {shown} 张。"
    )


def build_catalog_post(
    assets: list[AssetRecord],
    image_keys: list[str],
    stats: CatalogStats,
) -> dict[str, Any]:
    if len(assets) != len(image_keys):
        raise ValueError("Catalog assets and image keys must have the same length")

    rows: list[list[dict[str, str]]] = [
        [{"tag": "text", "text": format_catalog_caption(stats, len(assets))}]
    ]
    for asset, image_key in zip(assets, image_keys, strict=True):
        display_label = DISPLAY_LABELS[asset.label]
        rows.append([{"tag": "img", "image_key": image_key}])
        caption = f"#{asset.id:04d} · {display_label} · 出现 {asset.seen_count} 次"
        # 有首发人署名的新图才加这一句；老库存量图没有署名，保持原样不加。
        if asset.discoverer_name:
            caption += f" · 首发：{asset.discoverer_name}"
        rows.append([{"tag": "text", "text": caption}])
    return {"zh_cn": {"title": "奶龙图鉴", "content": rows}}


def format_chain_caption(observation: ObservationRecord) -> str:
    if observation.asset.label == "nailong":
        if observation.is_new_asset and observation.asset.origin == "collected":
            return f"奶龙接上了，新收录图鉴 #{observation.asset.id:04d}。"
        return "奶龙接上了。"
    return "奶蛙接上了。"


def format_existing_observation(
    observation: ObservationRecord,
    prediction: Prediction,
) -> str:
    if observation.asset.corrected:
        display_label = DISPLAY_LABELS[observation.asset.label]
        return f"这张图已经确认是{display_label}，图鉴编号 #{observation.asset.id:04d}。"
    return format_prediction(prediction)


def parse_chain_weights(value: str) -> tuple[int, ...]:
    try:
        weights = tuple(int(item.strip()) for item in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("chain weights must be integers: similar,weird,random") from exc
    if len(weights) != 3 or any(weight < 0 for weight in weights) or not any(weights):
        raise argparse.ArgumentTypeError("chain weights require three nonnegative values with a positive total")
    return weights


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run image classifier bot adapters")
    parser.add_argument(
        "--bots-config",
        type=Path,
        default=Path(os.environ["BOT_ADAPTERS_CONFIG"])
        if os.getenv("BOT_ADAPTERS_CONFIG")
        else None,
        help="TOML file containing [[bots]] adapter instances; defaults to legacy Feishu.",
    )
    parser.add_argument(
        "--model",
        type=Path,
        default=Path(os.getenv("MODEL_PATH", "artifacts/model.pt")),
    )
    parser.add_argument("--device", default=os.getenv("MODEL_DEVICE", "cpu"))
    parser.add_argument(
        "--milk-model",
        type=Path,
        default=Path(os.environ["MILK_MODEL_PATH"]) if os.getenv("MILK_MODEL_PATH") else None,
        help="Verified milk-priority release manifest; shares classification and Doubao filtering.",
    )
    parser.add_argument(
        "--doubao-model",
        type=Path,
        default=Path(os.getenv("DOUBAO_MODEL_PATH"))
        if os.getenv("DOUBAO_MODEL_PATH")
        else None,
        help="Optional standalone Doubao presence detector checkpoint.",
    )
    parser.add_argument(
        "--doubao-threshold",
        type=float,
        default=(
            float(os.environ["DOUBAO_MODEL_THRESHOLD"])
            if os.getenv("DOUBAO_MODEL_THRESHOLD")
            else None
        ),
        help="Override the Doubao detector's checkpoint threshold.",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=Path(os.getenv("BOT_STATE_DIR", "runtime")),
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=float(os.environ["MODEL_THRESHOLD"]) if os.getenv("MODEL_THRESHOLD") else None,
    )
    parser.add_argument(
        "--chain-weights", type=parse_chain_weights,
        default=os.getenv("BOT_CHAIN_WEIGHTS", "20,40,30"),
        help="Relative weights for similar,weird,random image chaining.",
    )
    parser.add_argument(
        "--feishu-emoji-ids-file",
        type=Path,
        default=os.getenv("NAILONG_FEISHU_EMOJI_IDS_FILE") or None,
        help="JSON mapping of emoji names to Feishu enterprise emoji IDs.",
    )
    parser.add_argument(
        "--chain-top-k", type=int, default=int(os.getenv("BOT_CHAIN_TOP_K", "5")),
    )
    parser.add_argument(
        "--chain-min-similarity", type=float,
        default=float(os.getenv("BOT_CHAIN_MIN_SIMILARITY", "0.55")),
    )
    parser.add_argument(
        "--daily-report-time",
        type=parse_daily_report_time,
        default=parse_daily_report_time(
            os.getenv(
                "DAILY_REPORT_TIME",
                DEFAULT_DAILY_REPORT_TIME.strftime("%H:%M"),
            )
        ),
    )
    parser.add_argument(
        "--catalog-document-id",
        default=os.getenv("CATALOG_DOCUMENT_ID") or None,
    )
    parser.add_argument(
        "--catalog-section-block-id",
        default=os.getenv("CATALOG_SECTION_BLOCK_ID") or None,
    )
    parser.add_argument(
        "--catalog-baseline-asset-ids",
        type=parse_asset_ids,
        default=parse_asset_ids(os.getenv("CATALOG_BASELINE_ASSET_IDS", "")),
    )
    parser.add_argument(
        "--catalog-sync-retry-seconds",
        type=int,
        default=int(
            os.getenv(
                "CATALOG_SYNC_RETRY_SECONDS",
                str(DEFAULT_CATALOG_SYNC_RETRY_SECONDS),
            )
        ),
    )
    parser.add_argument(
        "--random-push-probability",
        type=float,
        default=float(
            os.getenv(
                "RANDOM_PUSH_PROBABILITY",
                str(DEFAULT_RANDOM_PUSH_PROBABILITY),
            )
        ),
    )
    parser.add_argument(
        "--random-push-cooldown-seconds",
        type=int,
        default=int(
            os.getenv(
                "RANDOM_PUSH_COOLDOWN_SECONDS",
                str(DEFAULT_RANDOM_PUSH_COOLDOWN_SECONDS),
            )
        ),
    )
    parser.add_argument(
        "--douyin-cookie-file",
        type=Path,
        default=Path(os.getenv("DOUYIN_COOKIE_FILE"))
        if os.getenv("DOUYIN_COOKIE_FILE")
        else None,
        help="Path to a private browser-exported Douyin cookie JSON file.",
    )
    parser.add_argument(
        "--douyin-search-keywords",
        type=parse_douyin_search_keywords,
        default=parse_douyin_search_keywords(
            os.getenv("DOUYIN_SEARCH_KEYWORDS", ",".join(SEARCH_KEYWORDS))
        ),
        help="Comma-separated Douyin topics. A leading # is optional.",
    )
    parser.add_argument(
        "--xiaohongshu-cookie-file", type=Path,
        default=Path(os.environ["XIAOHONGSHU_COOKIE_FILE"])
        if os.getenv("XIAOHONGSHU_COOKIE_FILE") else None,
        help="Private browser-exported Xiaohongshu cookie JSON for shared note parsing.",
    )
    parser.add_argument(
        "--douyin-search-cache-seconds",
        type=int,
        default=int(
            os.getenv(
                "DOUYIN_SEARCH_CACHE_SECONDS",
                str(DEFAULT_DOUYIN_SEARCH_CACHE_SECONDS),
            )
        ),
    )
    parser.add_argument(
        "--douyin-video-push-probability",
        type=float,
        default=float(
            os.getenv(
                "DOUYIN_VIDEO_PUSH_PROBABILITY",
                str(DEFAULT_DOUYIN_VIDEO_PUSH_PROBABILITY),
            )
        ),
    )
    parser.add_argument(
        "--douyin-video-push-window-seconds",
        type=int,
        default=int(
            os.getenv(
                "DOUYIN_VIDEO_PUSH_WINDOW_SECONDS",
                str(DEFAULT_DOUYIN_VIDEO_PUSH_WINDOW_SECONDS),
            )
        ),
    )
    parser.add_argument(
        "--douyin-video-push-max-per-window",
        type=int,
        default=int(
            os.getenv(
                "DOUYIN_VIDEO_PUSH_MAX_PER_WINDOW",
                str(DEFAULT_DOUYIN_VIDEO_PUSH_MAX_PER_WINDOW),
            )
        ),
    )
    parser.add_argument(
        "--random-push-hdr-probability",
        type=float,
        default=float(os.getenv("RANDOM_PUSH_HDR_PROBABILITY", str(DEFAULT_HDR_PROBABILITY))),
    )
    parser.add_argument(
        "--milk-image-generator-open-id",
        default=os.getenv("MILK_IMAGE_GENERATOR_OPEN_ID") or None,
        help="Optional Feishu open_id of the image bot to mention after a public milk-name lookup.",
    )
    parser.add_argument(
        "--milk-image-generator-name",
        default=os.getenv("MILK_IMAGE_GENERATOR_NAME", "神笔奶良"),
        help="Feishu group-member name used to discover the image bot when no open_id is set.",
    )
    parser.add_argument(
        "--hdr-peak-nits",
        type=float,
        default=float(os.getenv("HDR_PEAK_NITS", str(DEFAULT_HDR_PEAK_NITS))),
    )
    args = parser.parse_args()
    try:
        validate_hdr_settings(args.random_push_hdr_probability, args.hdr_peak_nits)
    except ValueError as exc:
        parser.error(str(exc))
    if not 0 <= args.douyin_video_push_probability <= 1:
        parser.error("douyin video push probability must be between 0 and 1")
    if args.douyin_video_push_window_seconds <= 0:
        parser.error("douyin video push window seconds must be positive")
    if args.douyin_video_push_max_per_window <= 0:
        parser.error("douyin video push max per window must be positive")
    if args.douyin_search_cache_seconds <= 0:
        parser.error("douyin search cache seconds must be positive")
    if args.doubao_threshold is not None and not 0 < args.doubao_threshold < 1:
        parser.error("doubao threshold must be between 0 and 1")
    if args.chain_top_k < 1 or not 0 <= args.chain_min_similarity <= 1:
        parser.error("chain top-k must be positive; similarity must be between 0 and 1")
    return args


async def run_bot(args: argparse.Namespace) -> None:
    configs = load_adapter_configs(getattr(args, "bots_config", None))
    adapters: list[BotAdapter] = []
    tasks: list[asyncio.Task] = []
    index_task: asyncio.Task | None = None
    meme_sync_task: asyncio.Task | None = None
    speech_dispatcher: SpeechDispatcher | None = None
    inference_dispatcher: InferenceDispatcher | None = None
    work_scheduler: WorkScheduler | None = None
    try:
        # 先校验所有接入凭证，再加载一份共用模型，避免每个机器人重复占内存。
        # SDK 导入时捕获模块级事件循环；即使只有一个飞书实例，在运行中的
        # 主循环里才导入 SDK 也会捕获错误的 loop。每个飞书 SDK 固定放进子进程，
        # 由 worker 在 asyncio.run 前导入，模型和业务仍只在主进程加载一次。
        isolate_feishu = True
        for config in configs:
            adapters.append(create_adapter(config, isolate_feishu=isolate_feishu))
        if getattr(args, "milk_model", None):
            from ..classification.milk_runtime import MilkPriorityPredictor

            milk_predictor = MilkPriorityPredictor(
                args.milk_model, device=args.device, threshold=args.threshold,
                guard_threshold=args.doubao_threshold,
            )
            predictor = SerializedPredictor(milk_predictor)
            doubao_detector = SerializedPredictor(milk_predictor.doubao_detector)
        else:
            predictor = SerializedPredictor(NailongPredictor(
                args.model, device=args.device, threshold=args.threshold
            ))
            doubao_detector = (
                SerializedPredictor(DoubaoDetector(
                    args.doubao_model, device=args.device, threshold=args.doubao_threshold
                ))
                if args.doubao_model
                else None
            )
        store = BotStore(args.state_dir)
        store.export_sticker_quote_document()
        inference_dispatcher = InferenceDispatcher(predictor, doubao_detector)
        inference_dispatcher.start()
        work_scheduler = WorkScheduler({
            # 找图不能排在旧图库批量标注之后，避免等到 QQ 的被动回复窗口失效。
            "sticker_search": LaneConfig(
                concurrency=2,
                queue_capacity=4,
                timeout=30,
                overload_policy=OverloadPolicy.DEGRADE_TEXT,
            ),
            "annual_report": LaneConfig(
                concurrency=2,
                queue_capacity=64,
                timeout=45,
                overload_policy=OverloadPolicy.DEGRADE_TEXT,
                circuit_failure_threshold=5,
                circuit_reset_timeout=30,
            ),
            "background": LaneConfig(
                concurrency=2,
                queue_capacity=8,
                timeout=120,
                overload_policy=OverloadPolicy.DEGRADE_TEXT,
                circuit_failure_threshold=3,
                circuit_reset_timeout=60,
            ),
            "social": LaneConfig(
                concurrency=1,
                queue_capacity=2,
                timeout=180,
                overload_policy=OverloadPolicy.DEGRADE_TEXT,
                circuit_failure_threshold=3,
                circuit_reset_timeout=60,
            ),
            "initialization": LaneConfig(
                concurrency=1,
                queue_capacity=1,
                timeout=300,
                overload_policy=OverloadPolicy.DEGRADE_TEXT,
                circuit_failure_threshold=3,
                circuit_reset_timeout=60,
            ),
            "proactive": LaneConfig(
                concurrency=1,
                queue_capacity=1,
                timeout=60,
                overload_policy=OverloadPolicy.DROP,
                circuit_failure_threshold=3,
                circuit_reset_timeout=60,
            ),
        })
        await work_scheduler.start()
        chain_selector = ChainSelector(
            store, weights=getattr(args, "chain_weights", (20, 40, 30)),
            top_k=getattr(args, "chain_top_k", 5),
            min_similarity=getattr(args, "chain_min_similarity", 0.55),
        )
        speech_client = NailongSpeechClient.from_environment()
        sticker_describer = StickerDescriptionClient.from_environment()
        meme_knowledge = MemeKnowledgeClient.from_environment(args.state_dir)
        speech_dispatcher = SpeechDispatcher(speech_client) if speech_client else None
        if speech_dispatcher:
            speech_dispatcher.start()
        services = BackendServices(
            predictor, store, doubao_detector,
            inference_dispatcher=inference_dispatcher,
            work_scheduler=work_scheduler,
            speech_client=speech_client,
            speech_dispatcher=speech_dispatcher,
            chain_selector=chain_selector,
            sticker_describer=sticker_describer,
            meme_knowledge=meme_knowledge,
        )
        # 独立索引任务不参加接入实例的 gather；图库没准备好也能正常启动和随机接龙。
        index_task = asyncio.create_task(chain_selector.build_index(), name="chain-index")
        if meme_knowledge:
            async def meme_sync_loop() -> None:
                while True:
                    try:
                        result = await asyncio.to_thread(meme_knowledge.sync, store)
                        LOGGER.info(
                            "Meme knowledge synced memes=%d quotes=%d stale=%s",
                            result.memes,
                            result.quotes,
                            result.stale,
                        )
                    except Exception:
                        LOGGER.warning(
                            "Meme knowledge sync failed; local cache remains available",
                            exc_info=True,
                        )
                    await asyncio.sleep(6 * 60 * 60)

            meme_sync_task = asyncio.create_task(
                meme_sync_loop(),
                name="meme-knowledge-sync",
            )
        for config, adapter in zip(configs, adapters, strict=True):
            runtime_args = argparse.Namespace(**vars(args))
            if getattr(args, "bots_config", None):
                # 多实例配置中的文档同步由一个明确的飞书实例负责；
                # 不能把旧全局文档配置无意间复制给所有 QQ/飞书实例。
                runtime_args.catalog_document_id = config.catalog_document_id
                runtime_args.catalog_section_block_id = config.catalog_section_block_id
                # 企业表情 ID 只在对应租户可用，多实例时按机器人单独配置。
                runtime_args.feishu_emoji_ids_file = config.settings.get("emoji_ids_file")
            tasks.append(asyncio.create_task(
                run_adapter(runtime_args, adapter, services),
                name=f"bot:{config.instance_id}",
            ))
        await asyncio.gather(*tasks)
    finally:
        if index_task:
            index_task.cancel()
            await asyncio.gather(index_task, return_exceptions=True)
        if meme_sync_task:
            meme_sync_task.cancel()
            await asyncio.gather(meme_sync_task, return_exceptions=True)
        for task in tasks:
            task.cancel()
        # 一个实例异常退出时也必须收尾其余实例；重抛失败任务会跳过 close。
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if work_scheduler:
            await work_scheduler.close()
        if speech_dispatcher:
            await speech_dispatcher.close()
        if inference_dispatcher:
            await inference_dispatcher.close()
        if "meme_knowledge" in locals() and meme_knowledge:
            meme_knowledge.close()
        for adapter in adapters:
            try:
                await adapter.close()
            except Exception:
                LOGGER.exception("Adapter shutdown failed instance=%s", adapter.scope.instance_id)


def load_feishu_emoji_ids(path: str | Path | None) -> dict[str, str]:
    if not path:
        return {}
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(entries, dict) or not entries or any(
            not name.strip() or not isinstance(emoji_id, str)
            or not re.fullmatch(r"[0-9]+", emoji_id)
            for name, emoji_id in entries.items()
        ):
            raise ValueError("Expected a JSON object of names and numeric ID strings")
        return {name.strip(): emoji_id for name, emoji_id in entries.items()}
    except (OSError, ValueError):
        LOGGER.warning("Could not load Feishu enterprise emoji mapping")
        return {}


async def run_adapter(
    args: argparse.Namespace, channel: BotAdapter, services: BackendServices
) -> None:
    predictor = services.predictor
    doubao_detector = services.doubao_detector
    inference_dispatcher = services.inference_dispatcher
    if inference_dispatcher is None:
        raise RuntimeError("Inference dispatcher is not configured")
    store = services.store
    delivery = DeliveryGateway(channel)
    chat_send_counts: dict[str, int] = {}
    chat_message_locks: dict[str, asyncio.Lock] = {}

    @lru_cache(maxsize=512)
    def recent_mention_replies(chat_id: str) -> deque[str]:
        # 每个平台实例单独记已发出的台词，群消息锁保证同群按发送顺序更新。
        return deque(maxlen=48)

    @lru_cache(maxsize=512)
    def recent_blind_box_draws(chat_id: str) -> deque[str]:
        # 避免同群连续开盲盒短时间内反复抽到同一位奶家族成员。
        return deque(maxlen=12)

    open_silhouette_chats: set[str] = set()
    silhouette_lock = asyncio.Lock()
    silhouette_chat_locks: dict[str, asyncio.Lock] = {}
    silhouette_last_start_at: dict[str, float] = {}
    last_brawl_by_user: dict[tuple[str, str], float] = {}

    async def _sync_open_silhouette_chat(chat_id: str) -> None:
        still_open = await asyncio.to_thread(store.has_open_silhouette_round, chat_id=chat_id)
        if still_open:
            open_silhouette_chats.add(chat_id)
        else:
            open_silhouette_chats.discard(chat_id)

    def _format_silhouette_unlock_note(character: str, unlock) -> str:
        if unlock is None:
            return ""
        if unlock.is_group_first:
            return f"🏆 全群首发！✨ 首次解锁【{character}】（图鉴 {unlock.unlocked_total}/{unlock.total_characters}）"
        if unlock.is_first_time:
            return f"✨ 首次解锁【{character}】！（图鉴 {unlock.unlocked_total}/{unlock.total_characters}）"
        return f"♻️ 重复款（现持有 {unlock.draw_count} 只 · 图鉴 {unlock.unlocked_total}/{unlock.total_characters}）"

    async def _send_silhouette_puzzle(
        chat_id: str,
        *,
        initiator_id: str | None = None,
        initiator_name: str | None = None,
        reply_to: str | None = None,
    ) -> None:
        chat_lock = silhouette_chat_locks.setdefault(chat_id, asyncio.Lock())
        async with chat_lock:
            now_mono = time_module.monotonic()
            if now_mono - silhouette_last_start_at.get(chat_id, 0.0) < 5.0:
                if reply_to:
                    await delivery.send(
                        chat_id,
                        {"text": "剪影题刚发出来，别急着连开哦，等 5 秒再试～"},
                        {"reply_to": reply_to},
                    )
                return
            recent_draws = recent_blind_box_draws(chat_id)
            pool = [c for c in FAMILY_CHARACTERS if c not in recent_draws]
            chosen = secrets.choice(pool or FAMILY_CHARACTERS)
            round_, existing = await asyncio.to_thread(
                store.try_start_silhouette_round,
                chat_id=chat_id,
                character=chosen,
                stale_minutes=10,
            )
            if round_ is None and existing is not None:
                open_silhouette_chats.add(chat_id)
                if reply_to:
                    await delivery.send(
                        chat_id,
                        {
                            "text": (
                                f"本群第 #{existing.id} 题还在进行中哦！"
                                "请先在上方剪影卡片的输入框里作答，或点「公布本题答案」结束当前题～"
                            )
                        },
                        {"reply_to": reply_to},
                    )
                return
            assert round_ is not None
            recent_draws.append(round_.character)
            silhouette_last_start_at[chat_id] = now_mono
            open_silhouette_chats.add(chat_id)

            initiator_label = ""
            initiator_open_id: str | None = None
            if initiator_id:
                initiator_label, _ = await _resolve_user_label(initiator_id, initiator_name)
                if channel.scope.platform == "feishu":
                    initiator_open_id = channel.scope.raw("user", initiator_id)

            series = family_character_series(round_.character)
            _, rarity_label = family_character_rarity(round_.character)
            img_path = CARD_ASSET_DIR / "milk-family" / f"{round_.character}.png"
            puzzle_png = await asyncio.to_thread(
                render_silhouette_puzzle,
                img_path,
                hint_series=series,
                hint_rarity=rarity_label,
                round_no=round_.id,
            )
            prompt = (
                f"奶家族剪影猜猜看 #{round_.id} 开始！（共 {len(FAMILY_CHARACTERS)} 位成员）\n"
                f"线索：{series} · {rarity_label}\n"
                "请在卡片输入框输入角色名抢答，答对 +1 分并自动解锁该角色图鉴！"
            )
            if channel.scope.platform == "feishu":
                puzzle_key = await _upload_feishu_card_image(puzzle_png)
                card = build_silhouette_card(
                    round_id=round_.id,
                    series=series,
                    rarity_label=rarity_label,
                    image_key=puzzle_key,
                    state="open",
                    initiator_label=initiator_label,
                    initiator_open_id=initiator_open_id,
                )
                options = {"reply_to": reply_to} if reply_to else None
                sent = await delivery.send(
                    chat_id,
                    {"card": card, "fallback_text": prompt},
                    options,
                )
                if sent.success and sent.message_id:
                    await asyncio.to_thread(
                        store.bind_silhouette_card,
                        round_id=round_.id,
                        card_message_id=sent.message_id,
                        puzzle_image_key=puzzle_key or "",
                    )
                else:
                    await asyncio.to_thread(store.close_silhouette_round, round_id=round_.id)
                    await _sync_open_silhouette_chat(chat_id)
                    LOGGER.error("Failed to send silhouette puzzle card: %s", sent.error)
                return
            options = {"reply_to": reply_to} if reply_to else None
            sent = await delivery.send(
                chat_id,
                {"image": {"source": puzzle_png}, "caption": prompt},
                options,
            )
            if sent.success and sent.message_id:
                await asyncio.to_thread(
                    store.bind_silhouette_card,
                    round_id=round_.id,
                    card_message_id=sent.message_id,
                )

    async def _update_silhouette_card_after_settle(
        *,
        result,
        winner_label: str,
        winner_id: str,
        unlock_note: str,
    ) -> None:
        if channel.scope.platform != "feishu" or not result.card_message_id:
            return
        series = family_character_series(result.character)
        _, rarity_label = family_character_rarity(result.character)
        if result.first_correct:
            img_path = CARD_ASSET_DIR / "milk-family" / f"{result.character}.png"
            reveal_key = (
                await _upload_feishu_card_image(img_path.read_bytes())
                if img_path.is_file()
                else result.puzzle_image_key
            )
            card = build_silhouette_card(
                round_id=result.round_id,
                series=series,
                rarity_label=rarity_label,
                image_key=reveal_key or result.puzzle_image_key,
                state="solved",
                character=result.character,
                bio=describe_family_character(result.character),
                attempts=result.attempts,
                winner_label=winner_label,
                winner_open_id=channel.scope.raw("user", winner_id) if winner_id else None,
                score=result.score,
                unlock_note=unlock_note,
            )
            upd = await delivery.update_card(result.card_message_id, card)
            if not upd.success:
                LOGGER.warning("Failed to update solved silhouette card: %s", upd.error)
        elif not result.already_settled:
            card = build_silhouette_card(
                round_id=result.round_id,
                series=series,
                rarity_label=rarity_label,
                image_key=result.puzzle_image_key or None,
                state="open",
                attempts=result.attempts,
            )
            upd = await delivery.update_card(result.card_message_id, card)
            if not upd.success:
                LOGGER.warning("Failed to update open silhouette card: %s", upd.error)

    async def _handle_silhouette_card_submit(event: CardAction) -> None:
        raw_guess = event.form_value.get(SILHOUETTE_GUESS_FIELD)
        if not isinstance(raw_guess, str) or not event.chat_id or not event.operator_id:
            return
        raw_guess = raw_guess.strip()
        if not raw_guess:
            return
        operator_label, _ = await _resolve_user_label(event.operator_id)
        guess_char = match_family_character_guess(raw_guess, allow_short=True)
        chat_lock = silhouette_chat_locks.setdefault(event.chat_id, asyncio.Lock())
        async with chat_lock:
            bound = await asyncio.to_thread(
                store.silhouette_round_by_card, card_message_id=event.message_id,
            )
            # 题目已结束或网关重放历史回调时直接静默返回，绝不再向群里刷屏。
            if bound is None or bound.status != "open":
                return
            if guess_char is None:
                entry = f"{operator_label} 猜「{raw_guess[:16]}」— 奶家族里没找到这位哦"
                if entry in bound.attempts:
                    return
                attempts = await asyncio.to_thread(
                    store.record_silhouette_attempt,
                    round_id=bound.id,
                    entry=entry,
                )
                series = family_character_series(bound.character)
                _, rarity_label = family_character_rarity(bound.character)
                card = build_silhouette_card(
                    round_id=bound.id,
                    series=series,
                    rarity_label=rarity_label,
                    image_key=bound.puzzle_image_key or None,
                    state="open",
                    attempts=attempts,
                )
                upd = await delivery.update_card(event.message_id, card)
                if not upd.success:
                    LOGGER.warning("Failed to update silhouette card on invalid guess: %s", upd.error)
                return
            wrong_entry = f"{operator_label} 猜「{raw_guess}」— 不对哦"
            if guess_char != bound.character and wrong_entry in bound.attempts:
                return
            result = await asyncio.to_thread(
                store.settle_silhouette_round,
                chat_id=event.chat_id,
                guess=guess_char,
                sender_id=event.operator_id,
                display_name=operator_label,
                card_message_id=event.message_id,
                raw_guess=raw_guess,
            )
            await _sync_open_silhouette_chat(event.chat_id)
            if result is None or result.already_settled:
                return
            unlock_note = _format_silhouette_unlock_note(result.character, result.unlock)
            await _update_silhouette_card_after_settle(
                result=result,
                winner_label=operator_label,
                winner_id=event.operator_id,
                unlock_note=unlock_note,
            )
            if result.first_correct:
                LOGGER.info(
                    "Silhouette settled via card round_id=%d character=%s score=%d",
                    result.round_id,
                    result.character,
                    result.score,
                )
                note_suffix = f"\n{unlock_note}" if unlock_note else ""
                await delivery.send(
                    event.chat_id,
                    {
                        "text": (
                            f"🎉 {operator_label} 抢答对了第 #{result.round_id} 题！"
                            f"剪影正是【{result.character}】！\n"
                            f"剪影榜积分 +1（当前 {result.score} 分）{note_suffix}"
                        )
                    },
                    {"reply_to": event.message_id},
                )

    async def _handle_silhouette_card_reveal(event: CardAction, round_id: int | None) -> None:
        if not event.chat_id:
            return
        operator_label, _ = await _resolve_user_label(event.operator_id) if event.operator_id else ("群友", "群友")
        chat_lock = silhouette_chat_locks.setdefault(event.chat_id, asyncio.Lock())
        async with chat_lock:
            target = (
                await asyncio.to_thread(store.silhouette_round_by_id, round_id=round_id)
                if round_id is not None
                else await asyncio.to_thread(
                    store.silhouette_round_by_card, card_message_id=event.message_id,
                )
            )
            if target is None or target.status != "open":
                return
            await asyncio.to_thread(store.close_silhouette_round, round_id=target.id)
            await _sync_open_silhouette_chat(event.chat_id)
            series = family_character_series(target.character)
            _, rarity_label = family_character_rarity(target.character)
            img_path = CARD_ASSET_DIR / "milk-family" / f"{target.character}.png"
            reveal_key = (
                await _upload_feishu_card_image(img_path.read_bytes())
                if img_path.is_file()
                else target.puzzle_image_key
            )
            card = build_silhouette_card(
                round_id=target.id,
                series=series,
                rarity_label=rarity_label,
                image_key=reveal_key or target.puzzle_image_key,
                state="revealed",
                character=target.character,
                bio=describe_family_character(target.character),
                attempts=target.attempts,
                revealer_label=operator_label,
                revealer_open_id=channel.scope.raw("user", event.operator_id) if event.operator_id else None,
            )
            upd = await delivery.update_card(event.message_id, card)
            if not upd.success:
                LOGGER.warning("Failed to update revealed silhouette card: %s", upd.error)

    async def _upload_feishu_card_image(image_bytes: bytes) -> str | None:
        if channel.scope.platform != "feishu":
            return None
        try:
            url = await channel.image_url_for_analysis(image_bytes)
            if url:
                return urlsplit(url).path.rsplit("/", 1)[-1].removesuffix("~")
        except Exception:
            LOGGER.warning("Feishu card inline image upload unavailable")
        return None

    async def _fetch_avatar_bytes(user_id: str | None) -> bytes | None:
        if not user_id or not hasattr(channel, "resolve_avatar"):
            return None
        try:
            url = await channel.resolve_avatar(user_id)
            if not url:
                return None
            async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                return resp.content
        except Exception:
            return None

    async def _resolve_user_label(user_id: str, fallback: str | None = None) -> tuple[str, str]:
        """返回 (展示名/奶名优先, 原昵称)。"""
        record = await asyncio.to_thread(store.milk_name_for_user, user_id)
        real_name = (fallback or "").strip()
        if not real_name and record and record.original_name:
            real_name = record.original_name
        if not real_name:
            real_name = (await contact_resolver.resolve(user_id)) or "神秘奶友"
        label = record.milk_name if record else real_name
        return label, real_name

    _original_delivery_send = delivery.send
    _original_delivery_send_pair = delivery.send_pair

    async def _tracked_send(chat_id: str, content: dict[str, Any], options: dict[str, Any] | None = None):
        result = await _original_delivery_send(chat_id, content, options)
        chat_send_counts[chat_id] = chat_send_counts.get(chat_id, 0) + 1
        return result

    async def _tracked_send_pair(
        chat_id: str,
        first: dict[str, Any],
        second: dict[str, Any],
        options: dict[str, Any] | None = None,
    ):
        result = await _original_delivery_send_pair(chat_id, first, second, options)
        chat_send_counts[chat_id] = chat_send_counts.get(chat_id, 0) + 1
        return result

    delivery.send = _tracked_send  # type: ignore[method-assign]
    delivery.send_pair = _tracked_send_pair  # type: ignore[method-assign]

    def wrap_drift_bottle_card(card: dict[str, Any], bottle_id: int) -> dict[str, Any]:
        # 按瓶号固定横幅，保证原卡片被拾取后仍保留同一张。
        variant = "drift-bottle" if bottle_id % 2 else "drift-bottle-naiwa"
        return {
            "card": card,
            "card_banner": DRIFT_BOTTLE_BANNERS[variant],
        }

    drift_bottle = DriftBottleFeature(store, delivery, channel.scope, wrap_drift_bottle_card)
    speech_dispatcher = services.speech_dispatcher
    sticker_describer = services.sticker_describer
    if (
        channel.scope.platform == "feishu"
        and hasattr(channel, "image_url_for_analysis")
        and channel.image_url_for_analysis not in services.feishu_image_url_providers
    ):
        services.feishu_image_url_providers.append(channel.image_url_for_analysis)
    meme_knowledge = services.meme_knowledge
    responses = ResponseCoordinator(delivery, speech_dispatcher)
    detached_tasks: set[asyncio.Task] = set()
    chain_lock = asyncio.Lock()
    guess_lock = asyncio.Lock()
    contact_resolver = channel
    feishu_emoji_ids = (
        load_feishu_emoji_ids(getattr(args, "feishu_emoji_ids_file", None))
        if channel.scope.platform == "feishu" else {}
    )
    feishu_emoji_lookup = {name.casefold(): emoji_id for name, emoji_id in feishu_emoji_ids.items()}
    # 每个群上次主动推送的单调时钟时间，用于冷却；进程内存着即可，重启清零无妨。
    last_random_push: dict[str, float] = {}
    last_repeat: dict[str, float] = {}
    last_contest_showcase: dict[str, float] = {}
    # 原始平台身份只在进程内用于取头像；持久记录仍按哈希索引。
    family_member_ids: dict[str, dict[str, str]] = {}
    # 第三方生图机器人不属于奶家人，也不写入数据库；仅在当前进程记住其群内身份。
    milk_image_generator_ids: dict[str, str] = {}

    async def current_milk_name_options():
        """赐名前在写事务之外读取梗素材，避免在 SQLite 写锁里再开连接。"""
        titles = await asyncio.to_thread(store.meme_name_materials, limit=60)
        return partial(
            milk_name_options,
            meme_titles=(*titles, *MILK_NAME_MEME_SEEDS),
            meme_names=MILK_NAME_MEME_COMBINATIONS,
        )
    douyin_search_lock = asyncio.Lock()
    social_import_lock = asyncio.Lock()
    douyin_video_cache: dict[tuple[str, ...], tuple[float, list[DouyinVideo]]] = {}
    catalog_sync_event = asyncio.Event()
    catalog_sync_lock = asyncio.Lock()
    catalog_document: CatalogDocumentClient | None = None
    if bool(args.catalog_document_id) != bool(args.catalog_section_block_id):
        raise RuntimeError(
            "CATALOG_DOCUMENT_ID and CATALOG_SECTION_BLOCK_ID must be set together"
        )
    if args.catalog_document_id and args.catalog_section_block_id:
        catalog_document = channel.catalog_document(
            args.catalog_document_id, args.catalog_section_block_id
        )
        baseline_count = await asyncio.to_thread(
            store.mark_catalog_document_baseline,
            document_id=args.catalog_document_id,
            asset_ids=args.catalog_baseline_asset_ids,
        )
        LOGGER.info(
            "Catalog document sync enabled document_id=%s section_block_id=%s "
            "baseline_inserted=%d",
            args.catalog_document_id,
            args.catalog_section_block_id,
            baseline_count,
        )

    async def reply(message, text: str, *, in_thread: bool = False):
        options = {"reply_to": message.message_id}
        if in_thread:
            options["reply_in_thread"] = True
        result = await delivery.send(
            message.chat_id,
            {"text": text},
            options,
        )
        if not result.success:
            LOGGER.error("Failed to reply: %s", result.error)
        return result

    async def reply_card(
        message,
        card: dict[str, Any],
        fallback_text: str,
        *,
        in_thread: bool = False,
    ):
        is_feishu = channel.scope.platform == "feishu"
        if is_feishu:
            banner_variant, card_banner = choose_card_banner()
            card = build_banner_reply_card(
                card,
                mention_open_id=channel.scope.raw("user", message.sender_id),
                banner_variant=banner_variant,
            )
        options = {} if is_feishu else {"reply_to": message.message_id}
        if in_thread and not is_feishu:
            options["reply_in_thread"] = True
        content: dict[str, Any] = {"card": card, "fallback_text": fallback_text}
        if is_feishu:
            content["card_banner"] = card_banner
        result = await delivery.send(
            message.chat_id,
            content,
            options or None,
        )
        if result.success:
            return result
        LOGGER.error("Failed to reply with card: %s", result.error)
        # QQ 在适配层完成确定拒绝时的样式降级，不再重复发送或猜测未知错误。
        if channel.scope.platform == "qq":
            return result
        if result.error and result.error.code in {ErrorCode.TARGET_REVOKED, ErrorCode.SEND_TIMEOUT}:
            return result
        LOGGER.info("Falling back to plain-text reply after card send failure")
        if not is_feishu:
            return await reply(message, fallback_text, in_thread=in_thread)
        return await delivery.send(
            message.chat_id,
            {"text": fallback_text},
            None,
        )

    async def fortune_milk_name(message) -> str:
        """直接喊已登记的奶名；首次抽签分配一次，普通抽签不触发换名或额外发图。"""
        assigned = await asyncio.to_thread(store.milk_name_for_user, message.sender_id)
        if assigned is not None:
            return assigned.milk_name
        member = await asyncio.to_thread(store.milk_family_member, message.sender_id)
        display_name = (message.sender_name or (
            member.display_name if member else None
        ) or "").strip()
        name_known = bool(display_name and display_name not in LEGACY_NAME_FALLBACKS)
        original_name = display_name if name_known else "神秘奶友"
        assigned = await asyncio.to_thread(
            store.assign_milk_name, message.sender_id,
            original_name=original_name, milk_name=make_milk_name(original_name),
            name_options=await current_milk_name_options(), original_name_known=name_known,
            replace_existing=False,
        )
        return assigned.milk_name

    async def reply_milk_pair(message, *, reroll: bool = False) -> None:
        if message.chat_type != "group":
            await reply(message, "奶家人配对要在群里玩。")
            return
        ids = family_member_ids.setdefault(message.chat_id, {})
        try:
            members = await channel.get_chat_members(message.chat_id)
            await asyncio.to_thread(
                store.record_milk_family_members,
                [(member.id, member.name) for member in members],
                chat_id=message.chat_id,
            )
            ids.update({store.identity_hash(member.id): member.id for member in members})
        except Exception:
            LOGGER.warning("Pair member lookup unavailable; using registered members")
        own_name = await fortune_milk_name(message)
        pair = await asyncio.to_thread(
            store.daily_milk_pair, message.chat_id, message.sender_id,
            name_options=await current_milk_name_options(), reroll=reroll,
        )
        if pair is None:
            await reply(message, "本群还没有其他登记过的奶家人，喊个群友来冒泡吧。")
            return
        caption = (
            f"今日奶家人配对\n{own_name} × {pair['partner_name']}\n"
            f"今日默契度：{pair['compatibility']}%\n"
            "当天结果固定，发送「配对换一个」每天可换一次。"
        )
        if pair["notice"]:
            caption += f"\n{pair['notice']}"
        avatar = pair["avatar"]
        partner_id = ids.get(pair["partner_hash"])
        if channel.scope.platform == "feishu":
            columns = []
            for user_id, name in (
                (message.sender_id, own_name), (partner_id, pair["partner_name"]),
            ):
                elements = []
                if user_id:
                    elements.append({
                        "tag": "person", "user_id": channel.scope.raw("user", user_id),
                        "show_avatar": True, "show_name": True, "size": "large",
                    })
                elements.append({
                    "tag": "markdown", "content": name, "text_size": "heading",
                })
                columns.append({
                    "tag": "column", "width": "weighted", "weight": 1, "elements": elements,
                })
            elements = [
                {"tag": "column_set", "columns": columns},
                {"tag": "markdown", "content": f"**今日默契度：{pair['compatibility']}%**"},
                {"tag": "markdown", "content": "当天结果固定，每天可发送「配对换一个」换一次"},
            ]
            if pair["notice"]:
                elements.append({"tag": "markdown", "content": pair["notice"]})
            card = {
                "schema": "2.0",
                "config": {"summary": {"content": f"{own_name} × {pair['partner_name']}，默契度 {pair['compatibility']}%"}},
                "header": {"template": "green", "title": {"tag": "plain_text", "content": "今日奶家人配对"}},
                "body": {"elements": elements},
            }
            await reply_card(message, card, caption)
            return
        async def _download_avatar(user_id: str | None) -> bytes | None:
            if not user_id or not hasattr(channel, "resolve_avatar"):
                return None
            try:
                url = await channel.resolve_avatar(user_id)
                if not url:
                    return None
                async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
                    response = await client.get(url)
                    response.raise_for_status()
                    if len(response.content) <= MAX_IMAGE_BYTES:
                        with Image.open(io.BytesIO(response.content)) as image:
                            image.verify()
                        return response.content
            except Exception:
                LOGGER.warning("Pair avatar unavailable")
            return None

        if avatar is None and partner_id:
            avatar = await _download_avatar(partner_id)
            if avatar:
                await asyncio.to_thread(
                    store.save_milk_member_avatar, message.chat_id, pair["partner_hash"], avatar,
                )
        if channel.scope.platform == "qq":
            own_avatar = await _download_avatar(message.sender_id)
            if own_avatar:
                await asyncio.to_thread(
                    store.save_milk_member_avatar,
                    message.chat_id,
                    store.identity_hash(message.sender_id),
                    own_avatar,
                )
            qq_avatars = tuple(img for img in (own_avatar, avatar) if img)
            await delivery.send(
                message.chat_id,
                {"text": caption, "card": {}, "visual_avatars": qq_avatars},
                {"reply_to": message.message_id},
            )
            return
        if avatar:
            result = await reply_image(message, avatar, caption)
            if result.success:
                return
        await reply(message, caption + "\n对方头像暂时拿不到，先认认奶名吧。")

    async def reply_image(
        message,
        source: bytes | Path,
        caption: str,
        *,
        as_card_on_feishu: bool = False,
        alt: str = "图片",
    ):
        image_source = source if isinstance(source, bytes) else str(source)
        image_payload: dict[str, Any] = {"source": image_source}
        if as_card_on_feishu and channel.scope.platform == "feishu":
            image_payload["presentation"] = "card"
            image_payload["alt"] = alt
        result = await delivery.send(
            message.chat_id,
            {"image": image_payload, "caption": caption},
            {"reply_to": message.message_id},
        )
        if not result.success:
            LOGGER.error("Failed to reply with image: %s", result.error)
        return result

    async def send_milk_name_speech(
        chat_id: str, text: str, *, reply_to: str | None = None,
        voice: str = "nailong",
    ) -> None:
        """赐名语音是文字结果的互动补充，失败时不影响赐名和新人欢迎。"""
        if channel.scope.platform != "feishu" or speech_dispatcher is None:
            return
        try:
            audio = await speech_dispatcher.generate(
                message_id=reply_to or f"proactive:{secrets.token_hex(8)}",
                chat_id=chat_id,
                user_id="",
                voice=voice,
                text=text,
            )
            options = {"reply_to": reply_to} if reply_to else None
            result = await delivery.send(
                chat_id,
                {"audio": {
                    "source": audio.opus,
                    "duration_ms": audio.duration_ms,
                }},
                options,
            )
            if not result.success:
                LOGGER.warning(
                    "Milk name speech send failed instance=%s",
                    channel.scope.instance_id,
                )
        except AsyncTaskDegraded:
            LOGGER.info(
                "Milk name speech degraded instance=%s",
                channel.scope.instance_id,
            )
        except Exception:
            LOGGER.exception(
                "Milk name speech generation failed instance=%s",
                channel.scope.instance_id,
            )

    async def reply_with_speech(
        message,
        text: str,
        speech_text: str,
        *,
        voice: str = "nailong",
    ):
        if channel.scope.platform != "feishu" or speech_dispatcher is None:
            return await reply(message, text)
        text_result, audio_result = await responses.send_text_with_optional_speech(
            ResponseBundle(
                message_id=message.message_id,
                chat_id=message.chat_id,
                user_id=message.sender_id,
                text_content={"text": text},
                speech_text=speech_text,
                voice=voice,
                audio_source="opus",
                options={"reply_to": message.message_id},
            )
        )
        if audio_result is not None and not audio_result.success:
            LOGGER.warning(
                "Paired speech send failed instance=%s",
                channel.scope.instance_id,
            )
        return text_result

    async def request_milk_name_image(message, milk_name: str) -> None:
        image_bot_open_id = (
            args.milk_image_generator_open_id
            or milk_image_generator_ids.get(message.chat_id)
        )
        if channel.scope.platform != "feishu":
            return
        if not image_bot_open_id:
            target_name = args.milk_image_generator_name.strip()
            if not target_name:
                return
            try:
                members = await channel.get_chat_members(message.chat_id)
            except Exception:
                LOGGER.warning(
                    "Milk name image bot lookup failed instance=%s",
                    channel.scope.instance_id,
                )
                return
            target = next(
                (
                    member
                    for member in members
                    if member.name and member.name.strip() == target_name
                ),
                None,
            )
            if target is None:
                LOGGER.info(
                    "Milk name image bot not in chat instance=%s target_name=%s",
                    channel.scope.instance_id,
                    target_name,
                )
                return
            image_bot_open_id = channel.scope.raw("user", target.id)
        result = await delivery.send(
            message.chat_id,
            {"post": build_milk_name_image_request(image_bot_open_id, milk_name)},
            {"reply_to": message.message_id},
        )
        if not result.success:
            LOGGER.warning(
                "Milk name image request failed instance=%s error=%s",
                channel.scope.instance_id,
                result.error,
            )

    def remember_milk_image_generator(message) -> None:
        if channel.scope.platform != "feishu":
            return
        target_name = args.milk_image_generator_name.strip()
        if not target_name:
            return
        candidates = [(message.sender_id, message.sender_name)]
        candidates.extend(
            (mention.user_id, mention.name) for mention in message.mentions
        )
        for user_id, display_name in candidates:
            if (
                user_id
                and display_name
                and display_name.strip() == target_name
                and channel.scope.owns("user", user_id)
            ):
                milk_image_generator_ids[message.chat_id] = channel.scope.raw(
                    "user", user_id
                )
                LOGGER.info(
                    "Milk name image bot remembered instance=%s",
                    channel.scope.instance_id,
                )
                return

    async def enroll_existing_group_members() -> None:
        """启动时把已知活跃群的成员补登记为奶家人。

        单个群缺少群成员权限或机器人已被移出时只记日志，其余群继续处理。
        """
        chat_ids = await asyncio.to_thread(store.active_group_chat_ids)
        enrolled = 0
        failed = 0
        for chat_id in chat_ids:
            if not channel.scope.owns("chat", chat_id):
                continue
            try:
                members = await channel.get_chat_members(chat_id)
            except Exception as exc:
                failed += 1
                err_text = str(exc)
                if "bot_not_in_chat" in err_text or "out of the chat" in err_text.lower():
                    await asyncio.to_thread(store.deactivate_chat, chat_id)
                    LOGGER.info(
                        "Deactivated removed chat during milk family enrollment chat_hash=%s",
                        store.identity_hash(chat_id),
                    )
                else:
                    LOGGER.warning(
                        "Milk family enrollment skipped chat_hash=%s reason=%s",
                        store.identity_hash(chat_id),
                        err_text[:160],
                    )
                continue
            enrolled += await asyncio.to_thread(
                store.record_milk_family_members,
                [(member.id, member.name) for member in members],
                chat_id=chat_id,
            )
            family_member_ids.setdefault(chat_id, {}).update(
                {store.identity_hash(member.id): member.id for member in members}
            )
        LOGGER.info(
            "Milk family enrollment completed groups=%d members=%d failed_groups=%d",
            len(chat_ids),
            enrolled,
            failed,
        )

    is_external_platform = channel.scope.platform != "feishu"
    qq_group_guess_disabled_reply = "猜图功能暂不对 QQ 群开放。"

    def is_qq_group_chat(chat_type: str) -> bool:
        return channel.scope.platform == "qq" and chat_type != "p2p"

    async def is_asset_allowed_for_channel(asset: AssetRecord) -> bool:
        if not is_external_platform:
            return True
        allowed = await asyncio.to_thread(store.is_external_safe_asset, asset.id)
        if not allowed:
            LOGGER.warning(
                "Blocked internal Feishu asset from external send asset_id=%d platform=%s",
                asset.id,
                channel.scope.platform,
            )
        return allowed

    async def send_milk_image(
        message,
        asset: AssetRecord,
        *,
        hdr_probability: float,
        reply_to: bool,
        caption: str | None = None,
    ):
        """接龙、主动推送、随机奶图和手动 HDR 奶图共用发送入口。"""
        if not await is_asset_allowed_for_channel(asset):
            return None
        if not asset.path.is_file() or asset.path.stat().st_size == 0:
            LOGGER.warning("Milk image file missing or empty asset_id=%d path=%s", asset.id, asset.path)
            return None
        if doubao_detector:
            try:
                doubao_prediction = await inference_dispatcher.detect_doubao_path(
                    asset.path,
                    message_id=message.message_id,
                    chat_id=message.chat_id,
                    user_id=message.sender_id,
                )
            except InferenceTaskDegraded:
                return None
            if doubao_prediction.detected:
                LOGGER.warning(
                    "Blocked bot asset with Doubao asset_id=%d confidence=%.3f",
                    asset.id,
                    doubao_prediction.confidence,
                )
                return None
        content = await asyncio.to_thread(
            random_milk_image_content,
            asset.path,
            probability=hdr_probability,
            peak_nits=args.hdr_peak_nits,
        )
        is_derived = isinstance(content["image"]["source"], bytes)
        effect = "hdr" if is_derived else "original"
        if is_derived and channel.scope.platform == "feishu":
            content["image"]["presentation"] = "card"
        if caption and not is_derived:
            content["caption"] = caption
        options = {"reply_to": message.message_id} if reply_to else None
        result = await delivery.send(message.chat_id, content, options)
        # 衍生图上传失败时只回退一次原图；原图上传失败（如异常格式/超限）转码成兼容 JPEG 重试一次。
        if (
            not result.success
            and result.error
            and result.error.code == ErrorCode.UPLOAD_FAILED
        ):
            if is_derived:
                LOGGER.warning(
                    "Derived image upload failed, falling back to original asset_id=%d",
                    asset.id,
                )
                fallback_content: dict[str, Any] = {"image": {"source": str(asset.path)}}
                if caption:
                    fallback_content["caption"] = caption
                result = await delivery.send(message.chat_id, fallback_content, options)
                is_derived = False
            else:
                transcoded = await asyncio.to_thread(_transcode_fallback_image, asset.path)
                if transcoded:
                    LOGGER.warning(
                        "Original image upload failed, retrying transcoded JPEG asset_id=%d",
                        asset.id,
                    )
                    fallback_content = {"image": {"source": transcoded}}
                    if caption:
                        fallback_content["caption"] = caption
                    result = await delivery.send(message.chat_id, fallback_content, options)
        if result.success:
            if result.message_id:
                await asyncio.to_thread(
                    store.record_chain_reply,
                    chat_id=message.chat_id,
                    label=asset.label,
                    asset_id=asset.id,
                    response_message_id=result.message_id,
                )
            LOGGER.info(
                "Milk image sent chat_hash=%s asset_id=%d flash_gif=%s hdr_jpeg=%s message_id=%s",
                store.identity_hash(message.chat_id),
                asset.id,
                is_derived and effect == "flash",
                is_derived and effect == "hdr",
                result.message_id,
            )
        elif result.error and result.error.code == ErrorCode.TARGET_REVOKED:
            await asyncio.to_thread(store.deactivate_chat, message.chat_id)
        else:
            LOGGER.error(
                "Milk image send failed asset_id=%d effect=%s error=%s",
                asset.id,
                effect if is_derived else "original",
                result.error,
            )
        return result

    async def describe_sticker_asset(
        asset: AssetRecord,
        image_bytes: bytes,
        *,
        image_url: str | None = None,
    ) -> str | None:
        if sticker_describer is None:
            return None
        if sticker_describer.requires_feishu_cdn and not image_url:
            return None
        if image_url:
            parsed_image_url = urlsplit(image_url)
            LOGGER.info(
                "Sticker analysis image URL host=%s path_prefix=%s",
                parsed_image_url.netloc,
                "/".join(parsed_image_url.path.split("/")[:4]),
            )
        claimed = await asyncio.to_thread(store.claim_asset_description, asset.id)
        if not claimed:
            return asset.description
        try:
            result = await sticker_describer.describe(
                image_bytes,
                image_url=image_url,
            )
            updated = await asyncio.to_thread(
                store.set_asset_description,
                asset.id,
                result.text,
                source="aily",
            )
            return updated.description if updated else None
        except StickerDescriptionError as error:
            await asyncio.to_thread(
                store.mark_asset_description_failed,
                asset.id,
                str(error),
            )
            LOGGER.warning(
                "Sticker description failed asset_id=%d: %s",
                asset.id,
                str(error)[:200],
            )
            return None

    async def resolve_analysis_image_url(
        image_bytes: bytes,
        *,
        existing_url: str | None = None,
        asset_id: int | None = None,
        allow_shared_feishu: bool = False,
    ) -> str | None:
        """为 Aily 视觉模型获取可用的飞书原生 CDN 图片地址（仅 v3_ 公开表情资源）。

        实测 Aily 无法拉取机器人 upload_media 生成的私有 img_v3_ 链接（会返回 a_x_l_601506），
        因此只使用飞书原生消息/表情的 analysis_url，或从原消息恢复其原生 CDN 地址。
        """
        def _is_aily_fetchable(url: str | None) -> bool:
            if not url:
                return False
            # 机器人私有上传的 img_v3_* 链接会被 Aily 拒绝，跳过以避免无效报错和超时。
            if sticker_describer and sticker_describer.requires_feishu_cdn and "/img_v3_" in url:
                return False
            return True

        if _is_aily_fetchable(existing_url):
            return existing_url
        if sticker_describer is None or not sticker_describer.requires_feishu_cdn:
            return None
        if asset_id is not None and channel.scope.platform == "feishu":
            recover_target = getattr(channel, "recover_image_target", None)
            if recover_target is not None:
                source_ids = await asyncio.to_thread(store.source_message_ids_for_asset, asset_id)
                for source_id in source_ids:
                    if not channel.scope.owns("message", source_id):
                        continue
                    try:
                        recovered = await recover_target(source_id)
                    except Exception:
                        continue
                    if _is_aily_fetchable(recovered.analysis_url):
                        return recovered.analysis_url
        return None

    async def describe_historical_sticker_asset(
        asset: AssetRecord,
        image_bytes: bytes,
    ) -> str | None:
        if sticker_describer is None:
            return None
        if not sticker_describer.requires_feishu_cdn:
            return await describe_sticker_asset(asset, image_bytes)
        recover_target = getattr(channel, "recover_image_target", None)
        if recover_target is None or channel.scope.platform != "feishu":
            return None
        source_ids = await asyncio.to_thread(store.source_message_ids_for_asset, asset.id)
        owned_ids = [
            source_id
            for source_id in source_ids
            if channel.scope.owns("message", source_id)
        ]
        if not owned_ids:
            terminal = not source_ids or all(
                source_id.startswith("bot:v1:qq:") for source_id in source_ids
            )
            if terminal:
                await asyncio.to_thread(
                    store.mark_asset_description_failed,
                    asset.id,
                    "无飞书原生表情链接，需人工标注",
                    retryable=False,
                )
            return None
        query_failed = False
        for source_id in owned_ids:
            try:
                target = await recover_target(source_id)
            except Exception:
                query_failed = True
                continue
            if target.analysis_url and "/img_v3_" not in target.analysis_url:
                return await describe_sticker_asset(
                    asset,
                    image_bytes,
                    image_url=target.analysis_url,
                )
        if not query_failed:
            await asyncio.to_thread(
                store.mark_asset_description_failed,
                asset.id,
                "飞书原消息非原生表情资源或已失效，需人工标注",
                retryable=False,
            )
        return None

    async def deliver_sticker_search(
        context: MessageContext, asset: AssetRecord, caption: str,
    ) -> bool:
        result = await send_milk_image(
            context.metadata["legacy_message"], asset,
            hdr_probability=0, reply_to=True, caption=caption,
        )
        return bool(result and result.success)

    sticker_search = StickerSearchService(store, deliver_sticker_search)

    async def build_sticker_plan(
        context: MessageContext,
        request: StickerRequest,
    ) -> ResponsePlan:
        if request.action in SEARCH_ACTIONS:
            return sticker_search.plan(context, request)
        message = context.metadata["legacy_message"]
        options = {"reply_to": context.message_id}
        if request.action == "manage":
            return ResponsePlan(
                messages=(MessageAction(
                    content={
                        "text": (
                            "表情标注台\n"
                            "Web 图库：http://10.36.7.51:8765/\n"
                            "多维表格：https://bytedance.larkoffice.com/base/"
                            "VgPRbhVwvabSZnsEPX7cEj4Cnrg"
                        )
                    },
                    options=options,
                ),),
                handled=True,
            )
        reference_id = context.reply_to_message_id or _raw_parent_id(message)
        if request.action in {"label", "info"}:
            if not reference_id:
                text = (
                    "请回复一张已经收录的图片，再发送“标注表情 描述”。"
                    if request.action == "label"
                    else "请回复一张已经收录的图片，再发送“表情信息”。"
                )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": text}, options=options),),
                    handled=True,
                )
            asset = await asyncio.to_thread(
                store.asset_for_reference,
                reference_id,
                external_only=is_external_platform,
            )
            if asset is None:
                return ResponsePlan(
                    messages=(MessageAction(
                        content={"text": "没有找到这张图，请先把它发给机器人完成收录。"},
                        options=options,
                    ),),
                    handled=True,
                )
            if request.action == "label":
                if not request.text:
                    return ResponsePlan(
                        messages=(MessageAction(
                            content={"text": "用法：回复图片后发送“标注表情 一只奶蛙翻白眼”。"},
                            options=options,
                        ),),
                        handled=True,
                    )
                asset = await asyncio.to_thread(
                    store.set_asset_description,
                    asset.id,
                    request.text,
                    source="manual",
                )
                text = f"已更新图鉴 #{asset.id:04d}：{asset.description}"
            else:
                text = (
                    f"图鉴 #{asset.id:04d}\n"
                    f"{asset.description or '这张表情还没有描述。'}"
                )
            return ResponsePlan(
                messages=(MessageAction(content={"text": text}, options=options),),
                handled=True,
            )

        if sticker_describer is None:
            return ResponsePlan(
                messages=(MessageAction(
                    content={"text": "表情描述服务已关闭，暂时不能自动补全。"},
                    options=options,
                ),),
                handled=True,
            )

        async def backfill() -> ResponsePlan:
            assets = await asyncio.to_thread(store.unannotated_assets, limit=20)
            completed: list[int] = []
            for asset in assets:
                try:
                    image_bytes = await asyncio.to_thread(asset.path.read_bytes)
                    recognition_bytes = await asyncio.to_thread(
                        gif_recognition_frame,
                        image_bytes,
                    )
                    if await describe_historical_sticker_asset(asset, recognition_bytes):
                        completed.append(asset.id)
                except OSError:
                    LOGGER.warning(
                        "Sticker backfill image could not be read asset_id=%d",
                        asset.id,
                        exc_info=True,
                    )
            return ResponsePlan(messages=(MessageAction(
                content={"text": f"本次补全了 {len(completed)} 张表情，语录档案已更新。"},
                options=options,
            ),))

        return ResponsePlan(
            messages=(MessageAction(
                content={"text": "开始补全表情描述，本次最多处理 20 张。"},
                options=options,
            ),),
            tasks=(AsyncTask(
                name="sticker_description_backfill",
                lane="background",
                run=backfill,
            ),),
            handled=True,
        )

    recent_flux_roasts: dict[str, list[str]] = {}

    async def build_flux_roast_plan(
        context: MessageContext,
        request: FluxRoastRequest,
    ) -> ResponsePlan:
        options = {"reply_to": context.message_id}
        history = recent_flux_roasts.setdefault(context.chat_id, [])
        text, raw_line = format_flux_roast(request.topic, recent=history)
        if raw_line:
            if raw_line in history:
                history.remove(raw_line)
            history.append(raw_line)
            if len(history) > 20:
                del history[:-20]
        return ResponsePlan(
            messages=(MessageAction(content={"text": text}, options=options),),
            handled=True,
        )

    async def build_quote_plan(
        context: MessageContext,
        request: QuoteRequest,
    ) -> ResponsePlan:
        options = {"reply_to": context.message_id}
        if request.action == "quote":
            record = await asyncio.to_thread(store.random_quote, request.query)
            if record is None:
                text = "语录档案还是空的，先刷新梗库或补充内置语录。"
            else:
                attribution = quote_attribution(
                    source=record.source,
                    speaker=record.speaker,
                )
                text = record.text
                if attribution:
                    text += f"\n\n{attribution}"
            return ResponsePlan(
                messages=(MessageAction(content={"text": text}, options=options),),
                handled=True,
            )
        if request.action == "refresh":
            if meme_knowledge is None:
                return ResponsePlan(
                    messages=(MessageAction(
                        content={"text": "梗百科同步已关闭。"},
                        options=options,
                    ),),
                    handled=True,
                )

            async def refresh() -> ResponsePlan:
                try:
                    await asyncio.to_thread(meme_knowledge.refresh)
                    result = await asyncio.to_thread(meme_knowledge.sync, store)
                    text = f"梗库已更新：{result.memes} 个梗词条，{result.quotes} 句人物语录。"
                except MemeKnowledgeError:
                    LOGGER.warning("Meme knowledge refresh failed", exc_info=True)
                    text = "梗库刷新失败，继续使用本地缓存。"
                return ResponsePlan(
                    messages=(MessageAction(content={"text": text}, options=options),),
                )

            return ResponsePlan(
                messages=(MessageAction(
                    content={"text": "正在刷新梗百科本地缓存。"},
                    options=options,
                ),),
                tasks=(AsyncTask(
                    name="meme_knowledge_refresh",
                    lane="background",
                    run=refresh,
                ),),
                handled=True,
            )
        if request.action == "meme" and meme_knowledge is not None:
            try:
                await asyncio.to_thread(meme_knowledge.lookup, store, request.query)
            except MemeKnowledgeError:
                LOGGER.warning("Remote meme lookup failed; using local cache", exc_info=True)
        query = request.query if request.action == "meme" else ""
        records = await asyncio.to_thread(store.search_memes, query, limit=10)
        if not records:
            text = "本地梗库里没有找到相关条目。"
        elif request.action == "trending":
            text = "最近收录的热梗\n" + "\n".join(
                f"{index}. {record.title}"
                for index, record in enumerate(records, 1)
            )
        else:
            record = records[0]
            parts = [record.title, record.summary]
            if record.usage_scenario:
                parts.append(f"适用语境：{record.usage_scenario}")
            if record.source_url:
                parts.append(record.source_url)
            text = "\n".join(parts)
        return ResponsePlan(
            messages=(MessageAction(content={"text": text}, options=options),),
            handled=True,
        )

    async def filter_douyin_covers(videos: list[DouyinVideo]) -> list[DouyinVideo]:
        verified = []
        for index, video in enumerate(videos):
            if not video.cover_url:
                continue
            try:
                cover = await asyncio.to_thread(download_douyin_cover, video.cover_url)
                prediction = await inference_dispatcher.predict_bytes(
                    cover,
                    message_id=f"douyin-cover:{index}:{secrets.token_hex(4)}",
                    chat_id="",
                    user_id="",
                )
            except (DouyinSearchError, InferenceTaskDegraded, OSError, ValueError):
                continue
            if prediction.accepted and prediction.label in {"nailong", "naiwa"}:
                verified.append(video)
        return verified

    async def cached_douyin_videos(keywords: tuple[str, ...]) -> list[DouyinVideo]:
        if not args.douyin_cookie_file:
            return []
        async with douyin_search_lock:
            now = time_module.monotonic()
            fetched_at, videos = douyin_video_cache.get(keywords, (0.0, []))
            if now - fetched_at >= args.douyin_search_cache_seconds:
                try:
                    videos = await asyncio.to_thread(
                        search_douyin_videos,
                        args.douyin_cookie_file,
                        keywords=keywords,
                    )
                    searched_count = len(videos)
                    videos = await filter_douyin_covers(videos)
                    douyin_video_cache[keywords] = (now, videos)
                    LOGGER.info(
                        "Douyin search cache refreshed topics=%s searched_count=%d "
                        "verified_count=%d",
                        ",".join(keywords),
                        searched_count,
                        len(videos),
                    )
                except DouyinSearchError as exc:
                    backoff = min(args.douyin_search_cache_seconds, 600)
                    douyin_video_cache[keywords] = (
                        now - args.douyin_search_cache_seconds + backoff,
                        [],
                    )
                    LOGGER.warning(
                        "Douyin search unavailable topics=%s; backing off %ds (%s)",
                        ",".join(keywords),
                        backoff,
                        str(exc)[:160],
                    )
                    return []
            return videos

    async def import_social_link(message, url: str, *, announce: bool = True) -> None:
        """用户明确分享链接才解析；逐图识别、收录，文档仍走原有去重与重试流程。"""
        async with social_import_lock:
            if announce:
                await reply(message, "正在读取图片或抽取视频画面并识别奶蛙、奶龙，稍等一下。")
            images = iter_social_images(
                url, douyin_cookie_file=args.douyin_cookie_file,
                xiaohongshu_cookie_file=getattr(args, "xiaohongshu_cookie_file", None),
                share_text=message.body_text or message.content_text,
            )
            counts: Counter = Counter()
            known_hashes: dict[str, str] = {}
            error_text = ""
            try:
                while (image := await asyncio.to_thread(next, images, None)) is not None:
                    counts.update(["processed"])
                    if not image.content:
                        counts.update(["failed"])
                        continue
                    fingerprint = await asyncio.to_thread(try_content_hash, image.content)
                    if fingerprint and find_duplicate(fingerprint, known_hashes):
                        counts.update(["duplicate"])
                        continue
                    if fingerprint:
                        known_hashes[image.source_key] = fingerprint
                    try:
                        if doubao_detector:
                            guard = await inference_dispatcher.detect_doubao_bytes(
                                image.content,
                                message_id=f"{message.message_id}:{image.source_key}:guard",
                                chat_id=message.chat_id,
                                user_id=message.sender_id,
                            )
                            if guard.detected:
                                counts.update(["filtered"])
                                continue
                        prediction = await inference_dispatcher.predict_bytes(
                            image.content,
                            message_id=f"{message.message_id}:{image.source_key}",
                            chat_id=message.chat_id,
                            user_id=message.sender_id,
                        )
                        if not prediction.accepted or prediction.label not in {"nailong", "naiwa"}:
                            counts.update(["filtered"])
                            continue
                        observation = await asyncio.to_thread(
                            store.record_observation,
                            image_bytes=image.content,
                            source_message_id=f"{message.message_id}:social:{image.source_key}",
                            chat_id=message.chat_id, chat_type=message.chat_type,
                            sender_id=message.sender_id, discoverer_name=message.sender_name,
                            predicted_label=prediction.label, confidence=prediction.confidence,
                            accepted=True, promote_seed=True,
                        )
                        if observation.asset.label not in {"nailong", "naiwa"}:
                            counts.update(["filtered"])
                            continue
                        counts.update([observation.asset.label])
                        if observation.is_new_asset:
                            counts.update(["new"])
                        services.notify_catalog_changed()
                    except Exception:
                        LOGGER.exception("Social image recognition failed kind=%s", image.kind)
                        counts.update(["failed"])
            except SocialMediaError as exc:
                error_text = str(exc)
            finally:
                await asyncio.to_thread(images.close)
            if error_text and not counts["processed"]:
                await reply(message, error_text)
                return
            lines = [
                f"链接识别：处理 {counts['processed']} 张图片或视频帧，"
                f"奶蛙 {counts['naiwa']} 张，奶龙 {counts['nailong']} 张，"
                f"新收录 {counts['new']} 张。",
            ]
            if counts["duplicate"]:
                lines.append(f"跳过 {counts['duplicate']} 张重复或近重复图。")
            if counts["filtered"]:
                lines.append(f"{counts['filtered']} 张未通过奶图识别或豆包过滤，不收录。")
            if counts["failed"]:
                lines.append(f"{counts['failed']} 张下载或识别失败，其他图片已继续处理。")
            if counts["naiwa"] or counts["nailong"]:
                lines.append(
                    "已进入图鉴文档同步队列，重复图片不会再插入。"
                    if services.catalog_sync_events else "已存入图库；当前未配置图鉴文档同步。"
                )
                if args.catalog_document_id:
                    lines.append(f"https://bytedance.feishu.cn/docx/{args.catalog_document_id}")
            if error_text:
                lines.append(error_text)
            await reply(message, "\n".join(lines))

    async def reply_catalog(
        message,
        assets: list[AssetRecord],
        stats: CatalogStats,
    ) -> None:
        gallery = []
        for asset in assets:
            if not await is_asset_allowed_for_channel(asset):
                continue
            caption = (
                f"#{asset.id:04d} · {DISPLAY_LABELS[asset.label]} · 出现 {asset.seen_count} 次"
            )
            if asset.discoverer_name:
                caption += f" · 首发：{asset.discoverer_name}"
            gallery.append({"source": asset.path, "caption": caption})
        if not gallery:
            await reply(message, "图鉴还没有收集到可展示的奶图，先发几张奶图吧。")
            return
        result = await delivery.send(
            message.chat_id,
            {"gallery": gallery, "caption": format_catalog_caption(stats, len(gallery))},
            {"reply_to": message.message_id},
        )
        if not result.success:
            LOGGER.error("Failed to reply with catalog: %s", result.error)

    async def handle_command_capability(message, *, capability: str) -> bool:
        if message.raw_content_type not in {"text", "post"}:
            return False
        text = message.body_text or message.content_text
        mentioned_users = mentioned_user_ids(message, body_text=text)
        custom_milk_name = parse_custom_milk_name_command(text)

        if capability == "milk_family_easter_egg":
            character = match_family_easter_egg_trigger(text)
            if not character:
                return False
            owner_label, _ = await _resolve_user_label(message.sender_id, message.sender_name)
            existing_album = await asyncio.to_thread(
                store.milk_family_album, chat_id=message.chat_id, user_id=message.sender_id,
            )
            already_owned = existing_album.get(character, 0) > 0
            total_members = len(FAMILY_CHARACTERS)
            if not already_owned:
                unlock = await asyncio.to_thread(
                    store.record_milk_family_unlock,
                    chat_id=message.chat_id,
                    user_id=message.sender_id,
                    character=character,
                    display_name=owner_label,
                    source="easter_egg",
                )
                if unlock.is_group_first:
                    unlock_badge = (
                        f"🏆 全群首位发现彩蛋！✨ 已点亮限定图鉴【{character}】"
                        f"（个人图鉴 {unlock.unlocked_total}/{total_members}）"
                    )
                else:
                    unlock_badge = (
                        f"✨ 彩蛋解锁成功！已收录【{character}】"
                        f"（个人图鉴 {unlock.unlocked_total}/{total_members}）"
                    )
            else:
                unlocked_count = sum(1 for c in FAMILY_CHARACTERS if existing_album.get(c, 0) > 0)
                unlock_badge = (
                    f"✨ 你已经解锁过这枚限定彩蛋啦！（当前持有 {existing_album[character]} 只 · "
                    f"图鉴 {unlocked_count}/{total_members}）"
                )
            blurb = describe_family_character(character)
            _, rarity_label = family_character_rarity(character)
            series = family_character_series(character)
            caption = (
                f"🎁 触发隐藏彩蛋！\n"
                f"你发现了字节新年礼盒限定奶蛙：【{character}】（{series} · {rarity_label}）\n"
                f"{unlock_badge}\n"
                f"{blurb}\n"
                f"提示：大乱斗可发「大乱斗 @群友 {character}」派它出战，发动「1500流明战术爆闪」！"
            )
            image = CARD_ASSET_DIR / "milk-family" / f"{character}.png"
            if channel.scope.platform == "feishu":
                elements: list[dict[str, Any]] = []
                if image.is_file():
                    image_key = await _upload_feishu_card_image(image.read_bytes())
                    if image_key:
                        elements.append(_theme_image(image_key, alt=f"隐藏彩蛋：{character}"))
                elements.extend([
                    {
                        "tag": "markdown",
                        "content": f"🎁 隐藏彩蛋：**{character}**（{series} · {rarity_label}）",
                        "text_size": "heading",
                    },
                    {"tag": "markdown", "content": unlock_badge},
                    {"tag": "markdown", "content": blurb},
                    {
                        "tag": "markdown",
                        "content": (
                            f"发「奶家族图鉴」查看已点亮的限定彩蛋格 · "
                            f"发「大乱斗 @群友 {character}」可派它亮出 1500 流明战术爆闪！"
                        ),
                    },
                ])
                card = {
                    "schema": "2.0",
                    "config": {
                        "summary": {"content": f"🎁 触发隐藏彩蛋：{character}（字节新年礼盒限定）"}
                    },
                    "header": {
                        "template": "red",
                        "title": {"tag": "plain_text", "content": "隐藏彩蛋 · 字节新年礼盒限定"},
                    },
                    "body": {"elements": elements},
                }
                await reply_card(message, card, caption)
            elif image.is_file():
                await reply_image(message, image, caption)
            else:
                await reply(message, caption)
            return True

        if capability == "milk_family_album":
            parsed_album = parse_milk_family_album_command(text)
            if parsed_album is None:
                return False
            action, arg = parsed_album
            if action == "board":
                board = await asyncio.to_thread(
                    store.milk_family_album_leaderboard, chat_id=message.chat_id,
                )
                if not board:
                    await reply(message, "本群还没有人解锁奶家族图鉴，先发「奶家族盲盒」或「猜剪影」开第一只吧！")
                    return True
                total = len(FAMILY_CHARACTERS)
                lines = [
                    f"{idx}. {name} · 已解锁 {uniq}/{total} 位（累计 {cnt} 抽）"
                    for idx, (name, uniq, cnt) in enumerate(board, start=1)
                ]
                caption = "本群奶家族图鉴榜\n" + "\n".join(lines)
                card = {
                    "schema": "2.0",
                    "config": {"summary": {"content": "本群奶家族图鉴收集排行"}},
                    "header": {"template": "yellow", "title": {"tag": "plain_text", "content": "奶家族图鉴榜"}},
                    "body": {"elements": [
                        {"tag": "markdown", "content": "\n".join(lines)},
                        {"tag": "markdown", "content": "发「奶家族盲盒」或「猜剪影」均可解锁图鉴，重复款可用「送盲盒 @群友 角色名」转赠。"},
                    ]},
                }
                await reply_card(message, card, caption)
                return True
            if action == "gift":
                if not mentioned_users:
                    await reply(message, "请 @ 一位群友并附上要赠送的角色名，例如：送盲盒 @群友 奶水豚")
                    return True
                target_id, target_raw_name = mentioned_users[0]
                cleaned_arg = _strip_mention_tokens(arg, message)
                if target_raw_name:
                    cleaned_arg = cleaned_arg.replace(f"@{target_raw_name}", "").replace(target_raw_name, "").strip()
                character = match_family_character_guess(cleaned_arg)
                if not character:
                    await reply(message, "没认出要送的奶家族角色名，例如：送盲盒 @群友 奶水豚")
                    return True
                sender_label, _ = await _resolve_user_label(message.sender_id, message.sender_name)
                receiver_label, _ = await _resolve_user_label(target_id, target_raw_name)
                ok, reason, unlock = await asyncio.to_thread(
                    store.gift_milk_family_character,
                    chat_id=message.chat_id,
                    sender_id=message.sender_id,
                    receiver_id=target_id,
                    receiver_name=receiver_label,
                    character=character,
                )
                if not ok or unlock is None:
                    await reply(message, reason)
                    return True
                status = (
                    f"✨ {receiver_label} 首次解锁该角色！（图鉴进度 {unlock.unlocked_total}/{unlock.total_characters}）"
                    if unlock.is_first_time
                    else f"{receiver_label} 现持有 {unlock.draw_count} 只（图鉴进度 {unlock.unlocked_total}/{unlock.total_characters}）"
                )
                await reply(message, f"🎁 {sender_label} 把多余的【{character}】送给了 {receiver_label}！\n{status}")
                return True

            owner_label, _ = await _resolve_user_label(message.sender_id, message.sender_name)
            unlocked = await asyncio.to_thread(
                store.milk_family_album, chat_id=message.chat_id, user_id=message.sender_id,
            )
            total = len(FAMILY_CHARACTERS)
            unlocked_count = sum(1 for c in FAMILY_CHARACTERS if unlocked.get(c, 0) > 0)
            series_lines = [
                f"· {series}：{sum(1 for c in members if unlocked.get(c, 0) > 0)}/{len(members)}"
                for series, members in FAMILY_SERIES_MAP.items()
            ]
            wall_png = await asyncio.to_thread(
                render_family_album_wall,
                unlocked,
                owner_name=owner_label,
                asset_dir=CARD_ASSET_DIR / "milk-family",
            )
            caption = (
                f"{owner_label} 的奶家族图鉴（{unlocked_count}/{total}）\n"
                + "\n".join(series_lines)
                + "\n发「奶家族盲盒」或「猜剪影」继续解锁！"
            )
            if channel.scope.platform == "feishu":
                img_key = await _upload_feishu_card_image(wall_png)
                elements: list[dict[str, Any]] = []
                if img_key:
                    elements.append({
                        "tag": "img",
                        "img_key": img_key,
                        "scale_type": "fit_horizontal",
                        "preview": True,
                        "alt": {"tag": "plain_text", "content": f"{owner_label} 的奶家族图鉴"},
                    })
                elements.extend([
                    {"tag": "markdown", "content": f"已解锁 **{unlocked_count} / {total}** 位（点击图片可放大查看全墙）"},
                    {"tag": "markdown", "content": "\n".join(series_lines)},
                    {"tag": "markdown", "content": "发「图鉴榜」看本群进度排行 · 重复款可发「送盲盒 @群友 角色名」送人"},
                ])
                card = {
                    "schema": "2.0",
                    "config": {"summary": {"content": f"{owner_label} 的奶家族图鉴：{unlocked_count}/{total}"}},
                    "header": {"template": "yellow", "title": {"tag": "plain_text", "content": "奶家族图鉴收集册"}},
                    "body": {"elements": elements},
                }
                await reply_card(message, card, caption)
            else:
                await reply_image(message, wall_png, caption)
            return True

        if capability == "milk_family_blind_box":
            recent_draws = recent_blind_box_draws(message.chat_id)
            fresh_characters = [c for c in FAMILY_CHARACTERS if c not in recent_draws]
            candidate = secrets.choice(fresh_characters or FAMILY_CHARACTERS)
            owner_label, _ = await _resolve_user_label(message.sender_id, message.sender_name)
            today_str = datetime.now(LOCAL_TIMEZONE).date().isoformat()
            unlock = await asyncio.to_thread(
                store.draw_daily_milk_family_blind_box,
                chat_id=message.chat_id,
                user_id=message.sender_id,
                character=candidate,
                day=today_str,
                display_name=owner_label,
            )
            character = unlock.character
            if not unlock.already_drawn_today:
                recent_draws.append(character)
            blurb = describe_family_character(character)
            _, rarity_label = family_character_rarity(character)
            series = family_character_series(character)
            total_members = len(FAMILY_CHARACTERS)
            if unlock.already_drawn_today:
                caption = (
                    f"今天已经开过奶家族盲盒啦（每人每天限抽 1 次）！\n"
                    f"你今天抽到的是：【{character}】（{series} · {rarity_label} · 图鉴 {unlock.unlocked_total}/{total_members}）\n"
                    f"明天 0 点再来开新盲盒吧～现在可以发「奶家族图鉴」看收集墙，或发「猜剪影」答对继续解锁！"
                )
                card = {
                    "schema": "2.0",
                    "config": {
                        "summary": {
                            "content": f"今日奶家族盲盒已开箱：{character}（明天 0 点再来）"
                        }
                    },
                    "header": {"template": "yellow", "title": {"tag": "plain_text", "content": "今日盲盒已开箱"}},
                    "body": {"elements": [
                        {"tag": "markdown", "content": f"今天已经开过盲盒啦！你今天抽到的是：**{character}**（{series} · {rarity_label}）"},
                        {"tag": "markdown", "content": f"当前图鉴进度：**{unlock.unlocked_total} / {total_members}**（现持有 {unlock.draw_count} 只）"},
                        {"tag": "markdown", "content": "每人每天限抽 1 次，明天 0 点刷新 · 发「奶家族图鉴」看收集墙，或发「猜剪影」继续解锁！"},
                    ]},
                }
                await reply_card(message, card, caption)
                return True
            if unlock.is_group_first:
                unlock_badge = (
                    f"🏆 全群首发！✨ 你是第一次抽到它！"
                    f"（个人图鉴 {unlock.unlocked_total}/{total_members}）"
                )
            elif unlock.is_first_time:
                unlock_badge = (
                    f"✨ 首次解锁新成员！"
                    f"（个人图鉴 {unlock.unlocked_total}/{total_members}）"
                )
            else:
                unlock_badge = (
                    f"♻️ 重复款（已抽到第 {unlock.draw_count} 次 · 图鉴 {unlock.unlocked_total}/{total_members}，"
                    f"可发「送盲盒 @群友 {character}」转赠）"
                )
            caption = (
                f"奶家族盲盒开箱！\n"
                f"你抽到了：{character}（{series} · {rarity_label}）\n"
                f"{unlock_badge}\n"
                f"{blurb}"
            )
            card = {
                "schema": "2.0",
                "config": {
                    "summary": {
                        "content": (
                            f"奶家族盲盒：{'✨首次抽中' if unlock.is_first_time else '重复款'} {character}"
                            f"（{unlock.unlocked_total}/{total_members}）"
                        )
                    }
                },
                "header": {"template": "yellow", "title": {"tag": "plain_text", "content": "奶家族盲盒"}},
                "body": {"elements": [
                    {"tag": "markdown", "content": f"你抽到了：**{character}**（{series} · {rarity_label}）", "text_size": "heading"},
                    {"tag": "markdown", "content": unlock_badge},
                    {"tag": "markdown", "content": blurb},
                    {"tag": "markdown", "content": "每人每天限抽 1 次 · 发「奶家族图鉴」查看 65 格收集墙，或发「猜剪影」继续解锁"},
                ]},
            }
            image = CARD_ASSET_DIR / "milk-family" / f"{character}.png"
            if channel.scope.platform == "feishu" and image.is_file():
                image_key = await _upload_feishu_card_image(image.read_bytes())
                if image_key:
                    card["body"]["elements"].insert(0, _theme_image(
                        image_key, alt=f"奶家族角色：{character}",
                    ))
            await reply_card(message, card, caption)
            return True

        if capability == "silhouette_guess":
            sil_cmd = parse_silhouette_command(text)
            if sil_cmd == "board":
                board = await asyncio.to_thread(store.silhouette_ranking, chat_id=message.chat_id)
                if not board:
                    await reply(message, "本群还没有剪影猜猜看积分记录，发「猜剪影」开第一局吧！")
                    return True
                lines = [f"{i}. {name} · {score} 分" for i, (name, score) in enumerate(board, start=1)]
                await reply(message, "本群奶家族剪影猜猜看榜\n" + "\n".join(lines))
                return True
            if sil_cmd == "reveal":
                revealer_label, _ = await _resolve_user_label(message.sender_id, message.sender_name)
                async with silhouette_lock:
                    round_ = (
                        await asyncio.to_thread(
                            store.silhouette_round_by_card,
                            card_message_id=message.reply_to_message_id,
                        )
                        if message.reply_to_message_id
                        else None
                    )
                    if round_ is None or round_.status != "open":
                        round_ = await asyncio.to_thread(
                            store.open_silhouette_round, chat_id=message.chat_id,
                        )
                    if round_ is not None:
                        await asyncio.to_thread(store.close_silhouette_round, round_id=round_.id)
                    await _sync_open_silhouette_chat(message.chat_id)
                if round_ is None:
                    await reply(message, "当前没有进行中的剪影猜猜看，发「猜剪影」开一局吧！")
                    return True
                img_path = CARD_ASSET_DIR / "milk-family" / f"{round_.character}.png"
                series = family_character_series(round_.character)
                _, rarity_label = family_character_rarity(round_.character)
                if channel.scope.platform == "feishu" and round_.card_message_id:
                    reveal_key = (
                        await _upload_feishu_card_image(img_path.read_bytes())
                        if img_path.is_file()
                        else round_.puzzle_image_key
                    )
                    card = build_silhouette_card(
                        round_id=round_.id,
                        series=series,
                        rarity_label=rarity_label,
                        image_key=reveal_key or round_.puzzle_image_key,
                        state="revealed",
                        character=round_.character,
                        bio=describe_family_character(round_.character),
                        attempts=round_.attempts,
                        revealer_label=revealer_label,
                        revealer_open_id=channel.scope.raw("user", message.sender_id),
                    )
                    upd = await delivery.update_card(round_.card_message_id, card)
                    if not upd.success:
                        LOGGER.warning("Failed to update silhouette card on text reveal: %s", upd.error)
                reveal_text = (
                    f"第 #{round_.id} 题剪影答案揭晓：是【{round_.character}】！\n"
                    f"{describe_family_character(round_.character)}\n"
                    "本局无人得分，发「猜剪影」开启下一题。"
                )
                if channel.scope.platform != "feishu" and img_path.is_file():
                    await reply_image(
                        message, img_path, reveal_text,
                        as_card_on_feishu=True, alt=f"剪影答案：{round_.character}",
                    )
                else:
                    await reply(message, reveal_text)
                return True
            if sil_cmd == "start":
                await _send_silhouette_puzzle(
                    message.chat_id,
                    initiator_id=message.sender_id,
                    initiator_name=message.sender_name,
                    reply_to=message.message_id,
                )
                return True

            if channel.scope.platform == "feishu":
                return False
            guess_char = match_family_character_guess(text)
            if guess_char is not None:
                winner_label, _ = await _resolve_user_label(message.sender_id, message.sender_name)
                target_card_id = message.reply_to_message_id or None
                async with silhouette_lock:
                    # 仅当回复的确实是剪影卡片时才按卡片精准定向，避免普通引用干扰。
                    if target_card_id:
                        bound = await asyncio.to_thread(
                            store.silhouette_round_by_card, card_message_id=target_card_id,
                        )
                        if bound is None:
                            target_card_id = None
                    result = await asyncio.to_thread(
                        store.settle_silhouette_round,
                        chat_id=message.chat_id,
                        guess=guess_char,
                        sender_id=message.sender_id,
                        display_name=winner_label,
                        card_message_id=target_card_id,
                        raw_guess=text.strip(),
                    )
                    await _sync_open_silhouette_chat(message.chat_id)
                if result is None:
                    return False
                unlock_note = _format_silhouette_unlock_note(result.character, result.unlock)
                await _update_silhouette_card_after_settle(
                    result=result,
                    winner_label=winner_label,
                    winner_id=message.sender_id,
                    unlock_note=unlock_note,
                )
                if result.first_correct:
                    note_suffix = f"\n{unlock_note}" if unlock_note else ""
                    win_text = (
                        f"🎉 {winner_label} 抢答对了第 #{result.round_id} 题！"
                        f"剪影正是【{result.character}】！\n"
                        f"剪影榜积分 +1（当前 {result.score} 分）{note_suffix}\n"
                        f"{describe_family_character(result.character)}"
                    )
                    img_path = CARD_ASSET_DIR / "milk-family" / f"{result.character}.png"
                    if channel.scope.platform != "feishu" and img_path.is_file():
                        await reply_image(
                            message, img_path, win_text,
                            as_card_on_feishu=True, alt=f"剪影正解：{result.character}",
                        )
                    else:
                        await reply(message, win_text)
                elif result.already_settled:
                    winner_str = f" {result.winner_name} " if result.winner_name else "别人"
                    await reply(
                        message,
                        f"慢了一步！第 #{result.round_id} 题已经被{winner_str}抢先答对啦（答案：【{result.character}】）！",
                    )
                elif not result.correct:
                    await reply(
                        message,
                        f"第 #{result.round_id} 题不是「{guess_char}」哦，再仔细看看剪影轮廓！",
                    )
                return True
            return False

        if capability == "milk_brawl":
            parsed_brawl = parse_milk_brawl_command(text)
            if parsed_brawl is None:
                return False
            action, arg = parsed_brawl
            if action == "board":
                board = await asyncio.to_thread(store.milk_brawl_leaderboard, chat_id=message.chat_id)
                if not board:
                    await reply(message, "本群还没有大乱斗战绩，发「大乱斗 @群友」开第一场抢鸡腿吧！")
                    return True
                lines = [
                    f"{i}. {r.display_name} · 🍗 {r.drumsticks} 根 | {r.wins}胜{r.losses}负"
                    + (f"（{r.win_streak}连胜）" if r.win_streak >= 2 else "")
                    for i, r in enumerate(board, start=1)
                ]
                caption = "本群奶家族大乱斗 · 鸡腿富豪榜\n" + "\n".join(lines)
                card = {
                    "schema": "2.0",
                    "config": {"summary": {"content": "本群奶家族大乱斗鸡腿富豪榜"}},
                    "header": {"template": "orange", "title": {"tag": "plain_text", "content": "大乱斗 · 鸡腿富豪榜"}},
                    "body": {"elements": [
                        {"tag": "markdown", "content": "\n".join(lines)},
                        {"tag": "markdown", "content": "发「大乱斗 @群友」或「抢鸡腿 @群友」随时约战！"},
                    ]},
                }
                await reply_card(message, card, caption)
                return True

            now_mono = time_module.monotonic()
            cool_key = (message.chat_id, message.sender_id)
            remain = 10.0 - (now_mono - last_brawl_by_user.get(cool_key, 0.0))
            if remain > 0:
                await reply(message, f"奶家族刚打完气喘吁吁呢，等 {int(remain) + 1} 秒再约下一场！")
                return True
            last_brawl_by_user[cool_key] = now_mono

            left_label, _ = await _resolve_user_label(message.sender_id, message.sender_name)
            cleaned_arg = _strip_mention_tokens(arg, message)
            if mentioned_users:
                right_id, right_raw = mentioned_users[0]
                if right_raw:
                    cleaned_arg = cleaned_arg.replace(f"@{right_raw}", "").replace(right_raw, "").strip()
                if right_id == message.sender_id:
                    await reply(message, "不能左右互搏呀！请 @ 一位群友，或直接发「大乱斗」随机匹配对手。")
                    return True
                right_label, _ = await _resolve_user_label(right_id, right_raw)
            else:
                # 未指定对手时优先随机抓一位本群活跃群友，否则派出野生暴暴龙小分队。
                picked = await asyncio.to_thread(
                    store.random_group_opponent,
                    chat_id=message.chat_id,
                    exclude_user_id=message.sender_id,
                )
                if picked is not None:
                    right_id, right_label = picked
                else:
                    right_id = "npc:baobaolong"
                    right_label = "野生暴暴龙小分队"

            today_str = datetime.now(LOCAL_TIMEZONE).date().isoformat()
            left_fortune = await asyncio.to_thread(
                store.milk_fortune_on, chat_id=message.chat_id, sender_id=message.sender_id, day=today_str,
            )
            right_fortune = (
                await asyncio.to_thread(
                    store.milk_fortune_on, chat_id=message.chat_id, sender_id=right_id, day=today_str,
                )
                if not right_id.startswith(("npc:", "member:"))
                else None
            )
            left_album = await asyncio.to_thread(
                store.milk_family_album, chat_id=message.chat_id, user_id=message.sender_id,
            )
            right_album = (
                await asyncio.to_thread(
                    store.milk_family_album, chat_id=message.chat_id, user_id=right_id,
                )
                if not right_id.startswith(("npc:", "member:"))
                else {}
            )

            explicit_char = match_family_character_guess(cleaned_arg)
            if explicit_char:
                left_char = explicit_char
            elif left_fortune and left_fortune.lucky_companion in FAMILY_CHARACTERS:
                left_char = left_fortune.lucky_companion
            elif left_album:
                left_char = secrets.choice(tuple(left_album))
            else:
                left_char = secrets.choice(FAMILY_CHARACTERS)

            if right_fortune and right_fortune.lucky_companion in FAMILY_CHARACTERS:
                right_char = right_fortune.lucky_companion
            elif right_album:
                right_char = secrets.choice(tuple(right_album))
            else:
                right_char = secrets.choice(FAMILY_CHARACTERS)

            brawl = run_milk_brawl(
                left_id=message.sender_id,
                left_name=left_label,
                left_character=left_char,
                left_fortune_score=left_fortune.score if left_fortune else 55,
                right_id=right_id,
                right_name=right_label,
                right_character=right_char,
                right_fortune_score=right_fortune.score if right_fortune else 55,
            )
            w_rec, l_rec = await asyncio.to_thread(
                store.record_milk_brawl,
                chat_id=message.chat_id,
                winner_id=brawl.winner.user_id,
                winner_name=brawl.winner.display_name,
                loser_id=brawl.loser.user_id,
                loser_name=brawl.loser.display_name,
                reward=brawl.drumstick_reward,
            )
            vs_png = await asyncio.to_thread(
                render_brawl_vs_banner,
                left_character=brawl.left.character,
                left_name=brawl.left.display_name,
                right_character=brawl.right.character,
                right_name=brawl.right.display_name,
                winner_side=brawl.winner_side,
                asset_dir=CARD_ASSET_DIR / "milk-family",
            )
            streak_note = f"（🔥 {w_rec.win_streak} 连胜！）" if w_rec.win_streak >= 2 else ""
            battle_body = (
                f"**{brawl.left.display_name}**【{brawl.left.character} · {brawl.left.skill.name}】"
                f" VS "
                f"**{brawl.right.display_name}**【{brawl.right.character} · {brawl.right.skill.name}】\n\n"
                + "\n".join(brawl.rounds)
                + f"\n\n🎭 {brawl.twist}\n"
                + f"🏆 胜者：**{brawl.winner.display_name}**（余血 {brawl.winner.end_hp}/{brawl.winner.max_hp}）"
                + f" 赢得 🍗+{brawl.drumstick_reward} 根鸡腿！当前鸡腿：{w_rec.drumsticks} 根{streak_note}\n"
                + f"（{brawl.loser.display_name} 余血 {brawl.loser.end_hp}/{brawl.loser.max_hp}，当前鸡腿 {l_rec.drumsticks} 根）"
            )
            caption = f"奶家族大乱斗结果\n{battle_body.replace('**', '')}"
            if channel.scope.platform == "feishu":
                vs_key = await _upload_feishu_card_image(vs_png)
                elements: list[dict[str, Any]] = []
                if vs_key:
                    elements.append({
                        "tag": "img",
                        "img_key": vs_key,
                        "scale_type": "fit_horizontal",
                        "preview": True,
                        "alt": {"tag": "plain_text", "content": f"{brawl.left.character} VS {brawl.right.character}"},
                    })
                elements.extend([
                    {"tag": "markdown", "content": battle_body},
                    {"tag": "markdown", "content": "发「鸡腿榜」看本群富豪榜 · 发「大乱斗 @群友 奶水豚」可指定出战角色"},
                ])
                card = {
                    "schema": "2.0",
                    "config": {
                        "summary": {
                            "content": f"奶家族大乱斗：{brawl.winner.display_name}的{brawl.winner.character}获胜！"
                        }
                    },
                    "header": {"template": "orange", "title": {"tag": "plain_text", "content": "奶家族大乱斗"}},
                    "body": {"elements": elements},
                }
                await reply_card(message, card, caption)
            else:
                await reply_image(message, vs_png, caption)
            return True

        if capability == "hall_of_fame":
            hof_req = parse_hall_of_fame_command(text)
            if hof_req is None:
                return False
            if hof_req.action == "board":
                total, recent, top_authors = await asyncio.to_thread(
                    store.hall_of_fame_summary, chat_id=message.chat_id,
                )
                if total == 0:
                    await reply(message, "本群还没有入典名场面！回复一条神发言发「入典」，或直接发「入典 @群友 原话」。")
                    return True
                top_str = " · ".join(f"{name}({cnt}条)" for name, cnt in top_authors)
                lines = [
                    f"#{item.entry_no}「{item.quote_text[:32]}{'…' if len(item.quote_text) > 32 else ''}」—— {item.author_milk_name or item.author_name}"
                    for item in recent
                ]
                caption = (
                    f"本群奶家典中典（共收录 {total} 条）\n"
                    f"高频上榜：{top_str}\n\n"
                    + "\n".join(lines)
                    + "\n\n发「随机入典」随时翻看名场面海报！"
                )
                card = {
                    "schema": "2.0",
                    "config": {"summary": {"content": f"本群奶家典中典（共 {total} 条）"}},
                    "header": {"template": "yellow", "title": {"tag": "plain_text", "content": "本群奶家典中典"}},
                    "body": {"elements": [
                        {"tag": "markdown", "content": f"累计收录 **{total}** 条群聊名场面 · 高频上榜：{top_str}"},
                        {"tag": "markdown", "content": "\n".join(lines)},
                        {"tag": "markdown", "content": "回复消息发「入典」继续收录 · 发「随机入典」随机抽取典中典海报"},
                    ]},
                }
                await reply_card(message, card, caption)
                return True

            if hof_req.action == "random":
                entry = await asyncio.to_thread(
                    store.random_hall_of_fame_quote, chat_id=message.chat_id,
                )
                if entry is None:
                    await reply(message, "本群还没有入典名场面，快回复一条神发言发送「入典」开张吧！")
                    return True
                avatar_bytes = await _fetch_avatar_bytes(entry.author_id) if entry.author_id else None
                poster_png = await asyncio.to_thread(
                    render_hall_of_fame_poster,
                    quote_text=entry.quote_text,
                    author_name=entry.author_name,
                    author_milk_name=entry.author_milk_name,
                    roast_text=entry.roast_text,
                    day=entry.created_day,
                    entry_no=entry.entry_no,
                    avatar_bytes=avatar_bytes,
                )
                caption = (
                    f"📜 群聊黑历史回放 · 第 #{entry.entry_no} 号名场面\n"
                    f"「{entry.quote_text}」—— {entry.author_milk_name or entry.author_name}\n"
                    f"{entry.roast_text}"
                )
                await reply_image(
                    message, poster_png, caption,
                    as_card_on_feishu=True, alt=f"群聊入典名场面 #{entry.entry_no}",
                )
                return True

            # action == "enshrine"
            source_msg_id: str | None = None
            author_id = ""
            author_raw_name = ""
            quote_text = hof_req.inline_quote.strip()

            if not quote_text and message.reply_to_message_id and hasattr(channel, "resolve_quoted_message"):
                quoted = await channel.resolve_quoted_message(message)
                if quoted and quoted.get("text"):
                    quote_text = str(quoted["text"]).strip()
                    source_msg_id = str(quoted.get("message_id") or "") or None
                    author_id = str(quoted.get("sender_id") or "")

            if not quote_text:
                await reply(
                    message,
                    "请回复一条想收录的群聊消息并发送「入典」，或直接发送「入典 @群友 原话内容」！",
                )
                return True

            if mentioned_users:
                m_id, m_name = mentioned_users[0]
                if not author_id:
                    author_id = m_id
                    author_raw_name = m_name or ""
                if m_name:
                    quote_text = quote_text.replace(f"@{m_name}", "").strip()
            quote_text = _strip_mention_tokens(quote_text, message)

            quote_text = quote_text.strip("“”\"「」 ")
            if not quote_text:
                await reply(message, "没读到要入典的文字内容，再发一次试试～")
                return True
            if len(quote_text) > 160:
                quote_text = quote_text[:159] + "…"

            if not author_id:
                author_id = message.sender_id
                author_raw_name = message.sender_name or ""

            author_milk_name, author_real_name = await _resolve_user_label(author_id, author_raw_name)
            roast = pick_hall_of_fame_roast()
            entry, is_new = await asyncio.to_thread(
                store.add_hall_of_fame_quote,
                chat_id=message.chat_id,
                source_message_id=source_msg_id,
                author_id=author_id,
                author_name=author_real_name,
                author_milk_name=author_milk_name,
                quote_text=quote_text,
                roast_text=roast,
                nominator_id=message.sender_id,
            )
            avatar_bytes = await _fetch_avatar_bytes(entry.author_id)
            poster_png = await asyncio.to_thread(
                render_hall_of_fame_poster,
                quote_text=entry.quote_text,
                author_name=entry.author_name,
                author_milk_name=entry.author_milk_name,
                roast_text=entry.roast_text,
                day=entry.created_day,
                entry_no=entry.entry_no,
                avatar_bytes=avatar_bytes,
            )
            status_prefix = (
                f"📜 已永久入典！第 #{entry.entry_no} 号群聊名场面诞生！"
                if is_new
                else f"📜 这句早已封神（第 #{entry.entry_no} 号典中典），重新裱一遍！"
            )
            caption = (
                f"{status_prefix}\n"
                f"「{entry.quote_text}」—— {entry.author_milk_name or entry.author_name}\n"
                f"{entry.roast_text}"
            )
            await reply_image(
                message, poster_png, caption,
                as_card_on_feishu=True, alt=f"群聊入典名场面 #{entry.entry_no}",
            )
            return True

        if capability == "milk_pair":
            await reply_milk_pair(message, reroll="换" in text)
            return True

        if (
            capability == "enterprise_emoji"
            and feishu_emoji_ids
            and (message.mentioned_bot or message.chat_type == "p2p")
        ):
            emoji_command = re.fullmatch(r"(?:奶龙|奶蛙)表情[ \t:：]*(.*)", text.strip())
            if emoji_command:
                name = emoji_command[1].strip().removeprefix("奶龙").strip()
                emoji_id = feishu_emoji_lookup.get(name.casefold())
                if emoji_id is None:
                    await reply(message, "可以点播这些小表情：" + "、".join(feishu_emoji_ids))
                    return True
                # 飞书富文本需要企业表情的原始 ID 字符串，避免长整数精度丢失。
                emotion = {"tag": "emotion", "emoji_type": emoji_id}
                result = await delivery.send(
                    message.chat_id,
                    {"post": {"zh_cn": {"content": [[emotion]]}}},
                    {"reply_to": message.message_id},
                )
                if not result.success:
                    LOGGER.warning("Feishu enterprise emoji reply failed: %s", result.error)
                return True

        # 明确要随机图时优先响应命令，不因引用图片或 @群友转去识图、点名。
        # 复用图库两类等概率抽图和已有发送护栏，只返回普通图片。
        if capability == "random_milk_image" and is_random_milk_command(text):
            asset = await asyncio.to_thread(
                store.random_milk_asset,
                external_only=is_external_platform,
            )
            if asset is None:
                await reply(message, "图库里还没有奶图，先发张奶龙或奶蛙图片给我收录吧。")
            else:
                result = await send_milk_image(
                    message, asset, hdr_probability=0, reply_to=True,
                )
                if result is None:
                    await reply(message, "这张奶图暂时不能发送，再试一次吧。")
                elif not result.success and (
                    result.error is None
                    or result.error.code not in {ErrorCode.TARGET_REVOKED, ErrorCode.SEND_TIMEOUT}
                ):
                    await reply(message, "奶图没发出去，稍后再试试。")
            return True

        if capability == "milk_avatar":
            character = parse_milk_avatar_command(text)
            if character is not None:
                try:
                    if channel.scope.platform == "feishu" or hasattr(
                        channel, "resolve_avatar"
                    ):
                        target_id = (
                            mentioned_users[0][0] if mentioned_users else message.sender_id
                        )
                        avatar_url = await channel.resolve_avatar(target_id)
                        if not avatar_url:
                            await reply(message, "暂时拿不到这个群友的头像。")
                            return True
                        async with httpx.AsyncClient(
                            timeout=httpx.Timeout(15, connect=5),
                            follow_redirects=True,
                        ) as client:
                            response = await client.get(avatar_url)
                            response.raise_for_status()
                            avatar_bytes = response.content
                    else:
                        target = await channel.resolve_image_target(message)
                        avatar_bytes = await channel.download_target(target)
                        if not avatar_bytes:
                            await reply(
                                message,
                                "QQ 暂时拿不到群友头像，请附带图片，"
                                "或回复一张图片再发送“奶龙化/奶蛙化”。",
                            )
                            return True
                    if not avatar_bytes or len(avatar_bytes) > MAX_IMAGE_BYTES:
                        await reply(message, "这个头像暂时无法处理。")
                        return True
                    image = await asyncio.to_thread(
                        render_milk_avatar,
                        avatar_bytes,
                        character,
                    )
                    result = await reply_image(message, image, "")
                    if not result.success:
                        await reply(message, "头像没发出去，稍后再试试。")
                except Exception:
                    LOGGER.exception("Milk avatar rendering failed")
                    await reply(message, "头像奶化失败，稍后再试试。")
                return True

        if capability == "milk_text":
            meme_request = parse_milk_meme_command(text)
            if meme_request is not None and (message.mentioned_bot or message.chat_type == "p2p"):
                requested_role, custom_caption = meme_request
                try:
                    raw_image: bytes | None = None
                    effective_role = requested_role
                    analysis_url: str | None = None
                    allow_shared_cdn = False
                    target = await resolve_image_target(channel, message)
                    if target.file_key:
                        raw_image = await download_target(channel, target)
                        analysis_url = target.analysis_url
                    asset_for_meme: AssetRecord | None = None
                    if raw_image is None:
                        asset_for_meme = await asyncio.to_thread(
                            store.random_milk_asset,
                            label=requested_role,
                            external_only=is_external_platform,
                        )
                        if asset_for_meme is None:
                            await reply(message, "图库里还没有可用的奶图，先发几张奶龙或奶蛙图吧！")
                            return True
                        raw_image = await asyncio.to_thread(asset_for_meme.path.read_bytes)
                        effective_role = effective_role or asset_for_meme.label
                        allow_shared_cdn = True
                    caption_text = custom_caption
                    if not caption_text:
                        # 飞书「配梗」或回复图片未写文案时，尝试让 Aily 看图现编一句超短爆笑梗。
                        if (
                            sticker_describer is not None
                            and (
                                channel.scope.platform == "feishu"
                                or not sticker_describer.requires_feishu_cdn
                            )
                            and (target.file_key or text.strip().startswith("配梗"))
                        ):
                            cdn_url = await resolve_analysis_image_url(
                                raw_image,
                                existing_url=analysis_url,
                                asset_id=asset_for_meme.id if asset_for_meme else None,
                                allow_shared_feishu=allow_shared_cdn,
                            )
                            if cdn_url or not sticker_describer.requires_feishu_cdn:
                                caption_text = (
                                    await sticker_describer.generate_meme_caption(
                                        raw_image,
                                        role=effective_role,
                                        image_url=cdn_url,
                                    )
                                    or ""
                                )
                        if not caption_text:
                            caption_text = pick_random_meme_caption(effective_role)
                    meme_png = await asyncio.to_thread(
                        render_milk_meme,
                        raw_image,
                        caption_text,
                        role=effective_role,
                    )
                    LOGGER.info(
                        "Milk meme generated platform=%s role=%s bytes=%d",
                        channel.scope.platform,
                        effective_role,
                        len(meme_png),
                    )
                    reply_note = (
                        f"「{caption_text}」· 自定义发「配字 你的文案」或「随机梗图」再来一张。"
                        if not custom_caption else ""
                    )
                    result = await reply_image(message, meme_png, reply_note)
                    if not result.success:
                        await reply(message, "梗图没发出去，稍后再试试。")
                except ValueError as error:
                    await reply(message, str(error))
                except Exception:
                    LOGGER.exception("Milk meme render failed")
                    await reply(message, "梗图制作失败，稍后再试试。")
                return True
            try:
                milk_text = parse_milk_text_command(text)
            except ValueError as error:
                if message.mentioned_bot or message.chat_type == "p2p":
                    await reply(message, str(error))
                    return True
                return False
            if (
                milk_text is not None
                and (message.mentioned_bot or message.chat_type == "p2p")
            ):
                if milk_text.text in {"帮助", "参数", "用法", "help"}:
                    await reply(message, MILK_TEXT_USAGE)
                else:
                    try:
                        is_sample = not milk_text.text
                        want_photo = milk_text.photo != "none" or is_sample
                        if want_photo:
                            photo_role = (
                                milk_text.photo
                                if milk_text.photo in {"nailong", "naiwa"}
                                else (
                                    milk_text.character
                                    if milk_text.character in {"nailong", "naiwa"}
                                    else None
                                )
                            )
                            asset = await asyncio.to_thread(
                                store.random_milk_asset,
                                label=photo_role,
                                external_only=is_external_platform,
                            )
                            if asset is not None:
                                raw_bytes = await asyncio.to_thread(asset.path.read_bytes)
                                chosen_caption = (
                                    milk_text.text or pick_random_meme_caption(asset.label)
                                )
                                image = await asyncio.to_thread(
                                    render_milk_meme,
                                    raw_bytes,
                                    chosen_caption,
                                    role=asset.label,
                                )
                                caption = (
                                    f"随机奶图梗图「{chosen_caption}」：自定义发「奶峰生成器 你的文字」或「配字 文案」，查参数发「奶峰生成器 帮助」。"
                                    if is_sample else ""
                                )
                                result = await reply_image(message, image, caption)
                                if not result.success:
                                    await reply(message, "奶图梗图没发出去，稍后再试试。")
                                return True
                        if is_sample:
                            milk_text = replace(
                                milk_text,
                                text=pick_random_meme_caption(),
                            )
                        if channel.scope.platform == "qq":
                            # QQ 适配器会移除透明通道，先合成奶油底，避免透明区域变成黑底。
                            # QQ 当前富媒体发送只保留 PNG 首帧；仍保留随机倾斜和错位的字形。
                            milk_text = replace(milk_text, background="cream", motion="static")
                        image = await asyncio.to_thread(render_milk_text, milk_text)
                        caption = (
                            "随机样图：自定义发「奶峰生成器 你的文字」，查参数发「奶峰生成器 帮助」。"
                            if is_sample else ""
                        )
                        result = await reply_image(message, image, caption)
                        if not result.success:
                            await reply(message, "奶字图片没发出去，稍后再试试。")
                    except ValueError as error:
                        await reply(message, str(error))
                    except Exception:
                        LOGGER.exception("Milk text render failed")
                        await reply(message, "奶字制作失败，稍后再试试。")
                return True

        if (
            capability == "milk_name_for_other"
            and message.mentioned_bot
            and mentioned_users
            and custom_milk_name is None
            and is_milk_name_grant_for_other_command(text)
        ):
            # 只有明确说“给某人求赐名”才替群友起名；普通求赐名仍只作用于本人。
            user_id, mention_name = mentioned_users[0]
            existing = await asyncio.to_thread(store.milk_name_for_user, user_id)
            already_named = existing is not None
            member = await asyncio.to_thread(store.milk_family_member, user_id)
            display_name = mention_name or (
                member.display_name if member and member.display_name else None
            )
            if not display_name:
                display_name = await contact_resolver.resolve(user_id, fallback="这位奶友")
            display_name = display_name.strip() or "这位奶友"
            if existing is None:
                await asyncio.to_thread(
                    store.record_milk_family_member, user_id, display_name=display_name
                )
            # 明确替人求赐名就是重抽入口：存储层在写锁内排除旧名并保证全局不撞名。
            existing = await asyncio.to_thread(
                store.assign_milk_name,
                user_id,
                original_name=display_name,
                milk_name=make_milk_name(display_name),
                name_options=await current_milk_name_options(),
            )
            await reply_with_speech(
                message,
                format_milk_name_for_other(
                    display_name, existing.milk_name, existing=already_named
                ),
                format_milk_name_speech(existing.milk_name),
            )
            await request_milk_name_image(message, existing.milk_name)
            return True

        if (
            capability == "milk_name"
            and (is_milk_name_command(text) or custom_milk_name is not None)
            and (message.mentioned_bot or message.chat_type != "group")
        ):
            # 指令只给发送者本人起名，优先于群友点名和引用图片逻辑。
            # 已有真实原昵称不重复查询；系统兜底留下的空缺允许后续补全。
            if custom_milk_name == "":
                await reply(message, "发送「取奶名 奶狗」，把奶狗换成你想要的名字就行。")
                return True
            if not message.sender_id:
                command = "取奶名 你想要的名字" if custom_milk_name is not None else "求赐名"
                await reply(message, f"暂时拿不到你的身份，请重新发送「{command}」试试。")
                return True
            assigned = await asyncio.to_thread(store.milk_name_for_user, message.sender_id)
            name_known = assigned is not None and assigned.original_name_known
            if name_known:
                display_name = assigned.original_name
            else:
                member = await asyncio.to_thread(store.milk_family_member, message.sender_id)
                display_name = message.sender_name or (
                    member.display_name
                    if member and member.display_name not in LEGACY_NAME_FALLBACKS else None
                )
                display_name = display_name.strip() if display_name else ""
                if not display_name:
                    try:
                        display_name = await contact_resolver.resolve(
                            message.sender_id, fallback=""
                        )
                    except Exception:
                        LOGGER.warning(
                            "Milk name lookup failed instance=%s", channel.scope.instance_id
                        )
                    display_name = display_name.strip() if isinstance(display_name, str) else ""
                name_known = bool(display_name)
                if name_known:
                    await asyncio.to_thread(
                        store.record_milk_family_member, message.sender_id,
                        display_name=display_name,
                    )
                else:
                    display_name = "神秘奶友"
            try:
                assigned = await asyncio.to_thread(
                    store.assign_milk_name,
                    message.sender_id,
                    original_name=display_name,
                    milk_name=(
                        custom_milk_name
                        if custom_milk_name is not None else make_milk_name(display_name)
                    ),
                    name_options=(
                        None
                        if custom_milk_name is not None
                        else await current_milk_name_options()
                    ),
                    original_name_known=name_known,
                    exact_name=custom_milk_name is not None,
                    weekly_limit=custom_milk_name is not None,
                )
            except ValueError as error:
                if custom_milk_name is None:
                    raise
                await reply(message, str(error))
                return True
            if custom_milk_name is not None:
                if channel.scope.platform == "qq":
                    await delivery.send(
                        message.chat_id,
                        {
                            "card": {},
                            "text": (
                                "奶名证书\n"
                                "专属自选奶名已登记\n"
                                f"当前奶名：{assigned.milk_name}\n"
                                "提示：「取奶名」每 7 天可成功一次，/求赐名 不限次数。"
                            ),
                        },
                        {"reply_to": message.message_id},
                    )
                else:
                    await reply(
                        message,
                        f"你的奶名是「{assigned.milk_name}」，已经记住啦。\n"
                        "以后抽奶签就喊这个名字。「取奶名」每 7 天成功一次，"
                        "「求赐名」可无限次随机换名。",
                    )
            elif channel.scope.platform == "qq":
                origin_line = (
                    f"原昵称：{assigned.original_name}\n"
                    if assigned.original_name_known else ""
                )
                await delivery.send(
                    message.chat_id,
                    {
                        "card": {},
                        "text": (
                            "奶名证书\n"
                            "已为你分配专属奶名\n"
                            f"{origin_line}"
                            f"新奶名：{assigned.milk_name}\n"
                            "提示：想换一个，再发 /求赐名 就行（不限次数）。"
                        ),
                    },
                    {"reply_to": message.message_id},
                )
            else:
                await reply_with_speech(
                    message,
                    format_milk_name_grant(
                        assigned.original_name, assigned.milk_name,
                        original_name_known=assigned.original_name_known,
                    ),
                    format_milk_name_speech(assigned.milk_name),
                )
            return True

        collection_command = (
            parse_fortune_collection_command(text)
            if capability == "milk_fortune" else None
        )
        if capability == "milk_fortune" and (
            is_milk_fortune_command(text) or collection_command
        ):
            if not message.sender_id:
                await reply(message, "暂时拿不到你的身份，请重新发送奶签命令。")
                return True
            day = datetime.now(LOCAL_TIMEZONE).date().isoformat()
            if is_milk_fortune_command(text):
                fortune = await asyncio.to_thread(
                    store.draw_milk_fortune,
                    chat_id=message.chat_id, sender_id=message.sender_id, day=day,
                )
                quote = await asyncio.to_thread(
                    store.daily_quote,
                    chat_id=message.chat_id,
                    sender_id=message.sender_id,
                    day=day,
                    character=fortune.character,
                )
                quote_text = quote.text if quote else None
                quote_source = quote_attribution(
                    source=quote.source,
                    speaker=quote.speaker,
                ) if quote else None
                milk_name = await fortune_milk_name(message)
                await reply_card(
                    message,
                    build_milk_fortune_card(
                        fortune,
                        day=day,
                        milk_name=milk_name,
                        quote_text=quote_text,
                        quote_source=quote_source,
                    ),
                    format_milk_fortune(
                        fortune,
                        day=day,
                        milk_name=milk_name,
                        quote_text=quote_text,
                        quote_source=quote_source,
                    ),
                )
                return True
            command, argument = collection_command
            if command == "奶签详情":
                try:
                    requested_day = datetime.strptime(argument, "%Y-%m-%d").date().isoformat()
                except ValueError:
                    await reply(message, "请发送「奶签详情 2026-11-04」，日期格式为 年-月-日。")
                    return True
                fortune = await asyncio.to_thread(
                    store.milk_fortune_on,
                    chat_id=message.chat_id, sender_id=message.sender_id, day=requested_day,
                )
                if fortune is None:
                    await reply(message, "那天没有收藏奶签。发送「奶签历史」查看已收藏的日期。")
                else:
                    milk_name = await fortune_milk_name(message)
                    await reply_card(
                        message,
                        build_milk_fortune_card(
                            fortune, day=requested_day, historical=True, milk_name=milk_name,
                        ),
                        format_milk_fortune(
                            fortune, day=requested_day, milk_name=milk_name,
                        ).replace(
                            "今日奶运：", "奶签回看：", 1
                        ),
                    )
                return True
            if argument and (not re.fullmatch(r"[0-9]{1,5}", argument)
                             or not 1 <= int(argument) <= 10000):
                await reply(message, "页码请填 1 到 10000，例如「奶签历史 2」。")
                return True
            collection = await asyncio.to_thread(
                store.milk_fortune_collection,
                chat_id=message.chat_id, sender_id=message.sender_id, today=day,
                page=int(argument or "1"),
            )
            if collection.page > collection.pages:
                await reply(message, f"目前共 {collection.pages} 页，请发送「奶签历史 1」回看。")
                return True
            milk_name = await fortune_milk_name(message)
            summary = format_fortune_collection(
                collection, history=command == "奶签历史", milk_name=milk_name,
            )
            card = _handdrawn_card(
                summary=summary.splitlines()[0], pill="奶签收藏",
                title=summary.splitlines()[0],
                subtitle="只展示你在当前聊天中收藏的奶签",
                # 每套签面共用一个面板；百级收藏按段落展示，避免每一行都占一张容器。
                elements=[
                    _theme_panel([(line, "on_panel", False) for line in paragraph.splitlines()])
                    for paragraph in "\n".join(summary.splitlines()[1:]).split("\n\n")
                    if paragraph
                ],
            )
            await reply_card(message, card, summary)
            return True

        # QQ 用发送者的可靠身份直接领图，不依赖群成员 @ 或昵称解析。
        # on_message 已登记发送者；图片仍优先走识图，飞书保留原来的群友点名。
        if (
            capability == "qq_milk_family"
            and channel.scope.platform == "qq"
            and message.mentioned_bot
            and text.strip() in {"接奶", "奶家人"}
            and not has_direct_image(message)
        ):
            member = await asyncio.to_thread(store.milk_family_member, message.sender_id)
            display_name = message.sender_name or (
                member.display_name if member and member.display_name else None
            ) or "奶友"
            asset = await asyncio.to_thread(
                store.random_milk_asset,
                external_only=is_external_platform,
            )
            if asset:
                await send_milk_image(
                    message,
                    asset,
                    hdr_probability=0,
                    reply_to=True,
                    caption=f"{display_name}，奶家人接奶！🥛",
                )
            else:
                await reply(
                    message,
                    f"{display_name}，你已经是奶家人啦！"
                    "图鉴里还没有奶图，先发张奶龙或奶蛙图片给我收录吧。",
                )
            return True
        # “回复图片后 @我”优先走识图。否则图片回复会被误判成奶家人点名。
        if (
            capability == "milk_family_lookup"
            and message.mentioned_bot
            and mentioned_users
            and not has_direct_image(message)
            and not (message.reply_to_message_id or _raw_parent_id(message))
        ):
            user_id, mention_name = mentioned_users[0]
            member = await asyncio.to_thread(store.milk_family_member, user_id)
            display_name = mention_name or (
                member.display_name if member and member.display_name else None
            )
            if not display_name:
                display_name = await contact_resolver.resolve(
                    user_id,
                    fallback="这位奶友",
                )
            if member is None:
                await reply(message, format_milk_family_check(display_name, None))
                return True
            assigned = await asyncio.to_thread(store.milk_name_for_user, user_id)
            if assigned is None:
                assigned = await asyncio.to_thread(
                    store.assign_milk_name,
                    user_id,
                    original_name=display_name,
                    milk_name=make_milk_name(display_name),
                    name_options=await current_milk_name_options(),
                )
            await reply(
                message,
                format_milk_name_for_other(
                    display_name, assigned.milk_name, existing=True
                ),
            )
            await request_milk_name_image(message, assigned.milk_name)
            return True

        requested_topics = (
            parse_douyin_topic_request(text)
            if capability == "douyin_topic" else ()
        )
        if capability == "douyin_topic" and message.mentioned_bot and requested_topics:
            videos = await cached_douyin_videos(requested_topics)
            if not videos:
                await reply(message, "这个话题暂时没有找到可用视频，换个 #话题 试试。")
                return True
            video = choose_douyin_video(videos, keywords=requested_topics)
            await reply(message, f"来点#{video.keyword}：{video.url}")
            return True

        if capability == "hdr_milk_image" and is_hdr_milk_command(text):
            asset = await asyncio.to_thread(
                store.random_milk_asset,
                external_only=is_external_platform,
            )
            if asset:
                await send_milk_image(message, asset, hdr_probability=1.0, reply_to=True)
            else:
                await reply(message, "还没有可用奶图，先发几张奶龙或奶蛙吧。")
            return True

        if capability == "weird_image" and text.strip() in {"标怪图", "取消怪图"}:
            reference_id = message.reply_to_message_id or _raw_parent_id(message)
            if not reference_id:
                await reply(message, "请回复一张奶图，再发“标怪图”或“取消怪图”。")
                return True
            weird = text.strip() == "标怪图"
            asset = await asyncio.to_thread(store.mark_weird_reference, reference_id, weird)
            if asset is None:
                await reply(message, "没找到这张奶图，请先发给我识别，再回复图片标记。")
            else:
                action = "已加入怪图池" if weird else "已移出怪图池"
                await reply(message, f"图鉴 #{asset.id:04d} {action}。")
            return True

        corrected_label = (
            parse_correction_command(text)
            if capability == "image_correction" else None
        )
        if corrected_label:
            reference_id = message.reply_to_message_id or _raw_parent_id(message)
            if not reference_id:
                await reply(message, "请回复原图片或我的接龙图片，再发送“纠正为奶龙/奶蛙/其他”。")
                return True
            correction = await asyncio.to_thread(
                store.correct_label,
                reference_id,
                corrected_label,
            )
            if not correction:
                await reply(message, "没有找到这张图的识别记录，请重新发送图片后再纠正。")
                return True
            if correction.new_label in {"nailong", "naiwa"}:
                services.notify_catalog_changed()
            display_label = DISPLAY_LABELS[correction.new_label]
            if correction.old_label == correction.new_label:
                text = f"已确认：图鉴 #{correction.asset_id:04d} 是{display_label}。"
            else:
                old_label = DISPLAY_LABELS[correction.old_label]
                text = (
                    f"已纠正：图鉴 #{correction.asset_id:04d} "
                    f"从{old_label}改为{display_label}。"
                )
            await reply(message, text)
            return True

        if capability == "daily_stats" and is_daily_stats_command(text):
            stats = await asyncio.to_thread(store.daily_stats, message.chat_id)
            await reply_card(
                message,
                build_daily_stats_card(stats),
                format_daily_stats(stats),
            )
            return True

        if capability == "catalog" and is_catalog_command(text):
            assets = await asyncio.to_thread(
                store.catalog_assets,
                external_only=is_external_platform,
            )
            if not assets:
                await reply(message, "图鉴还没有收集到群聊表情，先发几张奶图吧。")
                return True
            stats = await asyncio.to_thread(store.catalog_stats)
            await reply_catalog(message, assets, stats)
            return True

        if capability == "guess_game" and is_guess_start_command(text):
            await start_guess(message)
            return True

        if capability == "guess_game" and is_guess_reveal_command(text):
            async with guess_lock:
                round_ = await asyncio.to_thread(
                    store.open_guess_round,
                    chat_id=message.chat_id,
                )
                if round_:
                    await asyncio.to_thread(
                        store.close_guess_round,
                        round_id=round_.id,
                    )
            if not round_:
                await reply(message, format_guess_no_open_round())
                return True
            await reply(message, format_guess_reveal(round_))
            return True

        if capability == "guess_game" and is_guess_ranking_command(text):
            rankings = await asyncio.to_thread(
                store.guess_ranking,
                chat_id=message.chat_id,
            )
            await reply(message, format_guess_ranking(rankings))
            return True

        if capability == "hunter_ranking" and is_hunter_ranking_command(text):
            hunters = await asyncio.to_thread(store.hunter_rankings)
            await reply(message, format_hunter_ranking(hunters))
            return True

        guess_label = (
            parse_guess_answer(text)
            if capability == "guess_game" else None
        )
        if guess_label and (
            not message.mentioned_bot or getattr(channel, "guess_answers_with_mention", False)
        ):
            await settle_guess(message, guess_label)
            return True

        return False

    async def reply_usage(message, *, unknown_command: bool = False) -> None:
        text = format_help_message(
            args.daily_report_time,
            platform=channel.scope.platform,
            allow_proactive=getattr(channel, "allow_proactive", False),
            speech_enabled=services.speech_client is not None,
        )
        suggestion = None
        if unknown_command:
            raw_text = message.body_text or message.content_text
            excluded: set[str] = set()
            if channel.scope.platform == "qq":
                excluded.add("奶蛙大赛")
            suggestion = suggest_command(
                raw_text,
                exclude_commands=excluded,
            )
            if suggestion:
                command, description, section = suggestion
                text = (
                    f"你是不是想用「{command}」？\n"
                    f"{description}。\n\n"
                    f"发送「help {section}」查看这一类指令。"
                )
            else:
                text = "没认出这个指令。\n\n" + text
        if channel.scope.platform == "feishu":
            # 只有长帮助放进话题，识图、奶签等其他回复保持普通消息。
            await reply_card(
                message, build_help_card(text), text,
                in_thread=message.chat_type in {"group", "topic"},
            )
        elif channel.scope.platform == "qq":
            if suggestion:
                command, _, section = suggestion
                buttons: tuple[tuple[tuple[str, str, bool], ...], ...] = ((
                    (command, command, True),
                    (f"查看{section}", f"help {section}", True),
                    ("返回目录", "help", True),
                ),)
            else:
                buttons = build_qq_help_buttons(
                    None,
                    speech_enabled=services.speech_client is not None,
                )
            await delivery.send(
                message.chat_id,
                {"text": text, "command_buttons": buttons},
                {"reply_to": message.message_id},
            )
        else:
            await reply(message, text)

    async def start_guess(message, *, reuse_open: bool = False) -> None:
        async with guess_lock:
            # 随口发起的挑战沿用群里未揭晓的题，避免覆盖其他人正在猜的那局。
            round_ = None
            if reuse_open:
                round_ = await asyncio.to_thread(store.open_guess_round, chat_id=message.chat_id)
                if round_ and not await is_asset_allowed_for_channel(round_.asset):
                    await asyncio.to_thread(store.close_guess_round, round_id=round_.id)
                    round_ = None
            if round_ is None:
                round_ = await asyncio.to_thread(
                    store.start_guess_round,
                    chat_id=message.chat_id,
                    external_only=is_external_platform,
                )
        if not round_ or not await is_asset_allowed_for_channel(round_.asset):
            await reply(message, format_guess_no_assets())
            return
        # 出题只露原图的一块局部，放大后发出来；裁剪失败（图损坏等）才回退发完整图。
        puzzle = await asyncio.to_thread(
            try_make_puzzle_image,
            round_.asset.path.read_bytes(),
        )
        prompt = format_guess_prompt(
            mentioned_answers=getattr(channel, "guess_answers_with_mention", False)
        )
        if puzzle is not None:
            await reply_image(message, puzzle, prompt)
        else:
            await reply_image(message, round_.asset.path, prompt)

    async def settle_guess(message, guess_label: str) -> None:
        # 群消息常拿不到 sender_name，为空时按 open_id 反查通讯录真名，兜底“神秘奶友”。
        display_name = message.sender_name
        if not display_name:
            display_name = await contact_resolver.resolve(message.sender_id)
        async with guess_lock:
            round_ = await asyncio.to_thread(
                store.open_guess_round,
                chat_id=message.chat_id,
            )
            result = await asyncio.to_thread(
                store.settle_guess_round,
                chat_id=message.chat_id,
                guess=guess_label,
                sender_id=message.sender_id,
                display_name=display_name,
            )
        if result is None:
            # 没有进行中的局，静默忽略，避免把群聊里正常的“奶龙/奶蛙”闲聊都怼回去。
            return
        if result.first_correct:
            # 答对后亮出完整原图，让大家看清这局到底是哪张。
            caption = format_guess_correct(result, display_name)
            if round_ and await is_asset_allowed_for_channel(round_.asset):
                await reply_image(message, round_.asset.path, caption)
            else:
                await reply(message, caption)
        elif result.already_settled:
            await reply(message, format_guess_already_settled())
        elif not result.correct:
            await reply(message, format_guess_wrong())

    async def continue_chain(
        message,
        observation: ObservationRecord,
        prediction: Prediction,
        *,
        include_prediction: bool = False,
    ) -> None:
        if not message.mentioned_bot and not await asyncio.to_thread(
            store.proactive_enabled, message.chat_id
        ):
            return
        async with chain_lock:
            if services.chain_selector:
                reply_asset = await asyncio.to_thread(
                    services.chain_selector.select,
                    observation.asset,
                    message.chat_id,
                    external_only=is_external_platform,
                )
            else:
                reply_asset = await asyncio.to_thread(
                    store.next_chain_asset,
                    chat_id=message.chat_id,
                    label=observation.asset.label,
                    exclude_sha256=observation.asset.sha256,
                    external_only=is_external_platform,
                )
            if not reply_asset:
                LOGGER.warning("No reply asset available for label=%s", observation.asset.label)
                if message.mentioned_bot:
                    if include_prediction:
                        await reply_mention_result(message, observation, prediction)
                    else:
                        await reply(message, format_prediction(prediction))
                return

            caption = format_chain_caption(observation)
            if include_prediction:
                rarity = await asyncio.to_thread(store.asset_rarity, observation.asset.id)
                caption += "\n" + format_mention_reply(observation, prediction, rarity)
                if channel.scope.platform == "qq":
                    caption += "\n输入 / 可一键抽签、开盲盒、听奶蛙大笑"
            result = await send_milk_image(
                message,
                reply_asset,
                # 接龙频率较高，固定发普通图片，避免高亮或闪烁影响群友。
                hdr_probability=0,
                reply_to=True,
                caption=caption,
            )
            if result and result.success and result.message_id:
                await asyncio.to_thread(
                    store.attach_response,
                    observation.id,
                    result.message_id,
                )

    async def reply_mention_result(
        message,
        observation: ObservationRecord,
        prediction: Prediction,
    ):
        # 稀有度只对真正入典的奶龙/奶蛙图有意义，“其他”不算稀有度。
        rarity = None
        if observation.asset.label in {"nailong", "naiwa"}:
            rarity = await asyncio.to_thread(store.asset_rarity, observation.asset.id)
        fallback_text = format_mention_reply(observation, prediction, rarity)
        result = await reply_card(
            message,
            build_prediction_card(
                observation,
                prediction,
                rarity,
            ),
            fallback_text,
        )
        if result.success and result.message_id:
            await asyncio.to_thread(
                store.attach_response,
                observation.id,
                result.message_id,
            )
        return result

    async def send_pending_daily_reports(report_day: str) -> bool:
        # QQ 群已取消定时含奶量播报，避免借用户 5 分钟被动窗口突袭发送或每分钟报错轮询。
        if channel.scope.platform == "qq":
            return True
        targets = await asyncio.to_thread(
            store.pending_daily_report_targets,
            report_day,
        )
        if targets:
            LOGGER.info(
                "Daily report pending report_day=%s targets=%d",
                report_day,
                len(targets),
            )
        all_sent = True
        for target in targets:
            if not channel.scope.owns("chat", target.chat_id):
                continue
            try:
                stats = await asyncio.to_thread(
                    store.daily_stats,
                    target.chat_id,
                    day=target.report_day,
                )
                banner_variant, card_banner = choose_card_banner()
                result = await delivery.send(
                    target.chat_id,
                    {
                        "card": build_banner_reply_card(
                            build_daily_stats_card(
                                stats,
                                title="每日含奶量播报",
                            ),
                            mention_open_id=None,
                            banner_variant=banner_variant,
                        ),
                        "card_banner": card_banner,
                        "fallback_text": f"每日含奶量播报\n{format_daily_stats(stats)}",
                    },
                )
                if (
                    not result.success
                    and not (
                        result.error
                        and result.error.code in {
                            ErrorCode.TARGET_REVOKED, ErrorCode.SEND_TIMEOUT
                        }
                    )
                ):
                    LOGGER.warning(
                        "Daily report card failed; falling back to plain text "
                        "chat_hash=%s error=%s",
                        store.identity_hash(target.chat_id),
                        result.error,
                    )
                    result = await delivery.send(
                        target.chat_id,
                        {"text": f"每日含奶量播报\n{format_daily_stats(stats)}"},
                    )
                if not result.success:
                    all_sent = False
                    if (
                        result.error
                        and result.error.code == ErrorCode.TARGET_REVOKED
                    ):
                        # 机器人已被踢出该群，标记失效，不再反复尝试刷错误日志。
                        await asyncio.to_thread(store.deactivate_chat, target.chat_id)
                        LOGGER.warning(
                            "Deactivated revoked chat chat_hash=%s",
                            store.identity_hash(target.chat_id),
                        )
                        continue
                    LOGGER.error(
                        "Failed to send daily report chat_hash=%s error=%s",
                        store.identity_hash(target.chat_id),
                        result.error,
                    )
                    continue
                await asyncio.to_thread(
                    store.mark_daily_report_sent,
                    chat_id=target.chat_id,
                    report_day=target.report_day,
                    response_message_id=result.message_id,
                )
                LOGGER.info(
                    "Sent daily report chat_hash=%s report_day=%s",
                    store.identity_hash(target.chat_id),
                    target.report_day,
                )
            except Exception:
                all_sent = False
                LOGGER.exception(
                    "Daily report failed chat_hash=%s report_day=%s",
                    store.identity_hash(target.chat_id),
                    target.report_day,
                )
        return all_sent

    async def load_catalog_document_hashes() -> dict[str, str]:
        """返回图鉴章节里现有图片的「素材 token → 内容指纹」；没算过的素材下载一次后缓存。"""
        tokens = await catalog_document.list_section_image_tokens()
        cached = await asyncio.to_thread(
            store.catalog_document_image_hashes,
            document_id=args.catalog_document_id,
        )
        for token in tokens:
            if token in cached:
                continue
            image_bytes = await catalog_document.download_media(token)
            cached[token] = await asyncio.to_thread(try_content_hash, image_bytes)
            await asyncio.to_thread(
                store.record_catalog_document_image_hash,
                document_id=args.catalog_document_id,
                file_token=token,
                content_hash=cached[token],
            )
        return {
            token: cached[token]
            for token in tokens
            if cached.get(token) is not None
        }

    async def sync_catalog_document_once() -> tuple[int, int]:
        if not catalog_document or not args.catalog_document_id:
            return 0, 0
        synced_count = 0
        failed_count = 0
        async with catalog_sync_lock:
            try:
                records = await asyncio.to_thread(
                    store.pending_catalog_document_sync,
                    document_id=args.catalog_document_id,
                    limit=CATALOG_SYNC_BATCH_LIMIT,
                )
                if not records:
                    return 0, 0
                # 同一张图换个尺寸或编码字节 hash 就变了，追加前按内容指纹和文档里已有的图比一遍。
                # 文档指纹拿不全时宁可这轮不追加新图，等下一轮重试，避免把重复图放进文档。
                known_hashes: dict[str, str] | None
                try:
                    known_hashes = await load_catalog_document_hashes()
                except Exception:
                    known_hashes = None
                    failed_count += 1
                    LOGGER.exception("Failed to load catalog document image hashes")

                consecutive_failures = 0
                for record in records:
                    image_block_id = record.image_block_id
                    file_token = record.file_token
                    asset_hash: str | None = None
                    try:
                        if not image_block_id:
                            if known_hashes is None:
                                continue
                            asset_hash = await asyncio.to_thread(
                                try_file_content_hash,
                                record.asset.path,
                            )
                            duplicate_of = (
                                find_duplicate(asset_hash, known_hashes)
                                if asset_hash
                                else None
                            )
                            if duplicate_of:
                                await asyncio.to_thread(
                                    store.mark_catalog_document_duplicate,
                                    document_id=args.catalog_document_id,
                                    asset_id=record.asset.id,
                                    duplicate_of=duplicate_of,
                                )
                                LOGGER.info(
                                    "Catalog document image skipped as duplicate "
                                    "asset_id=%d duplicate_of=%s",
                                    record.asset.id,
                                    duplicate_of,
                                )
                                continue
                            if asset_hash:
                                # 先占位，同一批里后面内容相同的图即使这张还没传完也会被拦下。
                                known_hashes[f"asset:{record.asset.id}"] = asset_hash

                            parent_block_id = record.parent_block_id
                            if not parent_block_id:
                                parent_block_id = (
                                    await catalog_document.resolve_target_column()
                                )
                                await asyncio.to_thread(
                                    store.mark_catalog_document_target_assigned,
                                    document_id=args.catalog_document_id,
                                    asset_id=record.asset.id,
                                    parent_block_id=parent_block_id,
                                )
                            image_block_id = await catalog_document.create_image_block(
                                parent_block_id=parent_block_id,
                                client_token=catalog_document.client_token(
                                    record.asset.sha256,
                                    "create-image-block",
                                ),
                            )
                            await asyncio.to_thread(
                                store.mark_catalog_document_block_created,
                                document_id=args.catalog_document_id,
                                asset_id=record.asset.id,
                                image_block_id=image_block_id,
                            )

                        if not file_token:
                            file_token = await catalog_document.upload_image(
                                record.asset.path,
                                image_block_id=image_block_id,
                            )
                            await asyncio.to_thread(
                                store.mark_catalog_document_media_uploaded,
                                document_id=args.catalog_document_id,
                                asset_id=record.asset.id,
                                image_block_id=image_block_id,
                                file_token=file_token,
                            )

                        await catalog_document.replace_image(
                            image_block_id=image_block_id,
                            file_token=file_token,
                            client_token=catalog_document.client_token(
                                record.asset.sha256,
                                "replace-image",
                            ),
                        )
                        await asyncio.to_thread(
                            store.mark_catalog_document_synced,
                            document_id=args.catalog_document_id,
                            asset_id=record.asset.id,
                            image_block_id=image_block_id,
                            file_token=file_token,
                        )
                        if asset_hash:
                            # 刚上传的素材本地就有原图，直接记指纹，下一轮不用再下载。
                            await asyncio.to_thread(
                                store.record_catalog_document_image_hash,
                                document_id=args.catalog_document_id,
                                file_token=file_token,
                                content_hash=asset_hash,
                            )
                        synced_count += 1
                        consecutive_failures = 0
                        LOGGER.info(
                            "Catalog document image synced asset_id=%d block_id=%s",
                            record.asset.id,
                            image_block_id,
                        )
                    except Exception as error:
                        failed_count += 1
                        consecutive_failures += 1
                        next_attempt = record.attempt_count + 1
                        should_pause = next_attempt >= CATALOG_SYNC_MAX_ATTEMPTS
                        retry_delay_seconds = min(
                            args.catalog_sync_retry_seconds
                            * (1 << min(record.attempt_count, 6)),
                            MAX_CATALOG_SYNC_RETRY_SECONDS,
                        )
                        await asyncio.to_thread(
                            store.mark_catalog_document_sync_failed,
                            document_id=args.catalog_document_id,
                            asset_id=record.asset.id,
                            error=str(error),
                            retry_delay_seconds=retry_delay_seconds,
                            pause=should_pause,
                        )
                        LOGGER.exception(
                            "Catalog document sync failed asset_id=%d attempt=%d "
                            "paused=%s retry_in_seconds=%d",
                            record.asset.id,
                            next_attempt,
                            should_pause,
                            retry_delay_seconds,
                        )
                        if consecutive_failures >= CATALOG_SYNC_MAX_CONSECUTIVE_FAILURES:
                            LOGGER.warning(
                                "Catalog document sync aborted batch after %d consecutive failures",
                                consecutive_failures,
                            )
                            break
            finally:
                _trim_process_memory()
        return synced_count, failed_count

    async def catalog_document_sync_loop() -> None:
        if not catalog_document:
            return
        catalog_sync_event.set()

        while True:
            with suppress(TimeoutError):
                await asyncio.wait_for(
                    catalog_sync_event.wait(),
                    timeout=args.catalog_sync_retry_seconds,
                )
            catalog_sync_event.clear()
            synced_count, _ = await sync_catalog_document_once()
            if synced_count:
                catalog_sync_event.set()

    def build_contest_card_payload(
        card: dict[str, Any],
        plain: str,
        *,
        mention_open_id: str | None = None,
    ) -> dict[str, Any]:
        """构造大赛专属的奶龙横幅卡片（正文直接展开，不折叠）；非飞书回退纯文本。"""
        if channel.scope.platform != "feishu":
            return {"text": plain}
        banner_variant, card_banner = choose_card_banner()
        wrapped = build_banner_reply_card(
            card,
            mention_open_id=mention_open_id,
            banner_variant=banner_variant,
            collapsible=False,
        )
        return {
            "card": wrapped,
            "card_banner": card_banner,
            "fallback_text": plain,
        }

    async def contest_submission_counts() -> dict[str, int] | None:
        count_submissions = getattr(channel, "count_contest_submissions", None)
        if channel.scope.platform != "feishu" or count_submissions is None:
            return None
        try:
            raw_counts = await asyncio.wait_for(
                count_submissions(tuple(track.wiki_token for track in CONTEST_TRACKS)),
                timeout=10,
            )
            return {track.key: raw_counts[track.wiki_token] for track in CONTEST_TRACKS}
        except Exception:
            LOGGER.warning("Failed to read contest submission counts", exc_info=True)
            return None

    async def contest_promo_card(
        today: date,
        *,
        mention_all: bool = False,
        entry_count: int | None = None,
    ) -> tuple[dict[str, Any], str]:
        if get_contest_phase(today).key != "submission":
            return build_promo_card(today, mention_all=mention_all)
        if channel.scope.platform == "feishu":
            counts = await contest_submission_counts()
            return build_promo_card(
                today,
                entry_count=None,
                submission_count=sum(counts.values()) if counts is not None else None,
                mention_all=mention_all,
            )
        if entry_count is None:
            counts = await asyncio.to_thread(store.contest_track_counts)
            entry_count = sum(counts.values())
        return build_promo_card(today, entry_count=entry_count, mention_all=mention_all)

    async def contest_showcase_pool(
        track_key: str | None = None,
    ) -> tuple[
        list[ContestEntryRecord],
        list[tuple[str, ContestDocumentWork]],
        dict[str, int] | None,
    ]:
        registrations = await asyncio.to_thread(
            store.list_contest_entries, track_key=track_key, limit=-1,
        )
        read_submissions = getattr(channel, "list_contest_submissions", None)
        if channel.scope.platform != "feishu" or read_submissions is None:
            return registrations, [], None
        try:
            raw = await asyncio.wait_for(
                read_submissions(tuple(track.wiki_token for track in CONTEST_TRACKS)),
                timeout=10,
            )
            counts = {track.key: len(raw[track.wiki_token]) for track in CONTEST_TRACKS}
        except Exception:
            LOGGER.warning("Failed to read works for contest showcase", exc_info=True)
            return registrations, [], None

        # 群里投稿会同步写赛道表，已编号的作品沿用原有热度、封面和编号。
        registered_authors = {
            (item.track_key, item.title.casefold(), item.author_hash) for item in registrations
        }
        registered_names = {
            (item.track_key, item.title.casefold(), item.author_name) for item in registrations
        }
        documents = []
        for track in CONTEST_TRACKS:
            if track_key and track.key != track_key:
                continue
            for work in raw[track.wiki_token]:
                title = work.title.casefold()
                if work.author_open_id:
                    author_hash = store.identity_hash(
                        channel.scope.key("user", work.author_open_id),
                    )
                    if (track.key, title, author_hash) in registered_authors:
                        continue
                if work.author_name and (track.key, title, work.author_name) in registered_names:
                    continue
                documents.append((track.key, work))
        return registrations, documents, counts

    async def pick_contest_showcase(
        track_key: str | None, rotation_day: date | None = None,
    ) -> ShowcaseWork | None:
        registrations, documents, _ = await contest_showcase_pool(track_key)
        works: list[ShowcaseWork] = [*documents, *registrations]
        if not works:
            return None
        if rotation_day is not None:
            # 定时播报按天轮换，每个群同一天看到同一件作品。
            ordered = [*documents, *sorted(registrations, key=lambda item: item.id)]
            return ordered[rotation_day.toordinal() % len(ordered)]
        featured = [work for work in registrations if work.featured]
        return secrets.choice(featured or works)

    async def send_contest_document_work(
        chat_id: str,
        track_key: str,
        work: ContestDocumentWork,
        options: dict[str, Any] | None,
        mention_open_id: str | None,
    ) -> bool:
        author = work.author_name
        if not author and work.author_open_id:
            author = await channel.resolve(
                channel.scope.key("user", work.author_open_id), fallback="参赛奶友",
            )
        image_keys = ()
        prepare_images = getattr(channel, "contest_image_keys", None)
        if prepare_images is not None and work.image_tokens:
            try:
                image_keys = await asyncio.wait_for(
                    prepare_images(work.document_id, work.anchor, work.image_tokens), timeout=21,
                )
            except Exception:
                LOGGER.warning("Failed to prepare contest showcase images", exc_info=True)
        card, plain = build_work_showcase_card(
            entry_id=None,
            track_key=track_key,
            title=work.title,
            author_name=author or "参赛奶友",
            summary=work.summary,
            link_url=work.link_url,
            document_url=f"{TRACK_BY_KEY[track_key].doc_url}#{work.anchor}",
            image_keys=image_keys,
        )
        payload = build_contest_card_payload(card, plain, mention_open_id=mention_open_id)
        return (await delivery.send(chat_id, payload, options)).success

    async def send_contest_showcase_to_chat(
        chat_id: str,
        *,
        entry: ShowcaseWork | None = None,
        track_key: str | None = None,
        banner_reason: str = "优质作品冠名展播",
        force_featured_style: bool = False,
        reply_to_id: str | None = None,
        mention_open_id: str | None = None,
        rotation_day: date | None = None,
        allow_sample: bool = True,
    ) -> bool:
        """向指定会话发送参赛作品冠名展播卡片（奶龙专属不折叠横幅卡 + 绑定封面图）。"""
        options = {"reply_to": reply_to_id} if reply_to_id else None
        chosen = entry or await pick_contest_showcase(track_key, rotation_day)
        if isinstance(chosen, tuple):
            track, work = chosen
            return await send_contest_document_work(chat_id, track, work, options, mention_open_id)

        if chosen is not None:
            card, plain = build_work_showcase_card(
                entry_id=chosen.id,
                track_key=chosen.track_key,
                title=chosen.title,
                author_name=chosen.author_name,
                summary=chosen.summary,
                link_url=chosen.link_url,
                cheer_count=chosen.cheer_count,
                is_sample=False,
                featured=bool(chosen.featured or force_featured_style),
                banner_reason=banner_reason,
            )
            payload = build_contest_card_payload(
                card, plain, mention_open_id=mention_open_id
            )
            res = await delivery.send(chat_id, payload, options)
            if not res.success:
                return False
            if chosen.asset_id is not None:
                asset = await asyncio.to_thread(store.get_asset, chosen.asset_id)
                if (
                    asset is not None
                    and asset.path.exists()
                    and await is_asset_allowed_for_channel(asset)
                ):
                    await delivery.send(
                        chat_id,
                        {"image": {"source": asset.path}},
                        options,
                    )
            return True

        if not allow_sample:
            return False
        pool = [
            s for s in OFFICIAL_SAMPLE_WORKS
            if not track_key or s.track_key == track_key
        ] or list(OFFICIAL_SAMPLE_WORKS)
        sample = secrets.choice(pool)
        card, plain = build_work_showcase_card(
            entry_id=None,
            track_key=sample.track_key,
            title=sample.title,
            author_name=sample.author_name,
            summary=sample.summary,
            link_url=sample.link_url,
            is_sample=True,
            banner_reason=banner_reason,
        )
        payload = build_contest_card_payload(
            card, plain, mention_open_id=mention_open_id
        )
        res = await delivery.send(chat_id, payload, options)
        return res.success

    async def send_pending_contest_broadcasts(now: datetime) -> None:
        """活动期间定时向活跃群发送大赛推广（11:30）与优质作品冠名展播（16:30）。"""
        if channel.scope.platform == "qq":
            return
        today = now.date()
        phase = get_contest_phase(today)
        if not phase.active:
            return
        day_str = today.isoformat()

        # 11:30 每日活动倒计时 / 推广播报
        if now.time() >= time(11, 30):
            promo_key = f"contest-promo:{day_str}"
            targets = await asyncio.to_thread(store.pending_contest_broadcast_targets, promo_key)
            targets = [chat_id for chat_id in targets if channel.scope.owns("chat", chat_id)]
            if targets:
                card, plain = await contest_promo_card(today)
                payload = build_contest_card_payload(card, plain)
                for chat_id in targets:
                    try:
                        res = await delivery.send(chat_id, payload)
                    except Exception:
                        LOGGER.warning("Contest promotion delivery failed", exc_info=True)
                        continue
                    if res.success:
                        await asyncio.to_thread(
                            store.mark_contest_broadcast_sent, chat_id, promo_key
                        )
                    elif res.error and res.error.code == ErrorCode.TARGET_REVOKED:
                        await asyncio.to_thread(store.deactivate_chat, chat_id)

        # 16:30 每日优质作品冠名展播
        if now.time() >= time(16, 30):
            show_key = f"contest-showcase:{day_str}"
            targets = await asyncio.to_thread(store.pending_contest_broadcast_targets, show_key)
            targets = [chat_id for chat_id in targets if channel.scope.owns("chat", chat_id)]
            if not targets:
                return
            chosen = await pick_contest_showcase(None, today)
            allow_sample = phase.key == "preheat" or channel.scope.platform != "feishu"
            if chosen is None and not allow_sample:
                return
            for chat_id in targets:
                try:
                    sent_ok = await send_contest_showcase_to_chat(
                        chat_id,
                        entry=chosen,
                        banner_reason="每日优质作品冠名播放",
                        allow_sample=allow_sample,
                    )
                except Exception:
                    LOGGER.warning("Contest showcase delivery failed", exc_info=True)
                    continue
                if sent_ok:
                    await asyncio.to_thread(
                        store.mark_contest_broadcast_sent, chat_id, show_key
                    )

    async def maybe_random_contest_showcase(message) -> bool:
        """活动期间群聊按低概率+4小时冷却随机触发优质作品冠名展播或大赛安利。"""
        if channel.scope.platform == "qq":
            return False
        if message.chat_type not in {"group", "topic"}:
            return False
        if not await asyncio.to_thread(store.proactive_enabled, message.chat_id):
            return False
        today = datetime.now(LOCAL_TIMEZONE).date()
        if not get_contest_phase(today).active:
            return False
        now_mono = time_module.monotonic()
        last = last_contest_showcase.get(message.chat_id)
        if last is not None and now_mono - last < 4 * 3600:
            return False
        # 约 2% 概率触发，保持轻量不刷屏
        if secrets.randbelow(100) >= 2:
            return False
        last_contest_showcase[message.chat_id] = now_mono
        chosen = await pick_contest_showcase(None)
        if chosen is not None or secrets.randbelow(2) == 0:
            return await send_contest_showcase_to_chat(
                message.chat_id,
                entry=chosen,
                banner_reason="随机掉落 · 优质作品冠名展播",
            )
        card, plain = await contest_promo_card(today, entry_count=0)
        payload = build_contest_card_payload(card, plain)
        res = await delivery.send(message.chat_id, payload)
        return res.success

    async def send_annual_report_speech(
        chat_id: str,
        voice: str,
        spoken_text: str,
        *,
        reply_to: str | None = None,
        user_id: str = "",
    ) -> None:
        """年度报告 TTS 语音彩蛋；失败、繁忙、超时或熔断时静默降级，不影响海报卡片。"""
        if speech_dispatcher is None or speech_dispatcher.busy or not spoken_text.strip():
            return
        try:
            audio = await speech_dispatcher.generate(
                message_id=reply_to or f"annual:{secrets.token_hex(8)}",
                chat_id=chat_id,
                user_id=user_id,
                voice=voice,
                text=spoken_text,
            )
            options = {"reply_to": reply_to} if reply_to else None
            result = await delivery.send(
                chat_id,
                {
                    "audio": {
                        "source": (
                            audio.wav
                            if channel.scope.platform == "qq"
                            else audio.opus
                        ),
                        "duration_ms": audio.duration_ms,
                    }
                },
                options,
            )
            if not result.success:
                LOGGER.warning(
                    "Annual report speech send failed instance=%s",
                    channel.scope.instance_id,
                )
        except AsyncTaskDegraded:
            LOGGER.info(
                "Annual report speech degraded instance=%s",
                channel.scope.instance_id,
            )
        except Exception:
            LOGGER.warning(
                "Annual report speech generation failed instance=%s",
                channel.scope.instance_id,
                exc_info=True,
            )

    def _annual_web_url_for_channel(
        *,
        year: int,
        scope: Literal["personal", "group"],
        chat_hash: str | None = None,
        user_hash: str | None = None,
    ) -> str | None:
        """QQ 群外网无法访问开发机内网 IP；仅在配置了公网域名时才附带 H5 链接。"""
        if channel.scope.platform == "qq":
            public_base = os.getenv("NAILONG_PUBLIC_WEB_BASE_URL", "").strip()
            if not public_base:
                return None
            return build_annual_web_url(
                year=year,
                scope=scope,
                chat_hash=chat_hash,
                user_hash=user_hash,
                base_url=public_base,
            )
        return build_annual_web_url(
            year=year,
            scope=scope,
            chat_hash=chat_hash,
            user_hash=user_hash,
        )

    async def send_pending_annual_broadcasts(now: datetime) -> None:
        """每年 12 月 30 日定时向活跃且允许主动互动的群推送群年度报告 + TTS 语音彩蛋。"""
        if not should_broadcast_annual_report(now):
            return
        year = now.year
        broadcast_key = f"annual-report:{year}:{now.month:02d}-{now.day:02d}"
        targets = await asyncio.to_thread(
            store.pending_contest_broadcast_targets,
            broadcast_key,
        )
        targets = [chat_id for chat_id in targets if channel.scope.owns("chat", chat_id)]
        if not targets:
            return
        today_tag = now.strftime("%Y%m%d")
        for chat_id in targets:
            try:
                report = await asyncio.to_thread(
                    store.group_annual_report,
                    year=year,
                    chat_id=chat_id,
                )
                web_url = _annual_web_url_for_channel(
                    year=year,
                    scope="group",
                    chat_hash=report.chat_hash,
                )
                fallback_text = format_group_report_text(report, web_url=web_url)
                poster_bytes = await asyncio.to_thread(
                    render_group_annual_poster,
                    report,
                    assets_dir=store.assets_dir,
                )
                if channel.scope.platform == "feishu":
                    card = build_group_annual_card(report, web_url=web_url)
                    res = await delivery.send(
                        chat_id,
                        {
                            "card": card,
                            "card_banner": {
                                "source": poster_bytes,
                                "cache_key": (
                                    f"annual:broadcast:{year}:{report.chat_hash[:12]}"
                                    f":{today_tag}:{report.total_observations}"
                                ),
                                "alt": f"{year} 本群奶家年度报告长图",
                                "preview": True,
                            },
                            "fallback_text": fallback_text,
                        },
                    )
                else:
                    res = await delivery.send(
                        chat_id,
                        {"image": {"source": poster_bytes}},
                    )
                    if res.success:
                        await delivery.send(chat_id, {"text": fallback_text})
            except Exception:
                LOGGER.warning(
                    "Annual report broadcast failed instance=%s",
                    channel.scope.instance_id,
                    exc_info=True,
                )
                continue
            if res.success:
                await asyncio.to_thread(
                    store.mark_contest_broadcast_sent, chat_id, broadcast_key
                )
                voice, spoken_text = build_group_annual_speech_line(report)
                await send_annual_report_speech(
                    chat_id,
                    voice,
                    spoken_text,
                )
            elif res.error and res.error.code == ErrorCode.TARGET_REVOKED:
                await asyncio.to_thread(store.deactivate_chat, chat_id)

    async def daily_report_loop() -> None:
        # 不用 connection_snapshot().ready 作门禁：阻塞式 connect() 下该标志恒为 False，
        # 旧写法会在这里死循环导致播报从不执行。启动先等几秒让 WS 建连，之后靠每分钟轮询，
        # 没连上时 send 会失败并记日志，下一轮自动重试。
        await asyncio.sleep(10)

        # 每分钟轮询：昨天的播报点一定已过，每轮都补发昨天没发出去的；今天过了播报点再发今天的。
        # 发没发过由数据库按 (群, 日期) 去重，重复轮询不会重发；
        # 过零点、重启、发送失败都能在下一轮补上。
        while True:
            now = datetime.now(LOCAL_TIMEZONE)
            report_at = datetime.combine(
                now.date(),
                args.daily_report_time,
                tzinfo=LOCAL_TIMEZONE,
            )
            report_days = [(now.date() - timedelta(days=1)).isoformat()]
            if now >= report_at:
                report_days.append(now.date().isoformat())
            for report_day in report_days:
                try:
                    await send_pending_daily_reports(report_day)
                except Exception:
                    LOGGER.exception("Daily report polling failed report_day=%s", report_day)
            try:
                await send_pending_contest_broadcasts(now)
            except Exception:
                LOGGER.exception("Contest broadcast polling failed")
            try:
                await send_pending_annual_broadcasts(now)
            except Exception:
                LOGGER.exception("Annual report broadcast polling failed")
            await asyncio.sleep(DAILY_REPORT_POLL_SECONDS)

    async def maybe_douyin_video_push(message) -> bool:
        """按配置概率发送抖音奶龙/奶娃链接，并按群限制滚动窗口内的发送次数。"""
        if message.chat_type not in {"group", "topic"}:
            return False
        if not await asyncio.to_thread(store.proactive_enabled, message.chat_id):
            return False
        if not args.douyin_cookie_file:
            return False
        if args.douyin_video_push_probability <= 0:
            return False
        if secrets.SystemRandom().random() >= args.douyin_video_push_probability:
            return False
        douyin_videos = await cached_douyin_videos(args.douyin_search_keywords)
        if not douyin_videos:
            return False
        video_url = choose_douyin_video(
            douyin_videos,
            keywords=args.douyin_search_keywords,
        ).url
        reservation_id = await asyncio.to_thread(
            store.reserve_video_link_push,
            message.chat_id,
            window_seconds=args.douyin_video_push_window_seconds,
            max_pushes=args.douyin_video_push_max_per_window,
        )
        if reservation_id is None:
            return False
        result = await delivery.send(message.chat_id, {"text": f"来点奶：{video_url}"})
        if result.success:
            LOGGER.info(
                "Douyin video link sent chat_hash=%s reservation_id=%d",
                store.identity_hash(message.chat_id),
                reservation_id,
            )
            return True
        await asyncio.to_thread(store.release_video_link_push, reservation_id)
        if result.error and result.error.code == ErrorCode.TARGET_REVOKED:
            await asyncio.to_thread(store.deactivate_chat, message.chat_id)
            LOGGER.warning(
                "Deactivated revoked chat chat_hash=%s",
                store.identity_hash(message.chat_id),
            )
        else:
            LOGGER.error("Douyin video link push failed error=%s", result.error)
        return False

    async def maybe_random_push(message) -> None:
        """群聊有人说话时，按概率+冷却冷不丁丢一张抽象奶图，只发图不说话。

        仅在群聊生效；被踢出的群和冷却期内跳过；发送遇到 TARGET_REVOKED 标记该群失效。
        """
        scheduler = services.work_scheduler
        if (
            (scheduler and scheduler.busy("social"))
            or (speech_dispatcher and speech_dispatcher.busy)
        ):
            return
        if message.chat_type not in {"group", "topic"}:
            return
        if not await asyncio.to_thread(store.proactive_enabled, message.chat_id):
            return
        if args.random_push_probability <= 0:
            return
        now = time_module.monotonic()
        last = last_random_push.get(message.chat_id)
        if last is not None and now - last < args.random_push_cooldown_seconds:
            return
        if secrets.SystemRandom().random() >= args.random_push_probability:
            return
        message_text = message.body_text or message.content_text
        avoid_quote = any(
            keyword in message_text
            for keyword in ("报错", "故障", "求助", "紧急", "难受", "怎么办", "帮忙")
        )
        quote_record = (
            None
            if avoid_quote
            else await asyncio.to_thread(store.random_quote, message_text)
        )
        if quote_record and secrets.choice((True, True, False)):
            last_random_push[message.chat_id] = now
            quote_text = quote_record.text
            attribution = quote_attribution(
                source=quote_record.source,
                speaker=quote_record.speaker,
            )
            if attribution:
                quote_text += f"\n\n{attribution}"
            result = await delivery.send(
                message.chat_id,
                {"text": quote_text},
            )
            if result.success:
                LOGGER.info(
                    "Contextual quote sent chat_hash=%s quote_id=%d",
                    store.identity_hash(message.chat_id),
                    quote_record.id,
                )
                return
        asset = await asyncio.to_thread(
            store.contextual_milk_asset,
            message_text,
            external_only=is_external_platform,
        )
        if not asset:
            return
        # 先占住冷却，避免并发消息同时触发多张。
        last_random_push[message.chat_id] = now
        if channel.scope.platform == "feishu":
            push_roll = secrets.randbelow(100)
            if push_roll < 30:
                # 30% 概率推送一张现做的真实奶图搞笑梗图。
                try:
                    raw_bytes = await asyncio.to_thread(asset.path.read_bytes)
                    meme_caption = pick_random_meme_caption(asset.label)
                    meme_png = await asyncio.to_thread(
                        render_milk_meme,
                        raw_bytes,
                        meme_caption,
                        role=asset.label,
                    )
                    meme_result = await delivery.send(
                        message.chat_id,
                        {"image": {"source": meme_png}},
                    )
                    if meme_result.success:
                        LOGGER.info(
                            "Random meme push sent chat_hash=%s asset_id=%d caption=%s",
                            store.identity_hash(message.chat_id),
                            asset.id,
                            meme_caption,
                        )
                        return
                except Exception:
                    LOGGER.debug("Random meme push fallback to plain milk image", exc_info=True)
            elif (
                push_roll < 45
                and speech_dispatcher is not None
                and not speech_dispatcher.busy
            ):
                # 15% 概率在语音空闲时送出「看图现编配音」惊喜彩蛋。
                try:
                    voice = "naiwa" if asset.label == "naiwa" else "nailong"
                    raw_bytes = await asyncio.to_thread(asset.path.read_bytes)
                    rec_bytes = await asyncio.to_thread(gif_recognition_frame, raw_bytes)
                    spoken_text: str | None = None
                    if sticker_describer is not None:
                        cdn_url = await resolve_analysis_image_url(
                            rec_bytes, asset_id=asset.id, allow_shared_feishu=True,
                        )
                        if cdn_url or not sticker_describer.requires_feishu_cdn:
                            spoken_text = await sticker_describer.generate_dub_line(
                                rec_bytes, voice=voice, image_url=cdn_url,
                            )
                    if not spoken_text:
                        spoken_text = build_sticker_dub_line(
                            label=asset.label,
                            description=asset.description,
                            voice=voice,
                        )
                    audio = await speech_dispatcher.generate(
                        message_id=message.message_id,
                        chat_id=message.chat_id,
                        user_id=message.sender_id,
                        voice=voice,
                        text=spoken_text,
                    )
                    img_result = await send_milk_image(
                        message, asset, hdr_probability=0.0, reply_to=False,
                    )
                    if img_result and img_result.success:
                        await delivery.send(
                            message.chat_id,
                            {"audio": {"source": audio.opus_bytes, "duration_ms": audio.duration_ms}},
                        )
                        LOGGER.info(
                            "Random vision-dub push sent chat_hash=%s asset_id=%d voice=%s",
                            store.identity_hash(message.chat_id),
                            asset.id,
                            voice,
                        )
                        return
                except Exception:
                    LOGGER.debug("Random dub push fallback to plain milk image", exc_info=True)
        result = await send_milk_image(
            message, asset, hdr_probability=args.random_push_hdr_probability, reply_to=False
        )
        if result and result.success:
            LOGGER.info(
                "Random push sent chat_hash=%s asset_id=%d",
                store.identity_hash(message.chat_id),
                asset.id,
            )
            return
        if result and result.error and result.error.code == ErrorCode.TARGET_REVOKED:
            await asyncio.to_thread(store.deactivate_chat, message.chat_id)
            LOGGER.warning(
                "Deactivated revoked chat chat_hash=%s",
                store.identity_hash(message.chat_id),
            )
        elif result:
            LOGGER.error("Random push failed error=%s", result.error)

    def build_help_plan(context: MessageContext) -> ResponsePlan:
        section = parse_help_section(context.text)
        text = format_help_message(
            args.daily_report_time,
            platform=context.platform,
            allow_proactive=getattr(channel, "allow_proactive", False),
            speech_enabled=services.speech_client is not None,
            section=section,
        )
        if feishu_emoji_ids and section == "识图":
            text += (
                "\n\n奶龙表情 点赞\n"
                "发送「奶龙表情」查看可用列表；把「点赞」换成表情名即可点播。"
            )
        if context.platform == "feishu":
            banner_variant, card_banner = choose_card_banner()
            options = {}
            content = {
                "card": build_banner_reply_card(
                    build_help_card(text, section=section),
                    mention_open_id=channel.scope.raw("user", context.sender_id),
                    banner_variant=banner_variant,
                ),
                "card_banner": card_banner,
                "fallback_text": text,
            }
        else:
            options = {"reply_to": context.message_id}
            content = {"text": text}
            if context.platform == "qq":
                content["command_buttons"] = build_qq_help_buttons(
                    section,
                    speech_enabled=services.speech_client is not None,
                )
        return ResponsePlan(
            messages=(MessageAction(content=content, options=options),),
            handled=True,
        )

    def build_social_plan(context: MessageContext, url: str) -> ResponsePlan:
        message = context.metadata["legacy_message"]

        async def run_import() -> ResponsePlan | None:
            await import_social_link(message, url, announce=False)
            return None

        return ResponsePlan(
            messages=(
                MessageAction(
                    content={
                        "text": "正在读取图片或抽取视频画面并识别奶蛙、奶龙，稍等一下。"
                    },
                    options={"reply_to": context.message_id},
                ),
            ),
            tasks=(
                AsyncTask(
                    name="social_import",
                    lane="social",
                    run=run_import,
                    fallback_messages=(
                        MessageAction(
                            content={
                                "text": "当前链接解析任务较多，文字功能正常，请稍后再试。"
                            },
                            options={"reply_to": context.message_id},
                        ),
                    ),
                ),
            ),
            handled=True,
        )

    async def build_speech_plan(
        context: MessageContext,
        request: SpeechRequest,
    ) -> ResponsePlan:
        async def resolve_speech_target(
            user_id: str | None,
            fallback_name: str | None,
        ) -> str | None:
            if user_id:
                record = await asyncio.to_thread(store.milk_name_for_user, user_id)
                if record is not None and record.milk_name:
                    return record.milk_name
            if fallback_name:
                return fallback_name.strip()
            return None

        spoken_text = request.text
        if request.mode != "say":
            target_label = await resolve_speech_target(
                request.target_user_id,
                request.target_name,
            )
            if request.mode == "cold":
                spoken_text = build_voice_cold_line(target_label)
            elif request.mode == "praise":
                if not target_label:
                    target_label = await resolve_speech_target(
                        context.sender_id,
                        context.sender_name,
                    )
                spoken_text = build_voice_praise_line(target_label)
            elif request.mode == "callout":
                if not target_label:
                    return ResponsePlan(
                        messages=(MessageAction(
                            content={"text": "用法：@机器人 语音喊人 @群友 事由（例如：帮我催 @张三 写代码）"},
                            options={"reply_to": context.message_id},
                        ),),
                        handled=True,
                    )
                spoken_text = build_voice_callout_line(target_label, request.reason)
            if speech_dispatcher is None:
                return ResponsePlan(
                    messages=(MessageAction(
                        content={"text": spoken_text},
                        options={"reply_to": context.message_id},
                    ),),
                    handled=True,
                )

        if speech_dispatcher is None:
            return ResponsePlan(
                messages=(MessageAction(
                    content={"text": "语音功能暂未启用。"},
                    options={"reply_to": context.message_id},
                ),),
                handled=True,
            )
        sample_hint = ""
        if not spoken_text and request.voice in ZERO_ARG_SPEECH_SAMPLES:
            spoken_text = secrets.choice(ZERO_ARG_SPEECH_SAMPLES[request.voice])
            sample_cmd = "奶龙说 你的话" if request.voice == "nailong" else "奶蛙说 你的话"
            sample_hint = f"\n想自定义台词发：{sample_cmd}"
        if not spoken_text or len(spoken_text) > MAX_SPEECH_CHARS:
            command = {
                "nailong": "奶龙说 你好",
                "naiwa": "奶蛙说 你好",
                "nainiang": "奶娘说 你好",
            }[request.voice]
            return ResponsePlan(
                messages=(MessageAction(
                    content={
                        "text": f"发送“{command}”，台词最多 {MAX_SPEECH_CHARS} 字。"
                    },
                    options={"reply_to": context.message_id},
                ),),
                handled=True,
            )

        if request.voice == "nainiang":
            async def run_nainiang_speech() -> None:
                try:
                    with services.speech_limiter.admit(
                        chat_id=context.chat_id,
                        user_id=context.sender_id,
                    ):
                        audio = await speech_dispatcher.generate(
                            message_id=context.message_id,
                            chat_id=context.chat_id,
                            user_id=context.sender_id,
                            voice=request.voice,
                            text=spoken_text,
                        )
                    result = await delivery.send(
                        context.chat_id,
                        {
                            "audio": {
                                "source": (
                                    audio.wav
                                    if context.platform == "qq"
                                    else audio.opus
                                ),
                                "duration_ms": audio.duration_ms,
                            }
                        },
                        {"reply_to": context.message_id},
                    )
                    if not result.success:
                        raise SpeechError("语音发送失败，请稍后重试。")
                except SpeechError as error:
                    await delivery.send(
                        context.chat_id,
                        {"text": str(error)},
                        {"reply_to": context.message_id},
                    )
                except Exception:
                    LOGGER.exception("Nainiang speech feature failed")
                    await delivery.send(
                        context.chat_id,
                        {"text": "奶娘语音生成失败，请稍后重试。"},
                        {"reply_to": context.message_id},
                    )

            task = asyncio.create_task(
                run_nainiang_speech(),
                name=f"nainiang-speech:{context.message_id}",
            )
            detached_tasks.add(task)
            task.add_done_callback(detached_tasks.discard)
            return ResponsePlan(
                messages=(MessageAction(
                    content={"text": f"{spoken_text}\n（奶娘正在准备语音，生成好就发出来）" if request.mode != "say" else "奶娘正在准备语音，生成好就发出来。"},
                    options={"reply_to": context.message_id},
                ),),
                handled=True,
            )

        async def run_speech() -> ResponsePlan | None:
            try:
                with services.speech_limiter.admit(
                    chat_id=context.chat_id,
                    user_id=context.sender_id,
                ):
                    text_result, audio_result = (
                        await responses.send_text_with_optional_speech(
                            ResponseBundle(
                                message_id=context.message_id,
                                chat_id=context.chat_id,
                                user_id=context.sender_id,
                                text_content={"text": spoken_text + sample_hint},
                                speech_text=spoken_text,
                                voice=request.voice,
                                audio_source=(
                                    "wav" if context.platform == "qq" else "opus"
                                ),
                                options={"reply_to": context.message_id},
                            )
                        )
                    )
                if text_result.success and (
                    audio_result is None or audio_result.success
                ):
                    return None
                error_text = "语音发送失败，请稍后重试。"
            except SpeechError as error:
                error_text = str(error)
            except Exception:
                LOGGER.exception("Speech feature failed")
                error_text = "语音生成失败，请稍后重试。"
            return ResponsePlan(
                messages=(MessageAction(
                    content={"text": error_text},
                    options={"reply_to": context.message_id},
                ),),
                handled=True,
            )

        return ResponsePlan(
            tasks=(AsyncTask(
                name=f"speech:{request.mode}:{request.voice}",
                lane="background",
                run=run_speech,
                fallback_messages=(MessageAction(
                    content={"text": spoken_text},
                    options={"reply_to": context.message_id},
                ),),
            ),),
            handled=True,
        )

    async def build_sticker_dub_plan(
        context: MessageContext,
        request: StickerDubRequest,
    ) -> ResponsePlan:
        message = context.metadata["legacy_message"]
        reference_id = context.reply_to_message_id or _raw_parent_id(message)
        has_inline_image = any(
            resource.type in {"image", "sticker"} for resource in message.resources
        )

        async def run_dub() -> ResponsePlan | None:
            label: str | None = None
            description: str | None = None
            random_asset: AssetRecord | None = None
            dub_image_bytes: bytes | None = None
            dub_image_url: str | None = None
            allow_shared_cdn = False
            asset = (
                await asyncio.to_thread(
                    store.asset_for_reference,
                    reference_id,
                    external_only=is_external_platform,
                )
                if reference_id else None
            )
            if asset is not None:
                label = asset.label
                description = asset.description
                allow_shared_cdn = True
                try:
                    raw_bytes = await asyncio.to_thread(asset.path.read_bytes)
                    dub_image_bytes = await asyncio.to_thread(gif_recognition_frame, raw_bytes)
                except Exception:
                    dub_image_bytes = None
                if not description and sticker_describer is not None and dub_image_bytes:
                    try:
                        description = await describe_historical_sticker_asset(
                            asset, dub_image_bytes
                        )
                    except Exception:
                        LOGGER.debug("Sticker dub description lookup skipped asset_id=%d", asset.id)
            elif reference_id or has_inline_image:
                target = await resolve_image_target(channel, message)
                if target.file_key:
                    image_bytes = await download_target(channel, target)
                    if image_bytes:
                        rec_bytes = await asyncio.to_thread(gif_recognition_frame, image_bytes)
                        dub_image_bytes = rec_bytes
                        dub_image_url = target.analysis_url
                        try:
                            prediction = await inference_dispatcher.predict_bytes(
                                rec_bytes,
                                message_id=context.message_id,
                                chat_id=context.chat_id,
                                user_id=context.sender_id,
                            )
                            label = prediction.label if prediction.accepted else "other"
                        except Exception:
                            label = "nailong"
            if label is None:
                # 未回复/附带图片时，随机抽一张奶图发送并配音。
                preferred_label = (
                    request.voice_override
                    if request.voice_override in {"nailong", "naiwa"}
                    else None
                )
                random_asset = await asyncio.to_thread(
                    store.random_milk_asset,
                    label=preferred_label,
                    prefer_described=True,
                    external_only=is_external_platform,
                )
                if random_asset is None:
                    return ResponsePlan(
                        messages=(MessageAction(
                            content={"text": "图库里还没有可用的奶图，先发几张奶龙或奶蛙图吧！"},
                            options={"reply_to": context.message_id},
                        ),),
                        handled=True,
                    )
                label = random_asset.label
                description = random_asset.description
                allow_shared_cdn = True
                try:
                    raw_bytes = await asyncio.to_thread(random_asset.path.read_bytes)
                    dub_image_bytes = await asyncio.to_thread(gif_recognition_frame, raw_bytes)
                except Exception:
                    dub_image_bytes = None

            voice = request.voice_override or ("naiwa" if label == "naiwa" else "nailong")
            voice_title = {
                "nailong": "奶龙配音",
                "naiwa": "奶蛙配音",
                "nainiang": "奶娘配音",
            }[voice]
            # 优先通过 Aily 视觉直接「看图现编」搞笑口语配音台词，超时或不可用时再降级到本地规则台词。
            spoken_text: str | None = None
            if sticker_describer is not None and dub_image_bytes is not None:
                dub_asset_id = (
                    asset.id
                    if asset is not None
                    else (random_asset.id if random_asset is not None else None)
                )
                cdn_url = await resolve_analysis_image_url(
                    dub_image_bytes,
                    existing_url=dub_image_url,
                    asset_id=dub_asset_id,
                    allow_shared_feishu=allow_shared_cdn,
                )
                if cdn_url or not sticker_describer.requires_feishu_cdn:
                    spoken_text = await sticker_describer.generate_dub_line(
                        dub_image_bytes,
                        voice=voice,
                        image_url=cdn_url,
                    )
            if not spoken_text:
                spoken_text = build_sticker_dub_line(
                    label=label,
                    description=description,
                    voice=voice,
                )
            display_text = f"🎙️ {voice_title}：「{spoken_text}」"
            if random_asset is not None:
                await send_milk_image(
                    message,
                    random_asset,
                    hdr_probability=0.0,
                    reply_to=True,
                )
            if speech_dispatcher is None:
                return ResponsePlan(
                    messages=(MessageAction(
                        content={"text": display_text},
                        options={"reply_to": context.message_id},
                    ),),
                    handled=True,
                )
            try:
                with services.speech_limiter.admit(
                    chat_id=context.chat_id,
                    user_id=context.sender_id,
                ):
                    text_result, audio_result = (
                        await responses.send_text_with_optional_speech(
                            ResponseBundle(
                                message_id=context.message_id,
                                chat_id=context.chat_id,
                                user_id=context.sender_id,
                                text_content={"text": display_text},
                                speech_text=spoken_text,
                                voice=voice,
                                audio_source=(
                                    "wav" if context.platform == "qq" else "opus"
                                ),
                                options={"reply_to": context.message_id},
                            )
                        )
                    )
                if text_result.success and (audio_result is None or audio_result.success):
                    return None
            except SpeechError:
                pass
            except Exception:
                LOGGER.exception("Sticker dub speech failed")
            return ResponsePlan(
                messages=(MessageAction(
                    content={"text": display_text},
                    options={"reply_to": context.message_id},
                ),),
                handled=True,
            )

        return ResponsePlan(
            tasks=(AsyncTask(
                name="sticker_dub",
                lane="background",
                run=run_dub,
                fallback_messages=(MessageAction(
                    content={"text": "配音队列有点忙，稍后再试一次吧。"},
                    options={"reply_to": context.message_id},
                ),),
            ),),
            handled=True,
        )

    async def build_contest_plan(
        context: MessageContext,
        request: ContestRequest,
    ) -> ResponsePlan:
        message = context.metadata["legacy_message"]
        options = {"reply_to": context.message_id}

        async def run_contest() -> ResponsePlan | None:
            today = datetime.now(LOCAL_TIMEZONE).date()
            is_feishu = context.platform == "feishu"

            def raw_user_id() -> str | None:
                if not is_feishu:
                    return None
                try:
                    return channel.scope.raw("user", context.sender_id)
                except ValueError:
                    return None

            def card_or_text(
                card: dict[str, Any],
                plain: str,
                *,
                mention_sender: bool = True,
            ) -> ResponsePlan:
                mention_open_id = raw_user_id() if mention_sender else None
                content = build_contest_card_payload(
                    card,
                    plain,
                    mention_open_id=mention_open_id,
                )
                # 飞书奶龙横幅卡片已在卡内 @ 发送人，不再挂外层「回复 xxx」引用条。
                card_options = {} if is_feishu else options
                return ResponsePlan(
                    messages=(MessageAction(content=content, options=card_options),),
                    handled=True,
                )

            if request.action == "overview":
                counts = await asyncio.to_thread(store.contest_track_counts)
                registrations, documents, submission_counts = await contest_showcase_pool()
                card, plain = build_contest_overview_card(
                    today,
                    entry_count=len(registrations) + len(documents),
                    track_counts=counts,
                    submission_counts=submission_counts,
                )
                return card_or_text(card, plain)

            if request.action == "promo":
                card, plain = await contest_promo_card(
                    today,
                    mention_all=request.mention_all and is_feishu,
                )
                return card_or_text(card, plain, mention_sender=not request.mention_all)

            if request.action == "inspire":
                track, idea_title, pitch = pick_inspiration(request.track_key)
                text = (
                    f"💡 奶蛙大赛灵感盲盒 · 【{track.name}】\n"
                    f"选题：{idea_title}\n"
                    f"脑洞：{pitch}\n"
                    f"规格参考：{track.spec_hint}\n"
                    f"不满意可以再发一次「创作灵感」或指定赛道（如「创作灵感 小游戏」）。"
                )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": text}, options=options),),
                    handled=True,
                )

            if request.action == "register":
                if not request.track_key or not request.title:
                    usage = (
                        "登记作品格式：\n"
                        "登记作品 <赛道> <作品名> [简介或作品链接]\n"
                        "示例：登记作品 美术馆 赛博荷塘夜游 霓虹雨夜里的抽象奶蛙\n"
                        "支持赛道：美术馆 / 放映厅 / 漫画社 / 游戏厅 / 造物局\n"
                        "小技巧：回复一张图片再发送本指令，会自动绑定为作品封面并在冠名播放时展示！"
                    )
                    return ResponsePlan(
                        messages=(MessageAction(content={"text": usage}, options=options),),
                        handled=True,
                    )
                author_name = (
                    context.sender_name
                    or await channel.resolve(context.sender_id, fallback="神秘奶友")
                    or "神秘奶友"
                )
                reference_id = context.reply_to_message_id or _raw_parent_id(message)
                bound_asset = (
                    await asyncio.to_thread(
                        store.asset_for_reference,
                        reference_id,
                        external_only=is_external_platform,
                    )
                    if reference_id else None
                )
                entry = await asyncio.to_thread(
                    store.add_contest_entry,
                    track_key=request.track_key,
                    title=request.title,
                    author_name=author_name,
                    author_id=context.sender_id,
                    summary=request.summary,
                    link_url=request.link_url,
                    asset_id=bound_asset.id if bound_asset is not None else None,
                )
                track = TRACK_BY_KEY[entry.track_key]
                doc_status = ""
                if is_feishu and hasattr(channel, "append_contest_entry"):
                    try:
                        sync_res = await channel.append_contest_entry(
                            wiki_token=track.wiki_token,
                            entry_id=entry.id,
                            track_name=track.name,
                            title=entry.title,
                            author_name=entry.author_name,
                            author_open_id=raw_user_id(),
                            summary=entry.summary,
                            link_url=entry.link_url,
                            image_path=str(bound_asset.path) if bound_asset is not None else None,
                        )
                        img_note = "（含封面图）" if sync_res.get("image_uploaded") else ""
                        row_note = (
                            f"第 {sync_res['row_index']} 行"
                            if sync_res.get("row_index") else ""
                        )
                        doc_status = (
                            f"\n📄 已自动填入【{track.name}】作品表格{row_note}{img_note}：{track.doc_url}"
                        )
                    except Exception:
                        LOGGER.warning(
                            "Failed to append contest entry=%d to wiki=%s",
                            entry.id,
                            track.wiki_token,
                            exc_info=True,
                        )
                        doc_status = (
                            f"\n⚠️ 作品已入驻机器人展播墙，但写入【{track.name}】文档失败"
                            f"（请确认已给机器人开通该文档编辑权限）：{track.doc_url}"
                        )
                cover_note = "（已绑定封面图）" if entry.asset_id else ""
                reply_text = (
                    f"🎉 作品已登记入驻大赛展播墙！{cover_note}\n"
                    f"编号：#{entry.id} ｜ 赛道：{track.name}\n"
                    f"作品：《{entry.title}》 ｜ 作者：{entry.author_name}\n"
                    f"接下来可以发「冠名播放 {entry.id}」在群里试播，或发「帮我拉票 {entry.id}」生成拉票文案！"
                    f"{doc_status}"
                )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": reply_text}, options=options),),
                    handled=True,
                )

            if request.action == "list":
                entries, documents, _ = await contest_showcase_pool(request.track_key)
                header = (
                    f"🎨 【{TRACK_BY_KEY[request.track_key].name}】作品墙"
                    if request.track_key and request.track_key in TRACK_BY_KEY
                    else "🎨 第一届奶蛙创作大赛 · 群内作品墙"
                )
                if not entries and not documents:
                    text = (
                        f"{header}\n"
                        "暂时没有可展播的作品，可以到赛道文档投稿。\n"
                        f"活动主文档：{CONTEST_DOC_URL}"
                    )
                    return ResponsePlan(
                        messages=(MessageAction(content={"text": text}, options=options),),
                        handled=True,
                    )
                lines = [header]
                for item in entries[:20]:
                    t = TRACK_BY_KEY.get(item.track_key, CONTEST_TRACKS[0])
                    badge = "👑优质 " if item.featured else ""
                    lines.append(
                        f"#{item.id} {badge}[{t.short_name}] 《{item.title}》 — {item.author_name}（🔥{item.cheer_count}）"
                    )
                for key, work in documents[:max(0, 20 - len(entries))]:
                    track = TRACK_BY_KEY[key]
                    lines.append(f"[{track.short_name}] 《{work.title}》 {track.doc_url}#{work.anchor}")
                lines.append("\n发「展示作品」看展播，带编号的作品可以发「打call 编号」应援。")
                return ResponsePlan(
                    messages=(MessageAction(content={"text": "\n".join(lines)}, options=options),),
                    handled=True,
                )

            if request.action == "feature":
                assert request.entry_id is not None
                updated = await asyncio.to_thread(
                    store.set_contest_entry_featured,
                    request.entry_id,
                    True,
                )
                if updated is None:
                    return ResponsePlan(
                        messages=(MessageAction(
                            content={"text": f"没找到编号 #{request.entry_id} 的作品，发「作品列表」看看吧。"},
                            options=options,
                        ),),
                        handled=True,
                    )
                text = (
                    f"🏆 已将 #{updated.id}《{updated.title}》（作者：{updated.author_name}）标记为【优质作品】！\n"
                    f"随机展播会优先选它，发「冠名播放 {updated.id}」可立即播放。"
                )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": text}, options=options),),
                    handled=True,
                )

            if request.action in {"showcase", "spotlight"}:
                entry = None
                if request.entry_id is not None:
                    entry = await asyncio.to_thread(store.get_contest_entry, request.entry_id)
                    if entry is None:
                        return ResponsePlan(
                            messages=(MessageAction(
                                content={"text": f"没找到编号 #{request.entry_id} 的作品，发「作品列表」查看已有编号。"},
                                options=options,
                            ),),
                            handled=True,
                        )
                is_spotlight = request.action == "spotlight"
                await send_contest_showcase_to_chat(
                    context.chat_id,
                    entry=entry,
                    track_key=request.track_key,
                    banner_reason="优质作品群内冠名播放" if is_spotlight else "参赛作品展播",
                    force_featured_style=is_spotlight,
                    reply_to_id=None if is_feishu else context.message_id,
                    mention_open_id=raw_user_id(),
                )
                return None

            if request.action == "cheer":
                assert request.entry_id is not None
                entry = await asyncio.to_thread(store.get_contest_entry, request.entry_id)
                if entry is None:
                    return ResponsePlan(
                        messages=(MessageAction(
                            content={"text": f"没找到编号 #{request.entry_id} 的作品，发「作品列表」看看吧。"},
                            options=options,
                        ),),
                        handled=True,
                    )
                added, total = await asyncio.to_thread(
                    store.cheer_contest_entry,
                    entry.id,
                    context.sender_id,
                    today.isoformat(),
                )
                if added:
                    text = (
                        f"🔥 打 call 成功！已为 {entry.author_name} 的《{entry.title}》（#{entry.id}）送上精神鼓掌！\n"
                        f"当前热度：{total} 🔥"
                    )
                else:
                    text = (
                        f"你今天已经给 #{entry.id}《{entry.title}》打过 call 啦（当前热度 {total} 🔥），明天可以继续应援！"
                    )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": text}, options=options),),
                    handled=True,
                )

            if request.action == "pitch":
                assert request.entry_id is not None
                entry = await asyncio.to_thread(store.get_contest_entry, request.entry_id)
                if entry is None:
                    return ResponsePlan(
                        messages=(MessageAction(
                            content={"text": f"没找到编号 #{request.entry_id} 的作品，发「作品列表」看看吧。"},
                            options=options,
                        ),),
                        handled=True,
                    )
                pitch_text = build_cheer_pitch(
                    entry_id=entry.id,
                    track_key=entry.track_key,
                    title=entry.title,
                    author_name=entry.author_name,
                    summary=entry.summary,
                )
                return ResponsePlan(
                    messages=(MessageAction(content={"text": pitch_text}, options=options),),
                    handled=True,
                )

            return None

        return ResponsePlan(
            tasks=(AsyncTask(
                name="contest",
                lane="background",
                run=run_contest,
                fallback_messages=(MessageAction(
                    content={"text": "大赛助手有点忙，稍后再试一次吧。"},
                    options=options,
                ),),
            ),),
            handled=True,
        )

    async def build_pixel_art_plan(
        context: MessageContext,
        request: PixelArtRequest,
    ) -> ResponsePlan:
        message = context.metadata["legacy_message"]
        reference_id = context.reply_to_message_id or _raw_parent_id(message)
        has_inline_image = any(
            resource.type in {"image", "sticker"} for resource in message.resources
        )
        options = {"reply_to": context.message_id}

        async def run_pixel_art() -> ResponsePlan | None:
            image_bytes: bytes | None = None
            source_caption = "像素奶图"

            asset = (
                await asyncio.to_thread(
                    store.asset_for_reference,
                    reference_id,
                    external_only=is_external_platform,
                )
                if reference_id else None
            )
            if asset is not None:
                try:
                    image_bytes = await asyncio.to_thread(asset.path.read_bytes)
                    role_name = {"nailong": "奶龙", "naiwa": "奶蛙"}.get(asset.label, "奶图")
                    source_caption = f"像素{role_name}"
                except OSError:
                    LOGGER.warning("Pixel art asset missing path=%s", asset.path)
            elif reference_id or has_inline_image:
                target = await resolve_image_target(channel, message)
                if target.file_key:
                    image_bytes = await download_target(channel, target)
                if not image_bytes:
                    return ResponsePlan(
                        messages=(MessageAction(
                            content={"text": "没能读取到原图，请回复一张图片或直接带图再试一次。"},
                            options=options,
                        ),),
                        handled=True,
                    )
            else:
                random_asset = await asyncio.to_thread(
                    store.random_milk_asset,
                    label=request.label_override,
                    external_only=is_external_platform,
                )
                if random_asset is None:
                    return ResponsePlan(
                        messages=(MessageAction(
                            content={"text": "图库里还没有可用的奶图，先发几张奶龙或奶蛙图吧！"},
                            options=options,
                        ),),
                        handled=True,
                    )
                try:
                    image_bytes = await asyncio.to_thread(random_asset.path.read_bytes)
                    role_name = {"nailong": "奶龙", "naiwa": "奶蛙"}.get(random_asset.label, "奶图")
                    source_caption = f"像素{role_name}"
                except OSError:
                    LOGGER.warning("Pixel art random asset missing path=%s", random_asset.path)

            if not image_bytes:
                return ResponsePlan(
                    messages=(MessageAction(
                        content={"text": "读取图片失败了，换一张图试试吧。"},
                        options=options,
                    ),),
                    handled=True,
                )

            try:
                result = await asyncio.to_thread(
                    build_pixel_art_card,
                    image_bytes,
                    width=request.width or DEFAULT_PIXEL_WIDTH,
                    caption=source_caption,
                )
            except Exception:
                LOGGER.exception("Failed to render pixel art card")
                return ResponsePlan(
                    messages=(MessageAction(
                        content={"text": "这张图片暂时无法转换成像素画，换一张图试试吧。"},
                        options=options,
                    ),),
                    handled=True,
                )

            if context.platform == "feishu":
                content: dict[str, Any] = {
                    "card": result.card,
                    "fallback_text": result.fallback_text,
                }
            else:
                content = {"text": result.fallback_text}
            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        return ResponsePlan(
            tasks=(AsyncTask(
                name="pixel_art",
                lane="background",
                run=run_pixel_art,
                fallback_messages=(MessageAction(
                    content={"text": "像素画队列有点忙，稍后再试一次吧。"},
                    options=options,
                ),),
            ),),
            handled=True,
        )

    async def build_gaussian_splat_plan(
        context: MessageContext,
        request: GaussianSplatRequest,
    ) -> ResponsePlan:
        message = context.metadata["legacy_message"]
        reference_id = context.reply_to_message_id or _raw_parent_id(message)
        has_inline_image = any(
            resource.type in {"image", "sticker"} for resource in message.resources
        )
        options = {"reply_to": context.message_id}

        async def run_gaussian_splat() -> ResponsePlan | None:
            image_bytes: bytes | None = None
            asset = (
                await asyncio.to_thread(
                    store.asset_for_reference,
                    reference_id,
                    external_only=is_external_platform,
                )
                if reference_id else None
            )
            if asset is not None:
                try:
                    image_bytes = await asyncio.to_thread(asset.path.read_bytes)
                except OSError:
                    LOGGER.warning("Gaussian splat asset missing path=%s", asset.path)
            elif reference_id or has_inline_image:
                target = await resolve_image_target(channel, message)
                if target.file_key:
                    image_bytes = await download_target(channel, target)
                if not image_bytes:
                    return ResponsePlan(
                        messages=(MessageAction(
                            content={"text": "没能读取到原图，请回复一张图片或直接带图再试一次。"},
                            options=options,
                        ),),
                        handled=True,
                    )
            else:
                random_asset = await asyncio.to_thread(
                    store.random_milk_asset,
                    label=request.label_override,
                    external_only=is_external_platform,
                )
                if random_asset is None:
                    return ResponsePlan(
                        messages=(MessageAction(
                            content={"text": "图库里还没有可用的奶图，先发几张奶龙或奶蛙图吧！"},
                            options=options,
                        ),),
                        handled=True,
                    )
                try:
                    image_bytes = await asyncio.to_thread(random_asset.path.read_bytes)
                except OSError:
                    LOGGER.warning(
                        "Gaussian splat random asset missing path=%s",
                        random_asset.path,
                    )

            if not image_bytes:
                return ResponsePlan(
                    messages=(MessageAction(
                        content={"text": "读取图片失败了，换一张图试试吧。"},
                        options=options,
                    ),),
                    handled=True,
                )

            try:
                if context.platform == "qq":
                    rendered = await asyncio.to_thread(
                        render_gaussian_splat_frame,
                        image_bytes,
                        style=request.style,
                    )
                    style_label = "高斯点云" if request.style == "point-cloud" else "伪 3D 高斯泼溅"
                    content: dict[str, Any] = {
                        "image": {"source": rendered},
                        "caption": f"{style_label}（QQ 返回静态 3D 预览）",
                    }
                else:
                    rendered = await asyncio.to_thread(
                        render_gaussian_splat_gif,
                        image_bytes,
                        style=request.style,
                    )
                    content = {"image": {"source": rendered}}
            except Exception:
                LOGGER.exception("Failed to render gaussian splat")
                return ResponsePlan(
                    messages=(MessageAction(
                        content={"text": "这张图片暂时无法生成伪 3D 高斯泼溅，换一张清晰一点的图试试吧。"},
                        options=options,
                    ),),
                    handled=True,
                )

            return ResponsePlan(
                messages=(MessageAction(content=content, options=options),),
                handled=True,
            )

        return ResponsePlan(
            tasks=(AsyncTask(
                name="gaussian_splat",
                lane="background",
                run=run_gaussian_splat,
                fallback_messages=(MessageAction(
                    content={"text": "伪 3D 高斯泼溅队列有点忙，稍后再试一次吧。"},
                    options=options,
                ),),
            ),),
            handled=True,
        )

    async def build_annual_report_plan(
        context: MessageContext,
        request: AnnualReportRequest,
    ) -> ResponsePlan:
        options = {"reply_to": context.message_id}
        target_year = request.year or datetime.now(LOCAL_TIMEZONE).year

        if request.scope == "group" and context.chat_type not in {"group", "topic"}:
            return ResponsePlan(
                messages=(MessageAction(
                    content={"text": "群年度报告要在群里发送「群年度报告」查看哦，私聊可以直接发「年度报告」看个人版！"},
                    options=options,
                ),),
                handled=True,
            )

        async def run_annual_report() -> ResponsePlan:
            today_tag = datetime.now(LOCAL_TIMEZONE).strftime("%Y%m%d")
            if request.scope == "group":
                report = await asyncio.to_thread(
                    store.group_annual_report,
                    year=target_year,
                    chat_id=context.chat_id,
                )
                web_url = _annual_web_url_for_channel(
                    year=target_year,
                    scope="group",
                    chat_hash=report.chat_hash,
                )
                fallback_text = format_group_report_text(report, web_url=web_url)
                poster_bytes = await asyncio.to_thread(
                    render_group_annual_poster,
                    report,
                    assets_dir=store.assets_dir,
                )
                voice, spoken_text = build_group_annual_speech_line(report)

                async def _send_group_speech() -> ResponsePlan | None:
                    await send_annual_report_speech(
                        context.chat_id,
                        voice,
                        spoken_text,
                        reply_to=context.message_id,
                        user_id=context.sender_id,
                    )
                    return None

                speech_tasks = (
                    (AsyncTask(
                        name=f"annual_report_speech:group:{target_year}",
                        run=_send_group_speech,
                        lane="proactive",
                    ),)
                    if speech_dispatcher is not None
                    else ()
                )
                if channel.scope.platform == "feishu":
                    card = build_group_annual_card(report, web_url=web_url)
                    return ResponsePlan(
                        messages=(MessageAction(
                            content={
                                "card": card,
                                "card_banner": {
                                    "source": poster_bytes,
                                    "cache_key": f"annual:group:{target_year}:{report.chat_hash[:12]}:{today_tag}:{report.total_observations}",
                                    "alt": f"{target_year} 本群奶家年度报告长图",
                                    "preview": True,
                                },
                                "fallback_text": fallback_text,
                            },
                            options=options,
                        ),),
                        tasks=speech_tasks,
                        handled=True,
                    )
                return ResponsePlan(
                    messages=(
                        MessageAction(
                            content={"image": {"source": poster_bytes}},
                            options=options,
                        ),
                        MessageAction(
                            content={"text": fallback_text},
                            options=options,
                        ),
                    ),
                    tasks=speech_tasks,
                    handled=True,
                )

            # 个人年度报告始终汇总该用户在所有奶龙群的完整数据；若在群内触发，额外提供本群报告按钮。
            current_group_hash = (
                store.identity_hash(context.chat_id)
                if context.chat_type in {"group", "topic"}
                else None
            )
            report = await asyncio.to_thread(
                store.personal_annual_report,
                year=target_year,
                sender_id=context.sender_id,
                chat_id=None,
                fallback_name=context.sender_name,
            )
            web_url = _annual_web_url_for_channel(
                year=target_year,
                scope="personal",
                chat_hash=None,
                user_hash=report.user_hash,
            )
            group_web_url = (
                _annual_web_url_for_channel(
                    year=target_year,
                    scope="group",
                    chat_hash=current_group_hash,
                )
                if current_group_hash
                else None
            )
            fallback_text = format_personal_report_text(report, web_url=web_url)
            poster_bytes = await asyncio.to_thread(
                render_personal_annual_poster,
                report,
                assets_dir=store.assets_dir,
            )
            voice, spoken_text = build_personal_annual_speech_line(report)

            async def _send_personal_speech() -> ResponsePlan | None:
                await send_annual_report_speech(
                    context.chat_id,
                    voice,
                    spoken_text,
                    reply_to=context.message_id,
                    user_id=context.sender_id,
                )
                return None

            speech_tasks = (
                (AsyncTask(
                    name=f"annual_report_speech:personal:{target_year}",
                    run=_send_personal_speech,
                    lane="proactive",
                ),)
                if speech_dispatcher is not None
                else ()
            )
            if channel.scope.platform == "feishu":
                card = build_personal_annual_card(
                    report,
                    web_url=web_url,
                    group_web_url=group_web_url,
                )
                return ResponsePlan(
                    messages=(MessageAction(
                        content={
                            "card": card,
                            "card_banner": {
                                "source": poster_bytes,
                                "cache_key": f"annual:personal:{target_year}:{report.user_hash[:12]}:{(report.chat_hash or 'all')[:8]}:{today_tag}:{report.total_observations}",
                                "alt": f"{target_year} 奶家个人年度报告长图",
                                "preview": True,
                            },
                            "fallback_text": fallback_text,
                        },
                        options=options,
                    ),),
                    tasks=speech_tasks,
                    handled=True,
                )
            return ResponsePlan(
                messages=(
                    MessageAction(
                        content={"image": {"source": poster_bytes}},
                        options=options,
                    ),
                    MessageAction(
                        content={"text": fallback_text},
                        options=options,
                    ),
                ),
                tasks=speech_tasks,
                handled=True,
            )

        return ResponsePlan(
            tasks=(AsyncTask(
                name=f"annual_report:{request.scope}:{target_year}",
                run=run_annual_report,
                lane="annual_report",
                fallback_messages=(MessageAction(
                    content={"text": "奶龙正在加班翻账本，年度报告排队太挤啦，稍后再试一次吧！"},
                    options=options,
                ),),
            ),),
            handled=True,
        )

    async def build_milk_network_plan(
        context: MessageContext,
        request: MilkNetworkRequest,
    ) -> ResponsePlan:
        options = {"reply_to": context.message_id}
        if context.chat_type != "group":
            return ResponsePlan(
                messages=(MessageAction(
                    content={"text": "奶家人关系网要在群里查看哦。"},
                    options=options,
                ),),
                handled=True,
            )

        if request.action == "leaderboard":
            board = await asyncio.to_thread(store.milk_pair_leaderboard, context.chat_id)
            if not board["top_pairs"]:
                return ResponsePlan(
                    messages=(MessageAction(
                        content={"text": "本群还没有奶家人配对记录，先发「奶家人配对」攒点缘分吧！"},
                        options=options,
                    ),),
                    handled=True,
                )
            lines = [f"💞 本群奶家人关系网（累计 {board['total_records']} 次配对）"]
            for idx, item in enumerate(board["top_pairs"], 1):
                mutual = f" · 双向奔赴 {item['mutual_days']} 天" if item["mutual_days"] else ""
                lines.append(
                    f"{idx}. {item['left_name']} × {item['right_name']}："
                    f"{item['pair_count']} 次（均默契 {item['avg_compatibility']}%{mutual}）"
                )
            titles = []
            top = board["top_pairs"][0]
            titles.append(f"🏆 天选奶CP：{top['left_name']} × {top['right_name']}")
            if board["most_loyal"]:
                loyal = board["most_loyal"]
                titles.append(
                    f"💍 最专一奶友：{loyal['name']}（{loyal['ratio_percent']}% 都配到 {loyal['partner_name']}）"
                )
            if board["most_varied"]:
                varied = board["most_varied"]
                titles.append(
                    f"🦋 最花心奶友：{varied['name']}（已解锁 {varied['distinct_partners']} 位搭子）"
                )
            lines.append("")
            lines.extend(titles)
            text = "\n".join(lines)
            if channel.scope.platform == "feishu":
                card = {
                    "schema": "2.0",
                    "config": {"summary": {"content": lines[0]}},
                    "header": {
                        "template": "purple",
                        "title": {"tag": "plain_text", "content": "💞 奶家人关系网 · CP榜"},
                    },
                    "body": {
                        "elements": [
                            {"tag": "markdown", "content": "\n".join(lines[1:])},
                            {
                                "tag": "markdown",
                                "content": "发送「我的奶族谱」或「我和 @群友 缘分」查看更多",
                            },
                        ],
                    },
                }
                return ResponsePlan(
                    messages=(MessageAction(
                        content={"card": card, "fallback_text": text},
                        options=options,
                    ),),
                    handled=True,
                )
            return ResponsePlan(
                messages=(MessageAction(content={"text": text}, options=options),),
                handled=True,
            )

        if request.action == "genealogy":
            data = await asyncio.to_thread(
                store.milk_family_genealogy,
                context.chat_id,
                context.sender_id,
            )
            if not data["partners"]:
                return ResponsePlan(
                    messages=(MessageAction(
                        content={"text": "你在本群还没有配对记录，先发「奶家人配对」开启你的奶族谱吧！"},
                        options=options,
                    ),),
                    handled=True,
                )
            lines = [
                f"📜 {data['user_name']} 的奶族谱",
                f"累计参与 {data['total_records']} 次配对，解锁 {data['distinct_partners']} 位奶搭子：",
            ]
            for idx, item in enumerate(data["partners"], 1):
                mutual = f" · 双向 {item['mutual_days']} 天" if item["mutual_days"] else ""
                lines.append(
                    f"{idx}. {item['partner_name']}：同框 {item['pair_count']} 次"
                    f"（最高默契 {item['max_compatibility']}%{mutual}）"
                )
            if data["top_admirer"]:
                admirer = data["top_admirer"]
                lines.append(f"\n💘 最常抽到你的人：{admirer['name']}（{admirer['count']} 次）")
            return ResponsePlan(
                messages=(MessageAction(
                    content={"text": "\n".join(lines)},
                    options=options,
                ),),
                handled=True,
            )

        # affinity
        if not request.target_user_id:
            return ResponsePlan(
                messages=(MessageAction(
                    content={"text": "请 @ 一位群友来查缘分，例如：我和 @张三 缘分"},
                    options=options,
                ),),
                handled=True,
            )
        if request.target_user_id == context.sender_id:
            return ResponsePlan(
                messages=(MessageAction(
                    content={"text": "自己跟自己当然是 100% 奶龙自恋狂啦，换个群友 @ 试试吧！"},
                    options=options,
                ),),
                handled=True,
            )
        info = await asyncio.to_thread(
            store.milk_pair_affinity,
            context.chat_id,
            context.sender_id,
            request.target_user_id,
        )
        lines = [
            f"✨ {info['user_name']} × {info['target_name']} 奶缘分档案",
            f"关系评级：{info['tier']}",
            f"名字/奶名契合度：{info['relevance_percent']}%",
        ]
        if info["total_pairs"] > 0:
            lines.append(
                f"历史配对：共 {info['total_pairs']} 次"
                f"（你抽到 TA {info['a_to_b']} 次，TA 抽到你 {info['b_to_a']} 次）"
            )
            if info["mutual_days"]:
                lines.append(f"双向奔赴：{info['mutual_days']} 天")
            lines.append(
                f"历史默契度：平均 {info['avg_compatibility']}% / 最高 {info['max_compatibility']}%"
            )
            if info["last_day"]:
                lines.append(f"最近同框：{info['last_day']}")
        else:
            lines.append("历史配对：暂无同框记录，快去发「奶家人配对」解锁吧！")
        return ResponsePlan(
            messages=(MessageAction(content={"text": "\n".join(lines)}, options=options),),
            handled=True,
        )

    async def build_admin_plan(
        context: MessageContext,
        action: str,
    ) -> ResponsePlan:
        quiet = action == "quiet"
        await asyncio.to_thread(
            store.set_proactive_enabled,
            context.chat_id,
            not quiet,
        )
        text = (
            "好，我安静一点。以后只在被 @、识图或收到命令时说话。"
            if quiet else "收到，恢复正常参与。"
        )
        return ResponsePlan(
            messages=(MessageAction(
                content={"text": text},
                options={"reply_to": context.message_id},
            ),),
            handled=True,
        )

    def command_capability_matches(
        context: MessageContext,
        capability: str,
    ) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        message = context.metadata["legacy_message"]
        text = context.text
        addressed = context.mentioned_bot or context.chat_type == "p2p"
        mentioned_users = mentioned_user_ids(message, body_text=text)

        if capability == "milk_family_easter_egg":
            return bool(
                addressed
                and match_family_easter_egg_trigger(text) is not None
                and parse_milk_family_album_command(text) is None
                and parse_milk_brawl_command(text) is None
                and parse_hall_of_fame_command(text) is None
            )
        if capability == "milk_family_album":
            return bool(addressed and parse_milk_family_album_command(text) is not None)
        if capability == "milk_family_blind_box":
            return bool(addressed and text.strip() in {"奶家族盲盒", "奶家族", "家族盲盒"})
        if capability == "silhouette_guess":
            if parse_silhouette_command(text) is not None:
                return addressed
            # 飞书统一通过剪影卡片内置输入框作答，避免拦截群里日常聊天（如「奶粉」「奶茶」等）。
            if channel.scope.platform == "feishu":
                return False
            if match_family_character_guess(text) is not None:
                if context.chat_id in open_silhouette_chats:
                    return True
                if message.reply_to_message_id:
                    return (
                        store.silhouette_round_by_card(
                            card_message_id=message.reply_to_message_id,
                        )
                        is not None
                    )
            return False
        if capability == "milk_brawl":
            return bool(addressed and parse_milk_brawl_command(text) is not None)
        if capability == "hall_of_fame":
            return bool(addressed and parse_hall_of_fame_command(text) is not None)
        if capability == "milk_pair":
            return re.fullmatch(
                r"(?:奶家人\s*配对(?:\s*换一个)?|配对\s*换一个|换一个)", text.strip(),
            ) is not None

        if capability == "enterprise_emoji":
            return bool(
                feishu_emoji_ids
                and addressed
                and re.fullmatch(r"(?:奶龙|奶蛙)表情[ \t:：]*(.*)", text.strip())
            )
        if capability == "random_milk_image":
            return is_random_milk_command(text)
        if capability == "milk_avatar":
            return bool(
                addressed
                and parse_milk_avatar_command(text) is not None
            )
        if capability == "milk_text":
            if not addressed:
                return False
            if parse_milk_meme_command(text) is not None:
                return True
            try:
                return parse_milk_text_command(text) is not None
            except ValueError:
                return True
        if capability == "milk_name_for_other":
            return bool(
                context.mentioned_bot
                and mentioned_users
                and parse_custom_milk_name_command(text) is None
                and is_milk_name_grant_for_other_command(text)
            )
        if capability == "milk_name":
            return bool(
                (
                    is_milk_name_command(text)
                    or parse_custom_milk_name_command(text) is not None
                )
                and (context.mentioned_bot or context.chat_type != "group")
            )
        if capability == "milk_fortune":
            return bool(
                is_milk_fortune_command(text)
                or parse_fortune_collection_command(text)
            )
        if capability == "qq_milk_family":
            return bool(
                context.platform == "qq"
                and context.mentioned_bot
                and text.strip() in {"接奶", "奶家人"}
                and not has_direct_image(message)
            )
        if capability == "milk_family_lookup":
            return bool(
                context.mentioned_bot
                and mentioned_users
                and not has_direct_image(message)
                and not (context.reply_to_message_id or _raw_parent_id(message))
            )
        if capability == "douyin_topic":
            return bool(context.mentioned_bot and parse_douyin_topic_request(text))
        if capability == "hdr_milk_image":
            return is_hdr_milk_command(text)
        if capability == "weird_image":
            return text.strip() in {"标怪图", "取消怪图"}
        if capability == "image_correction":
            return parse_correction_command(text) is not None
        if capability == "daily_stats":
            return is_daily_stats_command(text)
        if capability == "catalog":
            return is_catalog_command(text)
        if capability == "guess_game":
            guess_label = parse_guess_answer(text)
            return bool(
                is_guess_start_command(text)
                or is_guess_reveal_command(text)
                or is_guess_ranking_command(text)
                or (
                    guess_label
                    and (
                        not context.mentioned_bot
                        or getattr(channel, "guess_answers_with_mention", False)
                    )
                )
            )
        if capability == "hunter_ranking":
            return is_hunter_ranking_command(text)
        return False

    async def build_command_capability_plan(
        context: MessageContext,
        capability: str,
    ) -> ResponsePlan:
        # 仅极低概率对纯刷图类娱乐指令敷衍；今日奶运/盲盒/配对/头像/图鉴等显式功能指令绝不拦截。
        playful = {
            "random_milk_image", "hdr_milk_image",
        }
        if (
            capability in playful
            and context.chat_type == "group"
            and await asyncio.to_thread(store.proactive_enabled, context.chat_id)
            and secrets.randbelow(100) < COLD_PERCENT
        ):
            LOGGER.info(
                "Cold reply intercepted capability=%s platform=%s",
                capability,
                context.platform,
            )
            await reply(context.metadata["legacy_message"], secrets.choice(SAFE_COLD_REPLIES))
            return ResponsePlan(handled=True)
        handled = await handle_command_capability(
            context.metadata["legacy_message"],
            capability=capability,
        )
        return ResponsePlan(handled=handled)

    async def build_event_plan(
        context: MessageContext,
        callback,
    ) -> ResponsePlan:
        await callback(context.metadata["legacy_event"])
        return ResponsePlan(handled=True)

    def build_message_context(message) -> MessageContext:
        return MessageContext(
            platform=channel.scope.platform,
            message_id=message.message_id,
            chat_id=message.chat_id,
            sender_id=message.sender_id,
            sender_name=message.sender_name,
            text=message.body_text or message.content_text,
            chat_type=message.chat_type,
            content_type=message.raw_content_type,
            mentioned_bot=message.mentioned_bot,
            reply_to_message_id=message.reply_to_message_id,
            resources=tuple(
                ResourceRef(resource.type, resource.file_key)
                for resource in message.resources
            ),
            mentions=tuple(
                MentionRef(mention.user_id, mention.name, mention.is_bot)
                for mention in message.mentions
            ),
            metadata={"legacy_message": message},
        )

    async def execute_response_plan(
        context: MessageContext,
        plan: ResponsePlan,
    ) -> None:
        async def send_action(action: MessageAction) -> None:
            if action.action == "update":
                if action.message_id:
                    await delivery.update_card(action.message_id, dict(action.content))
                return
            await delivery.send(
                action.chat_id or context.chat_id,
                dict(action.content),
                dict(action.options) or None,
            )

        for action in plan.messages:
            await send_action(action)
        if not plan.tasks:
            return
        scheduler = services.work_scheduler
        if scheduler is None:
            for task in plan.tasks:
                for action in task.fallback_messages:
                    await send_action(action)
            return
        for task in plan.tasks:
            result = await scheduler.submit(
                task.lane,
                lambda _task_context, runner=task.run: runner(),
                TaskContext(
                    job=task.name,
                    message=context.message_id,
                    chat=context.chat_id,
                    user=context.sender_id,
                ),
            )
            if result.outcome is WorkOutcome.SUCCESS:
                if isinstance(result.value, ResponsePlan):
                    await execute_response_plan(context, result.value)
                continue
            if result.outcome in {
                WorkOutcome.DEGRADE_TEXT,
                WorkOutcome.DROP,
                WorkOutcome.FAILED,
                WorkOutcome.RETRY,
                WorkOutcome.TIMEOUT,
            }:
                if result.error:
                    LOGGER.warning(
                        "Feature task degraded name=%s outcome=%s error=%s",
                        task.name,
                        result.outcome,
                        type(result.error).__name__,
                    )
                for action in task.fallback_messages:
                    await send_action(action)

    feature_router: FeatureRouter | None = None

    def proactive_content_matches(context: MessageContext) -> bool:
        message = context.metadata["legacy_message"]
        return (
            not has_direct_image(message)
            and not context.mentioned_bot
            and context.chat_type != "p2p"
        )

    async def build_proactive_content_plan(
        context: MessageContext,
    ) -> ResponsePlan:
        message = context.metadata["legacy_message"]

        async def run_proactive() -> ResponsePlan | None:
            # 只复读普通短文字，排除提及、引用和链接，避免复读指令或整段分享文案。
            text = context.text.strip()
            now = time_module.monotonic()
            if (
                context.chat_type == "group" and context.content_type == "text"
                and not context.mentions and not context.reply_to_message_id
                and not context.resources and 1 <= len(text) <= 120
                and not re.search(r"https?://|www\.|@", text)
                and await asyncio.to_thread(store.proactive_enabled, context.chat_id)
                and now >= last_repeat.get(context.chat_id, 0)
                and secrets.randbelow(100) < REPEAT_PERCENT
            ):
                last_repeat[context.chat_id] = float(
                    Decimal(str(now)) + Decimal(REPEAT_COOLDOWN_SECONDS)
                )
                await reply(message, f"{text}\n{secrets.choice(REPEAT_PHRASES)}")
                return None
            # 普通聊天最多触发一种主动内容，避免一条消息连发视频、展播和奶图。
            if await drift_bottle.maybe_drop_in_group(context):
                return None
            if not await maybe_random_contest_showcase(message):
                if not await maybe_douyin_video_push(message):
                    await maybe_random_push(message)
            return None

        return ResponsePlan(
            tasks=(AsyncTask(
                name="proactive_content",
                lane="proactive",
                run=run_proactive,
            ),),
            handled=True,
        )

    async def run_invited_play(message, play: InvitedPlay) -> None:
        # 保留原消息 ID、群和玩家。借现有玩法执行器，不重新投递用户消息或重入群锁。
        command = replace(
            message, body_text=play.command, content_text=play.command,
            mentions=(), resources=(), reply_to_message_id=None,
        )
        if play is InvitedPlay.GUESS:
            await start_guess(command, reuse_open=True)
        elif play is InvitedPlay.STICKER:
            context = build_message_context(command)
            plan = await StickerFeature(build_sticker_plan).handle(context)
            await execute_response_plan(context, plan)
        elif not await handle_command_capability(command, capability=play.capability):
            await reply(message, "这把没开起来，等我缓一下")

    async def handle_media_message(message) -> None:
        target = await resolve_image_target(channel, message)
        if target.reason == "quote_unavailable":
            if message.mentioned_bot:
                await reply(
                    message,
                    "暂时无法读取被回复的历史消息，请直接发送图片后再试。",
                )
            return
        if not target.file_key:
            if message.mentioned_bot or message.chat_type == "p2p":
                text = message.body_text or message.content_text
                if (
                    message.mentioned_bot and message.chat_type in {"group", "topic"}
                    and message.raw_content_type in {"text", "post"} and not message.resources
                ):
                    excluded_group: set[str] = set()
                    if channel.scope.platform == "qq":
                        excluded_group.add("奶蛙大赛")
                    if text.strip() and suggest_command(
                        text,
                        exclude_commands=excluded_group,
                        min_score=0.78,
                    ):
                        await reply_usage(message, unknown_command=True)
                    elif choose_chat_reply():
                        history = recent_mention_replies(message.chat_id)
                        record = await asyncio.to_thread(store.random_quote, text[:40])
                        selected = await select_mention_reply(
                            text, record.text if record else "", tuple(history),
                            group_pairing=message.chat_type == "group",
                            allow_guess=True,
                            persona="naiwa" if channel.scope.platform == "qq" else "nailong",
                        )
                        if selected.play and not await asyncio.to_thread(
                            store.claim_mention_play, message.message_id,
                        ):
                            return
                        if (await reply(message, selected.text)).success:
                            history.append(selected.text)
                        if selected.play:
                            await run_invited_play(message, selected.play)
                    else:
                        await reply_usage(message)
                else:
                    await reply_usage(message, unknown_command=bool(text.strip()))
            return

        reply_error = should_reply_media_error(
            mentioned_bot=message.mentioned_bot,
            chat_type=message.chat_type,
        )
        image_bytes = await download_target(channel, target)
        if not image_bytes:
            LOGGER.warning(
                "Failed to download resource kind=%s message_id=%s",
                target.resource_type,
                target.message_id,
            )
            if not reply_error:
                return
            if target.resource_type == "sticker":
                await reply(
                    message,
                    "这张表情暂时拿不到图像数据。请把它保存或转发成普通图片后再试。",
                )
            else:
                await reply(message, "图片下载失败，请重新发送。")
            return
        if len(image_bytes) > MAX_IMAGE_BYTES:
            LOGGER.warning(
                "Skipping oversized resource bytes=%d message_id=%s",
                len(image_bytes),
                target.message_id,
            )
            if reply_error:
                await reply(message, "图片超过 20 MB，暂时无法识别。")
            return
        recognition_bytes = await asyncio.to_thread(gif_recognition_frame, image_bytes)
        try:
            doubao_prediction = (
                await inference_dispatcher.detect_doubao_bytes(
                    recognition_bytes,
                    message_id=target.message_id or message.message_id,
                    chat_id=message.chat_id,
                    user_id=message.sender_id,
                )
                if doubao_detector else None
            )
            prediction = await inference_dispatcher.predict_bytes(
                recognition_bytes,
                message_id=target.message_id or message.message_id,
                chat_id=message.chat_id,
                user_id=message.sender_id,
            )
        except InferenceTaskDegraded:
            if reply_error:
                await reply(message, "当前识图任务较多，文字功能正常，请稍后再试。")
            return
        if doubao_prediction and doubao_prediction.detected:
            LOGGER.warning(
                "Rejected Doubao image chat_hash=%s message_id=%s confidence=%.3f",
                store.identity_hash(message.chat_id),
                target.message_id or message.message_id,
                doubao_prediction.confidence,
            )
            if reply_error:
                fallback_text = (
                    f"{format_prediction(prediction)}\n"
                    f"{format_concentration(prediction)}\n"
                    "豆包过滤器认为这张图疑似含豆包，本次不收录图鉴。"
                )
                concentration = milk_concentration(prediction)
                await reply_card(
                    message,
                    _handdrawn_card(
                        summary=f"疑似含豆包，本次不收录图鉴；奶含量 {concentration}%",
                        pill="AI 识别",
                        title="这张图疑似含豆包",
                        subtitle=f"最高候选：{DISPLAY_LABELS.get(prediction.label, prediction.label)}",
                        elements=[
                            _theme_highlights([
                                ("模型置信度", f"{prediction.confidence:.1%}", "accent", "on_accent"),
                                ("奶含量", f"{concentration}%", "accent_2", "on_accent_2"),
                            ]),
                            _theme_panel([
                                ("豆包过滤器认为这张图疑似含豆包，本次不收录图鉴。", "on_panel", True),
                            ]),
                        ],
                    ),
                    fallback_text,
                )
            return
        discoverer_name = message.sender_name
        if not discoverer_name:
            discoverer_name = await contact_resolver.resolve(
                message.sender_id,
                fallback="",
            )
        observation = await asyncio.to_thread(
            store.record_observation,
            image_bytes=image_bytes,
            source_message_id=target.message_id or message.message_id,
            chat_id=message.chat_id,
            chat_type=message.chat_type,
            sender_id=message.sender_id,
            predicted_label=prediction.label,
            confidence=prediction.confidence,
            accepted=prediction.accepted,
            discoverer_name=discoverer_name or None,
            asset_kind=target.resource_type,
        )
        services.notify_catalog_changed()
        if (
            sticker_describer is not None
            and not observation.asset.description
            and (
                target.resource_type == "sticker"
                or observation.asset.label in {"nailong", "naiwa"}
            )
        ):
            task = asyncio.create_task(
                describe_sticker_asset(
                    observation.asset,
                    recognition_bytes,
                    image_url=target.analysis_url,
                ),
                name=f"sticker-description:{observation.asset.id}",
            )
            detached_tasks.add(task)
            task.add_done_callback(detached_tasks.discard)
        qq_chain = (
            channel.scope.platform == "qq"
            and message.chat_type == "group"
            and message.mentioned_bot
            and observation.asset.label in {"nailong", "naiwa"}
        )
        if not observation.is_new_observation:
            LOGGER.info(
                "Skipping duplicate message source_message_id=%s",
                target.message_id or message.message_id,
            )
            if qq_chain:
                await continue_chain(
                    message, observation, prediction, include_prediction=True,
                )
            elif message.mentioned_bot:
                await reply_mention_result(message, observation, prediction)
            return

        response_mode = media_response_mode(
            mentioned_bot=message.mentioned_bot,
            chat_type=message.chat_type,
            label=observation.asset.label,
        )
        if response_mode == "prediction":
            if qq_chain:
                await continue_chain(
                    message, observation, prediction, include_prediction=True,
                )
            elif message.mentioned_bot:
                await reply_mention_result(message, observation, prediction)
            else:
                await reply(message, format_prediction(prediction))
        elif response_mode == "chain":
            await continue_chain(message, observation, prediction)

    async def build_media_plan(context: MessageContext) -> ResponsePlan:
        await handle_media_message(context.metadata["legacy_message"])
        return ResponsePlan(handled=True)

    async def on_message(message) -> None:
        remember_milk_image_generator(message)
        if message.sender_is_bot:
            return
        LOGGER.info(
            "Received message platform=%s instance=%s chat_type=%s content_type=%s "
            "resource_types=%s quoted=%s mentioned=%s",
            channel.scope.platform,
            channel.scope.instance_id,
            message.chat_type,
            message.raw_content_type,
            [resource.type for resource in message.resources],
            bool(message.reply_to_message_id),
            message.mentioned_bot,
        )
        # 按群串行处理消息，避免高并发时同一群内的上下文、会话和回复发生交叉串台。
        if len(chat_message_locks) > 512:
            for key, lock in list(chat_message_locks.items()):
                if key != message.chat_id and not lock.locked():
                    chat_message_locks.pop(key, None)
                    if len(chat_message_locks) <= 256:
                        break
        chat_lock = chat_message_locks.setdefault(message.chat_id, asyncio.Lock())
        async with chat_lock:
            sent_before = chat_send_counts.get(message.chat_id, 0)
            try:
                if (
                    message.mentioned_bot and message.chat_type in {"group", "topic"}
                    and await asyncio.to_thread(store.mention_play_claimed, message.message_id)
                ):
                    return
                # 每条群消息都记录会话，纯文字群也能在下次启动时补登记所有成员。
                await asyncio.to_thread(store.record_chat, message.chat_id, message.chat_type)
                # 用户发过一条可被机器人收到的消息，就登记为奶家人。原始 open_id
                # 不落库，查询时使用同一哈希规则匹配。
                await asyncio.to_thread(
                    store.record_milk_family_member,
                    message.sender_id,
                    display_name=message.sender_name,
                    chat_id=message.chat_id if message.chat_type == "group" else None,
                )
                if message.chat_type == "group":
                    family_member_ids.setdefault(message.chat_id, {})[
                        store.identity_hash(message.sender_id)
                    ] = message.sender_id
                # 用平台解析出的 @ 显示名补记录，不从正文昵称猜身份，不将机器人登记为群友。
                named_mentions = [
                    (mention.user_id, mention.name)
                    for mention in message.mentions
                    if mention.user_id and mention.name and not mention.is_bot
                    and channel.scope.owns("user", mention.user_id)
                ]
                if named_mentions:
                    await asyncio.to_thread(store.remember_milk_family_names, named_mentions)
                if (
                    (message.mentioned_bot or message.chat_type == "p2p")
                    and message.raw_content_type in {"text", "post"}
                    and not message.resources
                ):
                    raw_body = message.body_text or message.content_text
                    canonical = normalize_colloquial_command(raw_body)
                    if canonical != raw_body:
                        message = replace(message, body_text=canonical, content_text=canonical)
                context = build_message_context(message)
                if feature_router is None:
                    raise RuntimeError("Feature router is not initialized")
                matched_handler = feature_router.registry.select(context)
                if message.mentioned_bot or message.chat_type == "p2p":
                    LOGGER.info(
                        "Routed addressed message platform=%s handler=%s",
                        channel.scope.platform,
                        matched_handler.name if matched_handler else "none",
                    )
                plan = await matched_handler.handle(context) if matched_handler else ResponsePlan()
                await execute_response_plan(context, plan)
                # 兜底：被明确 @ 或私聊却意外吞消息未产生任何回复（且无异步任务接管）时，回一句随机冷暴力。
                if (
                    (message.mentioned_bot or message.chat_type == "p2p")
                    and not plan.tasks
                    and chat_send_counts.get(message.chat_id, 0) == sent_before
                ):
                    LOGGER.warning(
                        "Addressed message produced no reply; sending cold fallback "
                        "platform=%s chat_type=%s message_id=%s",
                        channel.scope.platform,
                        message.chat_type,
                        message.message_id,
                    )
                    await reply(message, secrets.choice(SAFE_COLD_REPLIES))
            except Exception:
                LOGGER.exception("Message handling failed")
                if not has_direct_image(message) or should_reply_media_error(
                    mentioned_bot=message.mentioned_bot,
                    chat_type=message.chat_type,
                ):
                    await reply(message, "消息处理失败，请稍后重试。")

    async def on_error(error) -> None:
        LOGGER.error("Adapter error instance=%s: %s", channel.scope.instance_id, error)

    async def initialize_group(chat_id: str) -> None:
        """手动登记全群成员，并识别最近历史消息里的表情包。"""
        await asyncio.to_thread(store.record_chat, chat_id, "group")
        try:
            members = await channel.get_chat_members(chat_id)
            await asyncio.to_thread(
                store.record_milk_family_members,
                [(member.id, member.name) for member in members],
                chat_id=chat_id,
            )
        except Exception:
            LOGGER.warning(
                "New group member enrollment failed instance=%s",
                channel.scope.instance_id,
                exc_info=True,
            )
        try:
            stickers = await channel.get_recent_stickers(chat_id)
            for sticker in stickers:
                try:
                    image_bytes = await download_target(
                        channel,
                        ImageTarget(
                            sticker.message_id,
                            sticker.file_key,
                            "sticker",
                            "resolved",
                        ),
                    )
                    if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
                        continue
                    recognition_bytes = await asyncio.to_thread(
                        gif_recognition_frame, image_bytes,
                    )
                    if doubao_detector:
                        guard = await inference_dispatcher.detect_doubao_bytes(
                            recognition_bytes,
                            message_id=f"{sticker.message_id}:guard",
                            chat_id=chat_id,
                            user_id=sticker.sender_id,
                        )
                        if guard.detected:
                            continue
                    prediction = await inference_dispatcher.predict_bytes(
                        recognition_bytes,
                        message_id=sticker.message_id,
                        chat_id=chat_id,
                        user_id=sticker.sender_id,
                    )
                    if not prediction.accepted or prediction.label not in {"nailong", "naiwa"}:
                        continue
                    observation = await asyncio.to_thread(
                        store.record_observation,
                        image_bytes=image_bytes,
                        source_message_id=sticker.message_id,
                        chat_id=chat_id,
                        chat_type="group",
                        sender_id=sticker.sender_id,
                        predicted_label=prediction.label,
                        confidence=prediction.confidence,
                        accepted=True,
                        promote_seed=True,
                        asset_kind="sticker",
                    )
                    if observation.is_new_asset:
                        services.notify_catalog_changed()
                except Exception:
                    LOGGER.warning(
                        "Historical sticker analysis failed instance=%s",
                        channel.scope.instance_id,
                        exc_info=True,
                    )
        except Exception:
            LOGGER.warning(
                "New group history initialization failed instance=%s",
                channel.scope.instance_id,
                exc_info=True,
            )
        await send_milk_name_speech(chat_id, "我进来了！")

    command_capabilities = (
        ("milk_family_easter_egg", 9_974),
        ("milk_family_album", 9_972),
        ("milk_family_blind_box", 9_970),
        ("silhouette_guess", 9_968),
        ("milk_brawl", 9_966),
        ("hall_of_fame", 9_964),
        ("milk_pair", 9_960),
        ("enterprise_emoji", 9_900),
        ("random_milk_image", 9_800),
        ("milk_avatar", 9_750),
        ("milk_text", 9_700),
        ("milk_name_for_other", 9_600),
        ("milk_name", 9_500),
        ("milk_fortune", 9_400),
        ("qq_milk_family", 9_300),
        ("milk_family_lookup", 9_200),
        ("douyin_topic", 9_100),
        ("hdr_milk_image", 9_000),
        ("weird_image", 8_900),
        ("image_correction", 8_800),
        ("daily_stats", 8_700),
        ("catalog", 8_600),
        ("guess_game", 8_500),
        ("hunter_ranking", 8_400),
    )
    command_features = tuple(
        CallbackFeature(
            capability,
            priority,
            lambda context, name=capability: command_capability_matches(context, name),
            lambda context, name=capability: build_command_capability_plan(context, name),
        )
        for capability, priority in command_capabilities
    )
    feature_router = FeatureRouter(FeatureRegistry((
        HelpFeature(build_help_plan),
        InitializationFeature(initialize_group),
        StickerFeature(build_sticker_plan),
        drift_bottle,
        QuoteFeature(build_quote_plan),
        FluxRoastFeature(build_flux_roast_plan),
        *command_features,
        SocialImportFeature(find_social_link, build_social_plan),
        AdminFeature(build_admin_plan),
        MilkNetworkFeature(build_milk_network_plan),
        AnnualReportFeature(build_annual_report_plan),
        StickerDubFeature(build_sticker_dub_plan),
        ContestFeature(build_contest_plan),
        PixelArtFeature(build_pixel_art_plan),
        GaussianSplatFeature(build_gaussian_splat_plan),
        SpeechFeature(build_speech_plan),
        CallbackFeature(
            "proactive_content",
            -9_000,
            proactive_content_matches,
            build_proactive_content_plan,
            workload=Workload.BACKGROUND,
        ),
        CallbackFeature(
            "media_recognition",
            -10_000,
            lambda _context: True,
            build_media_plan,
            workload=Workload.BACKGROUND,
        ),
    )))

    async def handle_user_added(event: MembersAdded) -> None:
        """为入群新人登记奶家人并起一次奶名。"""
        chat_id = event.chat_id
        entries: list[tuple[str, str]] = []
        kinship_names: list[tuple[str | None, str]] = []
        claimed_ids: list[str] = []
        sent = False
        LOGGER.info(
            "Milk name welcome event received instance=%s members=%d",
            channel.scope.instance_id,
            len(event.members),
        )
        await asyncio.to_thread(store.record_chat, chat_id, "group")
        await asyncio.to_thread(
            store.record_milk_family_members,
            [(member.id, member.name) for member in event.members],
            chat_id=chat_id,
        )
        family_member_ids.setdefault(chat_id, {}).update(
            {store.identity_hash(member.id): member.id for member in event.members}
        )
        operator_id = event.operator_id
        newcomer_ids = [member.id for member in event.members]
        kinship_ids: set[str] = set()
        # 自行入群时操作人可能就是新人。没有独立邀请人时只走常规欢迎。
        if operator_id and newcomer_ids and operator_id not in newcomer_ids:
            kinship_ids = await asyncio.to_thread(
                store.record_milk_kinships, chat_id, operator_id, newcomer_ids,
            )
        if not await asyncio.to_thread(store.proactive_enabled, chat_id):
            LOGGER.info(
                "Milk name welcome skipped instance=%s reason=proactive_disabled",
                channel.scope.instance_id,
            )
            return
        resolve_real_name = getattr(channel, "resolve_real_name", None)

        async def lookup_real_name(user_id: str) -> str | None:
            if resolve_real_name is not None:
                try:
                    return await resolve_real_name(user_id)
                except Exception:
                    LOGGER.warning("Milk kinship real name lookup failed instance=%s",
                                   channel.scope.instance_id)
            return None

        try:
            for user in event.members:
                user_id = user.id
                if not isinstance(user_id, str) or not user_id:
                    continue
                claimed = await asyncio.to_thread(
                    store.claim_milk_name_welcome, chat_id, user_id
                )
                if not claimed:
                    continue
                claimed_ids.append(user_id)
                display_name = user.name.strip() if isinstance(user.name, str) else ""
                if not display_name:
                    # 飞书事件可能没有 name；缺通讯录权限时也欢迎新人，不静默跳过。
                    try:
                        display_name = await channel.resolve(user_id, fallback="")
                    except Exception:
                        LOGGER.warning(
                            "Milk name welcome name lookup failed instance=%s",
                            channel.scope.instance_id,
                        )
                    display_name = display_name.strip() if isinstance(display_name, str) else ""
                name_known = bool(display_name)
                display_name = display_name or "新朋友"
                assigned = await asyncio.to_thread(
                    store.assign_milk_name,
                    user_id,
                    original_name=display_name,
                    milk_name=make_milk_name(display_name),
                    original_name_known=name_known,
                    name_options=await current_milk_name_options(),
                    replace_existing=False,
                )
                entries.append((display_name, assigned.milk_name))
                if user_id in kinship_ids:
                    real_name = user.real_name or await lookup_real_name(user_id)
                    kinship_names.append((real_name, assigned.milk_name))

            if not entries:
                LOGGER.info(
                    "Milk name welcome skipped instance=%s reason=no_new_members",
                    channel.scope.instance_id,
                )
                return
            welcome_text = format_milk_name_welcome(entries)
            welcome_content: dict[str, Any] = {"text": welcome_text}
            welcome_voice = secrets.choice(("nailong", "naiwa"))
            welcome_speech = None
            if kinship_names and operator_id:
                inviter = await asyncio.to_thread(store.milk_name_for_user, operator_id)
                inviter_real_name = await lookup_real_name(operator_id)
                if inviter is None:
                    display_name = inviter_real_name or "邀请人"
                    inviter = await asyncio.to_thread(
                        store.assign_milk_name, operator_id, original_name=display_name,
                        milk_name=make_milk_name(display_name),
                        original_name_known=bool(inviter_real_name),
                        name_options=await current_milk_name_options(), replace_existing=False,
                    )
                inviter_name = (
                    f"{inviter_real_name}（奶名：{inviter.milk_name}）"
                    if inviter_real_name else f"奶名：{inviter.milk_name}"
                )
                newcomers = "、".join(
                    f"{real_name}（奶名：{milk_name}）" if real_name else f"奶名：{milk_name}"
                    for real_name, milk_name in kinship_names
                )
                welcomed_kinship_ids = [user_id for user_id in claimed_ids if user_id in kinship_ids]
                dialogue = pick_milk_kinship_dialogue(chat_id, operator_id, welcomed_kinship_ids)
                nailong, naiwa = dialogue
                welcome_speech = format_milk_kinship_speech(
                    (inviter_real_name, inviter.milk_name), kinship_names,
                    nailong if welcome_voice == "nailong" else naiwa,
                )
                welcome_content = {
                    "card": build_banner_reply_card(
                        build_milk_kinship_card(
                            inviter_name, newcomers,
                            welcome_text if len(kinship_names) < len(entries) else "", dialogue,
                        ),
                        mention_open_id=None,
                        banner_variant="milk-kinship",
                        collapsible=False,
                    ),
                    "card_banner": MILK_KINSHIP_BANNER,
                }
                welcome_text += (
                    f"\n{inviter_name}和{newcomers}结奶亲啦！"
                    f"\n奶龙：{nailong}"
                    f"\n奶蛙：{naiwa}"
                )
            text_result, audio_result = await responses.send_text_with_optional_speech(
                ResponseBundle(
                    message_id=f"welcome:{secrets.token_hex(8)}",
                    chat_id=chat_id,
                    user_id=claimed_ids[0] if claimed_ids else "",
                    text_content=welcome_content,
                    speech_text=welcome_speech or format_milk_name_welcome_speech(
                        entries, voice=welcome_voice,
                    ),
                    voice=welcome_voice,
                    audio_source="opus",
                )
            )
            if "card" in welcome_content and not text_result.success and text_result.error and (
                text_result.error.code not in {ErrorCode.TARGET_REVOKED, ErrorCode.SEND_TIMEOUT}
            ):
                # 卡片被明确拒绝时只补文字，语音已独立尝试发送。
                text_result = await delivery.send(chat_id, {"text": welcome_text})
            sent = text_result.success
            if not sent:
                LOGGER.error(
                    "Milk name welcome failed instance=%s members=%d error_code=%s",
                    channel.scope.instance_id,
                    len(entries),
                    getattr(text_result.error, "code", None),
                )
                return
            LOGGER.info(
                "Milk name welcome sent instance=%s members=%d voice_sent=%s",
                channel.scope.instance_id,
                len(entries),
                bool(audio_result and audio_result.success),
            )
        except Exception:
            LOGGER.error(
                "Milk name welcome handling failed instance=%s members=%d",
                channel.scope.instance_id,
                len(entries),
            )
        finally:
            # 只释放当前处理者占用的新人，不触碰以前成功欢迎过的人。
            if not sent:
                for user_id in claimed_ids:
                    await asyncio.to_thread(store.release_milk_name_welcome, chat_id, user_id)

    async def handle_card_action(event: CardAction) -> None:
        if SILHOUETTE_GUESS_FIELD in event.form_value:
            async with chat_message_locks.setdefault(event.chat_id, asyncio.Lock()):
                await _handle_silhouette_card_submit(event)
            return
        if COMMENT_FIELD in event.form_value:
            async with chat_message_locks.setdefault(event.chat_id, asyncio.Lock()):
                await drift_bottle.comment_on_bottle(event)
            return
        if not isinstance(event.value, dict):
            return
        if event.value.get("action") == SILHOUETTE_REVEAL_ACTION:
            raw_rid = event.value.get("round_id")
            rid = int(raw_rid) if isinstance(raw_rid, int) else None
            async with chat_message_locks.setdefault(event.chat_id, asyncio.Lock()):
                await _handle_silhouette_card_reveal(event, rid)
            return
        if event.value.get("action") == SILHOUETTE_NEXT_ACTION:
            # 禁用旧卡片按钮自动弹新题，避免历史卡片被误点或网关重放导致群里凭空弹题。
            return
        if event.value.get("action") == OPEN_BOTTLE_ACTION:
            async with chat_message_locks.setdefault(event.chat_id, asyncio.Lock()):
                await drift_bottle.open_bottle(event)
            return
        mention_open_id = event.value.get("_mention_open_id")
        if not isinstance(mention_open_id, str) or not mention_open_id:
            mention_open_id = None
        banner_variant, card_banner = choose_card_banner(
            event.value.get("_banner_variant")
        )

        def updated_card(card: dict[str, Any]) -> dict[str, Any]:
            if channel.scope.platform != "feishu":
                return card
            return {
                "card": build_banner_reply_card(
                    card,
                    mention_open_id=mention_open_id,
                    banner_variant=banner_variant,
                ),
                "card_banner": card_banner,
            }

        if event.value.get("action") == "help_section":
            requested = event.value.get("section")
            section = requested if requested in HELP_SECTION_ALIASES else None
            text = format_help_message(
                args.daily_report_time,
                platform=channel.scope.platform,
                allow_proactive=getattr(channel, "allow_proactive", False),
                speech_enabled=services.speech_client is not None,
                section=section,
            )
            if feishu_emoji_ids and section == "识图":
                text += (
                    "\n\n奶龙表情 点赞\n"
                    "发送「奶龙表情」查看可用列表；把「点赞」换成表情名即可点播。"
                )
            result = await delivery.update_card(
                event.message_id,
                updated_card(build_help_card(text, section=section)),
            )
            if not result.success:
                LOGGER.error("Failed to update help card: %s", result.error)
            return
        parsed = parse_correction_card_action(event.value)
        if parsed is None:
            LOGGER.info("Ignored unknown card action tag=%s", event.tag)
            return
        observation_id, label, image_key = parsed
        correction = await asyncio.to_thread(
            store.correct_card_label,
            event.message_id,
            observation_id,
            label,
        )
        if correction is None:
            LOGGER.warning(
                "Rejected stale card correction message_id=%s observation_id=%s",
                event.message_id,
                observation_id,
            )
            return
        if correction.new_label in {"nailong", "naiwa"}:
            services.notify_catalog_changed()
        observation = await asyncio.to_thread(store.observation_by_id, observation_id)
        if observation is None:
            LOGGER.error("Corrected observation disappeared id=%s", observation_id)
            return
        rarity = None
        if observation.asset.label in {"nailong", "naiwa"}:
            rarity = await asyncio.to_thread(store.asset_rarity, observation.asset.id)
        updated = build_correction_confirmation_card(
            observation,
            rarity,
            image_key=image_key,
        )
        result = await delivery.update_card(event.message_id, updated_card(updated))
        if result.success:
            LOGGER.info(
                "Updated correction card message_id=%s asset_id=%s label=%s",
                event.message_id,
                observation.asset.id,
                observation.asset.label,
            )
        else:
            LOGGER.error("Failed to update correction card: %s", result.error)

    async def on_reject(event) -> None:
        LOGGER.info("Message rejected reason=%s", event.reason)

    event_router = FeatureRouter(FeatureRegistry((
        CallbackFeature(
            "card_correction",
            10_000,
            lambda context: context.event_type == "card_action",
            lambda context: build_event_plan(context, handle_card_action),
        ),
        CallbackFeature(
            "member_welcome",
            9_000,
            lambda context: context.event_type == "members_added",
            lambda context: build_event_plan(context, handle_user_added),
        ),
    )))

    async def on_card_action(event: CardAction) -> None:
        context = MessageContext(
            platform=channel.scope.platform,
            message_id=event.message_id,
            chat_id="",
            sender_id="",
            event_type="card_action",
            metadata={"legacy_event": event},
        )
        plan = await event_router.route(context)
        await execute_response_plan(context, plan)

    async def on_user_added(event: MembersAdded) -> None:
        context = MessageContext(
            platform=channel.scope.platform,
            message_id=f"members-added:{secrets.token_hex(8)}",
            chat_id=event.chat_id,
            sender_id="",
            chat_type="group",
            event_type="members_added",
            metadata={"legacy_event": event},
        )
        plan = await event_router.route(context)
        await execute_response_plan(context, plan)

    channel.on("message", on_message)
    channel.on("card_action", on_card_action)
    channel.on("error", on_error)
    channel.on("reject", on_reject)
    channel.on("members_added", on_user_added)
    await enroll_existing_group_members()
    LOGGER.info(
        "Starting adapter platform=%s instance=%s model=%s device=%s threshold=%.3f "
        "doubao_detector=%s "
        "doubao_threshold=%s state_dir=%s "
        "daily_report_time=%s catalog_document_sync=%s hdr_probability=%.2f hdr_peak_nits=%.0f "
        "random_push_probability=%.2f random_push_cooldown_seconds=%d "
        "douyin_cookie_search=%s douyin_video_push_probability=%.2f "
        "douyin_video_push_window_seconds=%d douyin_video_push_max_per_window=%d",
        channel.scope.platform,
        channel.scope.instance_id,
        getattr(args, "milk_model", None) or args.model,
        predictor.device,
        predictor.threshold,
        bool(doubao_detector),
        doubao_detector.threshold if doubao_detector else None,
        args.state_dir,
        args.daily_report_time.strftime("%H:%M"),
        bool(catalog_document),
        args.random_push_hdr_probability,
        args.hdr_peak_nits,
        args.random_push_probability,
        args.random_push_cooldown_seconds,
        bool(args.douyin_cookie_file),
        args.douyin_video_push_probability,
        args.douyin_video_push_window_seconds,
        args.douyin_video_push_max_per_window,
    )
    report_task = asyncio.create_task(daily_report_loop())
    if channel.scope.platform == "feishu":
        bottle_task = asyncio.create_task(
            drift_bottle.private_drop_loop(chat_message_locks),
            name=f"drift-bottle:{channel.scope.instance_id}",
        )
        detached_tasks.add(bottle_task)

    async def sticker_backfill_loop() -> None:
        if sticker_describer is None:
            return
        visited: set[int] = set()
        semaphore = asyncio.Semaphore(3)

        async def annotate(asset: AssetRecord) -> None:
            async with semaphore:
                try:
                    image_bytes = await asyncio.to_thread(asset.path.read_bytes)
                    recognition_bytes = await asyncio.to_thread(
                        gif_recognition_frame,
                        image_bytes,
                    )
                    await describe_historical_sticker_asset(asset, recognition_bytes)
                except OSError:
                    await asyncio.to_thread(
                        store.mark_asset_description_failed,
                        asset.id,
                        "图片文件无法读取",
                    )

        while True:
            assets = await asyncio.to_thread(store.unannotated_assets, limit=2000)
            assets = [asset for asset in assets if asset.id not in visited][:20]
            if not assets:
                return
            for asset in assets:
                visited.add(asset.id)
            await asyncio.gather(*(annotate(asset) for asset in assets))

    sticker_backfill_task = asyncio.create_task(
        sticker_backfill_loop(),
        name=f"sticker-backfill:{channel.scope.instance_id}",
    )
    detached_tasks.add(sticker_backfill_task)
    sticker_backfill_task.add_done_callback(detached_tasks.discard)
    catalog_sync_task = (
        asyncio.create_task(catalog_document_sync_loop())
        if catalog_document
        else None
    )
    if catalog_document:
        services.catalog_sync_events.append(catalog_sync_event)
    try:
        await channel.connect()
    finally:
        if catalog_document:
            services.catalog_sync_events.remove(catalog_sync_event)
        tasks = [report_task, *detached_tasks]
        if catalog_sync_task:
            tasks.append(catalog_sync_task)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logging.getLogger("Lark").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(run_bot(parse_args()))


if __name__ == "__main__":
    main()
