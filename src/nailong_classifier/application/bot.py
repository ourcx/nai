from __future__ import annotations

import argparse
import asyncio
import ctypes
import gc
import json
import logging
import os
import re
import secrets
import time as time_module
from collections import deque
from contextlib import suppress
from dataclasses import replace
from decimal import Decimal
from functools import lru_cache, partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx

from ..adapters.base import (
    BotAdapter,
    CardAction,
    ErrorCode,
    ImageTarget,
    MembersAdded,
    SendError,
    SendResult,
)
from ..adapters.config import create_adapter, load_adapter_configs
from ..classification.doubao import DoubaoDetector
from ..classification.model import NailongPredictor
from ..domain.group_banter import InvitedPlay
from ..domain.meme_remix import MILK_NAME_MEME_COMBINATIONS, MILK_NAME_MEME_SEEDS
from ..domain.milk_family import (
    COLD_PERCENT,
    REPEAT_COOLDOWN_SECONDS,
    REPEAT_PERCENT,
    REPEAT_PHRASES,
    SAFE_COLD_REPLIES,
)
from ..domain.milk_fortune import make_milk_fortune as make_milk_fortune
from ..domain.milk_name_long_words import MILK_NAME_PREFIXES
from ..imaging.hdr import (
    DEFAULT_HDR_PEAK_NITS,
    DEFAULT_HDR_PROBABILITY,
    validate_hdr_settings,
)
from ..imaging.puzzle import try_make_puzzle_image
from ..integrations.douyin import (
    SEARCH_KEYWORDS,
    DouyinSearchError,
    DouyinVideo,
    choose_douyin_video,
    download_douyin_cover,
    search_douyin_videos,
)
from ..integrations.meme_knowledge import MemeKnowledgeClient
from ..integrations.mention_chat import choose_chat_reply, select_mention_reply
from ..integrations.social_media import find_social_link
from ..integrations.speech import NailongSpeechClient, SpeechError
from ..integrations.sticker_descriptions import (
    StickerDescriptionClient,
    StickerDescriptionError,
)
from ..persistence.storage import (
    LEGACY_NAME_FALLBACKS,
    LOCAL_TIMEZONE,
    AssetRecord,
    BotStore,
    CatalogStats,
)
from .ai_mod_dispatcher import AIModDispatcher
from .card_actions import CardActionRegistry
from .cards import (
    CARD_ASSET_DIR,
    CARD_BANNERS,
    CARD_THEME_COLORS,
    DRIFT_BOTTLE_BANNERS,
    FREE_KINSHIP_ACCEPT_ACTION,
    FREE_KINSHIP_CANCEL_ACTION,
    FREE_KINSHIP_REJECT_ACTION,
    HATCH_MILK_EGG_ACTION,
    MILK_EGG_BANNER,
    MILK_KINSHIP_BANNER,
    MILK_PLAN_BANNERS,
    MILK_PLAN_QR_PATH,
    SILHOUETTE_GUESS_FIELD,
    SILHOUETTE_NEXT_ACTION,
    SILHOUETTE_REVEAL_ACTION,
    _correction_buttons,
    _handdrawn_card,
    _milk_progress_chart,
    _theme_highlights,
    _theme_image,
    _theme_panel,
    _theme_pill,
    _theme_text,
    _theme_token,
    build_banner_reply_card,
    build_catalog_post,
    build_correction_confirmation_card,
    build_daily_stats_card,
    build_free_kinship_accepted_card,
    build_free_kinship_cancelled_card,
    build_free_kinship_dissolved_card,
    build_free_kinship_group_pending_card,
    build_free_kinship_proposal_card,
    build_free_kinship_proposer_dm_card,
    build_free_kinship_proposer_result_dm_card,
    build_free_kinship_rejected_card,
    build_milk_egg_hatched_card,
    build_milk_egg_ready_card,
    build_milk_egg_waiting_card,
    build_milk_fortune_card,
    build_milk_kinship_card,
    build_milk_name_image_request,
    build_prediction_card,
    build_silhouette_card,
    build_unified_card,
    choose_card_banner,
)
from .chain_selector import ChainSelector
from .command_parsers import (
    COLLOQUIAL_COMMAND_ALIASES,
    COMMAND_INTENTS,
    COMMAND_LABELS,
    CORRECTION_PATTERN,
    DEFAULT_ANNUAL_BROADCAST_DAY,
    DEFAULT_ANNUAL_BROADCAST_MONTH,
    DEFAULT_ANNUAL_BROADCAST_TIME,
    DISPLAY_LABELS,
    DOUYIN_TOPIC_PATTERN,
    GUESS_ANSWER_LABELS,
    GUESS_ANSWER_PATTERN,
    OTHER_MILKY_REACTIONS,
    OTHER_MILKY_THRESHOLD,
    OTHER_REACTIONS,
    ZERO_ARG_MILK_TEXT_SAMPLES,
    ZERO_ARG_SPEECH_SAMPLES,
    _normalize_command_intent,
    _strip_mention_tokens,
    format_catalog_caption,
    format_chain_caption,
    format_concentration,
    format_daily_stats,
    format_existing_observation,
    format_fortune_collection,
    format_guess_already_settled,
    format_guess_correct,
    format_guess_no_assets,
    format_guess_no_open_round,
    format_guess_prompt,
    format_guess_ranking,
    format_guess_reveal,
    format_guess_wrong,
    format_hunter_ranking,
    format_mention_reply,
    format_milk_family_check,
    format_milk_fortune,
    format_milk_kinship_speech,
    format_milk_name_for_other,
    format_milk_name_grant,
    format_milk_name_speech,
    format_milk_name_welcome,
    format_milk_name_welcome_speech,
    format_prediction,
    format_rarity,
    has_direct_image,
    is_catalog_command,
    is_daily_stats_command,
    is_guess_ranking_command,
    is_guess_reveal_command,
    is_guess_start_command,
    is_hdr_milk_command,
    is_help_command,
    is_help_request,
    is_hunter_ranking_command,
    is_milk_fortune_command,
    is_milk_name_command,
    is_milk_name_grant_for_other_command,
    is_milky_other,
    is_random_milk_command,
    make_milk_name,
    media_response_mode,
    mentioned_user_ids,
    milk_concentration,
    milk_name_options,
    milk_nickname_variants,
    normalize_colloquial_command,
    other_reaction,
    parse_asset_ids,
    parse_chain_weights,
    parse_correction_card_action,
    parse_correction_command,
    parse_custom_milk_name_command,
    parse_daily_report_time,
    parse_douyin_search_keywords,
    parse_douyin_topic_request,
    parse_fortune_collection_command,
    parse_free_kinship_command,
    parse_guess_answer,
    parse_help_section,
    parse_milk_avatar_command,
    parse_milk_brawl_command,
    parse_milk_family_album_command,
    parse_nainiang_speech_command,
    parse_naiwa_speech_command,
    parse_silhouette_command,
    parse_speech_command,
    quote_attribution,
    quote_source_label,
    should_broadcast_annual_report,
    should_reply_media_error,
    suggest_command,
)
from .context import MentionRef, MessageContext, ResourceRef
from .cron import (
    CATALOG_SYNC_BATCH_LIMIT,
    CATALOG_SYNC_MAX_ATTEMPTS,
    CATALOG_SYNC_MAX_CONSECUTIVE_FAILURES,
    DAILY_REPORT_POLL_SECONDS,
    DEFAULT_CATALOG_SYNC_RETRY_SECONDS,
    DEFAULT_DAILY_REPORT_TIME,
    MAX_CATALOG_SYNC_RETRY_SECONDS,
    CronScheduler,
    ShowcaseWork,
    annual_web_url_for_channel,
    build_contest_card_payload,
    build_default_cron_scheduler,
    catalog_document_sync_loop,
    contest_promo_card,
    contest_showcase_pool,
    maybe_random_contest_showcase,
    maybe_random_push,
    send_annual_report_speech,
    send_contest_showcase_to_chat,
)
from .dispatch import (
    AsyncTaskDegraded,
    DeliveryGateway,
    ResponseBundle,
    ResponseCoordinator,
    SpeechDispatcher,
)
from .features import (
    AdminFeature,
    CallbackFeature,
    HelpFeature,
    InitializationFeature,
    SocialImportFeature,
    Workload,
)
from .features.drift_bottle import COMMENT_FIELD, OPEN_BOTTLE_ACTION, DriftBottleFeature
from .help_render import (
    HELP_SECTION_ALIASES,
    _help_navigation,
    build_help_card,
    build_qq_help_buttons,
    format_help_message,
)
from .inference_dispatch import InferenceDispatcher, InferenceTaskDegraded
from .media_pipeline import (
    MAX_IMAGE_BYTES,
    gif_recognition_frame,
    handle_media_message,
    handle_user_added,
    import_social_link,
    initialize_group,
)
from .media_pipeline import (
    send_milk_image as pipeline_send_milk_image,
)
from .media_pipeline import (
    transcode_fallback_image as _transcode_fallback_image,
)
from .mods import ModRegistry, build_default_mod_registry
from .multi_bot import BotDescriptor, MultiBotOrchestrator
from .response import AsyncTask, MessageAction, ResponsePlan
from .router import FeatureRegistry, FeatureRouter
from .runtime import BotRuntime
from .services import BackendServices, SerializedPredictor
from .sticker_search import StickerSearchService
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
_ORCHESTRATORS_BY_SERVICES: dict[int, MultiBotOrchestrator] = {}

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

# 显式保留所有历史 re-export，避免旧测试和外部导入失效。
__all__ = [
    "CARD_ASSET_DIR",
    "CARD_BANNERS",
    "CARD_THEME_COLORS",
    "CATALOG_SYNC_BATCH_LIMIT",
    "CATALOG_SYNC_MAX_ATTEMPTS",
    "CATALOG_SYNC_MAX_CONSECUTIVE_FAILURES",
    "COLD_PERCENT",
    "COLLOQUIAL_COMMAND_ALIASES",
    "COMMAND_INTENTS",
    "COMMAND_LABELS",
    "CORRECTION_PATTERN",
    "DAILY_REPORT_POLL_SECONDS",
    "DEFAULT_ANNUAL_BROADCAST_DAY",
    "DEFAULT_ANNUAL_BROADCAST_MONTH",
    "DEFAULT_ANNUAL_BROADCAST_TIME",
    "DEFAULT_CATALOG_SYNC_RETRY_SECONDS",
    "DEFAULT_DAILY_REPORT_TIME",
    "DEFAULT_DOUYIN_SEARCH_CACHE_SECONDS",
    "DEFAULT_DOUYIN_VIDEO_PUSH_MAX_PER_WINDOW",
    "DEFAULT_DOUYIN_VIDEO_PUSH_PROBABILITY",
    "DEFAULT_DOUYIN_VIDEO_PUSH_WINDOW_SECONDS",
    "DEFAULT_RANDOM_PUSH_COOLDOWN_SECONDS",
    "DEFAULT_RANDOM_PUSH_PROBABILITY",
    "DISPLAY_LABELS",
    "DOUYIN_TOPIC_PATTERN",
    "DRIFT_BOTTLE_BANNERS",
    "FREE_KINSHIP_ACCEPT_ACTION",
    "FREE_KINSHIP_CANCEL_ACTION",
    "FREE_KINSHIP_REJECT_ACTION",
    "GUESS_ANSWER_LABELS",
    "GUESS_ANSWER_PATTERN",
    "HATCH_MILK_EGG_ACTION",
    "HELP_SECTION_ALIASES",
    "MAX_CATALOG_SYNC_RETRY_SECONDS",
    "MAX_IMAGE_BYTES",
    "MILK_EGG_BANNER",
    "MILK_KINSHIP_BANNER",
    "MILK_NAME_PREFIXES",
    "MILK_PLAN_BANNERS",
    "MILK_PLAN_QR_PATH",
    "OTHER_MILKY_REACTIONS",
    "OTHER_MILKY_THRESHOLD",
    "OTHER_REACTIONS",
    "SILHOUETTE_GUESS_FIELD",
    "SILHOUETTE_NEXT_ACTION",
    "SILHOUETTE_REVEAL_ACTION",
    "ZERO_ARG_MILK_TEXT_SAMPLES",
    "ZERO_ARG_SPEECH_SAMPLES",
    "CronScheduler",
    "ShowcaseWork",
    "_correction_buttons",
    "_decode_message_content",
    "_find_file_key",
    "_find_image_key",
    "_handdrawn_card",
    "_help_navigation",
    "_milk_progress_chart",
    "_normalize_command_intent",
    "_raw_parent_id",
    "_strip_mention_tokens",
    "_theme_highlights",
    "_theme_image",
    "_theme_panel",
    "_theme_pill",
    "_theme_text",
    "_theme_token",
    "_transcode_fallback_image",
    "_trim_process_memory",
    "build_banner_reply_card",
    "build_catalog_post",
    "build_correction_confirmation_card",
    "build_daily_stats_card",
    "build_free_kinship_accepted_card",
    "build_free_kinship_cancelled_card",
    "build_free_kinship_dissolved_card",
    "build_free_kinship_group_pending_card",
    "build_free_kinship_proposal_card",
    "build_free_kinship_proposer_dm_card",
    "build_free_kinship_proposer_result_dm_card",
    "build_free_kinship_rejected_card",
    "build_help_card",
    "build_milk_egg_hatched_card",
    "build_milk_egg_ready_card",
    "build_milk_egg_waiting_card",
    "build_milk_fortune_card",
    "build_milk_kinship_card",
    "build_milk_name_image_request",
    "build_prediction_card",
    "build_qq_help_buttons",
    "build_silhouette_card",
    "build_unified_card",
    "choose_card_banner",
    "choose_chat_reply",
    "download_target",
    "format_catalog_caption",
    "format_chain_caption",
    "format_concentration",
    "format_daily_stats",
    "format_existing_observation",
    "format_fortune_collection",
    "format_guess_already_settled",
    "format_guess_correct",
    "format_guess_no_assets",
    "format_guess_no_open_round",
    "format_guess_prompt",
    "format_guess_ranking",
    "format_guess_reveal",
    "format_guess_wrong",
    "format_help_message",
    "format_hunter_ranking",
    "format_mention_reply",
    "format_milk_family_check",
    "format_milk_fortune",
    "format_milk_kinship_speech",
    "format_milk_name_for_other",
    "format_milk_name_grant",
    "format_milk_name_speech",
    "format_milk_name_welcome",
    "format_milk_name_welcome_speech",
    "format_prediction",
    "format_rarity",
    "gif_recognition_frame",
    "has_direct_image",
    "is_catalog_command",
    "is_daily_stats_command",
    "is_guess_ranking_command",
    "is_guess_reveal_command",
    "is_guess_start_command",
    "is_hdr_milk_command",
    "is_help_command",
    "is_help_request",
    "is_hunter_ranking_command",
    "is_milk_fortune_command",
    "is_milk_name_command",
    "is_milk_name_grant_for_other_command",
    "is_milky_other",
    "is_random_milk_command",
    "load_feishu_emoji_ids",
    "main",
    "make_milk_fortune",
    "make_milk_name",
    "media_response_mode",
    "mentioned_user_ids",
    "milk_concentration",
    "milk_name_options",
    "milk_nickname_variants",
    "normalize_colloquial_command",
    "other_reaction",
    "parse_args",
    "parse_asset_ids",
    "parse_chain_weights",
    "parse_correction_card_action",
    "parse_correction_command",
    "parse_custom_milk_name_command",
    "parse_daily_report_time",
    "parse_douyin_search_keywords",
    "parse_douyin_topic_request",
    "parse_fortune_collection_command",
    "parse_free_kinship_command",
    "parse_guess_answer",
    "parse_help_section",
    "parse_milk_avatar_command",
    "parse_milk_brawl_command",
    "parse_milk_family_album_command",
    "parse_nainiang_speech_command",
    "parse_naiwa_speech_command",
    "parse_silhouette_command",
    "parse_speech_command",
    "quote_attribution",
    "quote_source_label",
    "resolve_image_target",
    "run_adapter",
    "run_bot",
    "select_mention_reply",
    "should_broadcast_annual_report",
    "should_reply_media_error",
    "suggest_command",
]


def _trim_process_memory() -> None:
    """触发一次垃圾回收并归还 glibc 空闲堆内存，防止长驻进程 RSS 持续爬升。"""
    gc.collect()
    with suppress(OSError, AttributeError):
        ctypes.CDLL("libc.so.6").malloc_trim(0)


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
        "--chain-weights",
        type=parse_chain_weights,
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
        "--chain-top-k",
        type=int,
        default=int(os.getenv("BOT_CHAIN_TOP_K", "5")),
    )
    parser.add_argument(
        "--chain-min-similarity",
        type=float,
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
        "--xiaohongshu-cookie-file",
        type=Path,
        default=Path(os.environ["XIAOHONGSHU_COOKIE_FILE"])
        if os.getenv("XIAOHONGSHU_COOKIE_FILE")
        else None,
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
                args.milk_model,
                device=args.device,
                threshold=args.threshold,
                guard_threshold=args.doubao_threshold,
            )
            predictor = SerializedPredictor(milk_predictor)
            doubao_detector = SerializedPredictor(milk_predictor.doubao_detector)
        else:
            predictor = SerializedPredictor(
                NailongPredictor(args.model, device=args.device, threshold=args.threshold)
            )
            doubao_detector = (
                SerializedPredictor(
                    DoubaoDetector(
                        args.doubao_model,
                        device=args.device,
                        threshold=args.doubao_threshold,
                    )
                )
                if args.doubao_model
                else None
            )
        store = BotStore(args.state_dir)
        store.export_sticker_quote_document()
        inference_dispatcher = InferenceDispatcher(predictor, doubao_detector)
        inference_dispatcher.start()
        work_scheduler = WorkScheduler(
            {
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
            }
        )
        await work_scheduler.start()
        chain_selector = ChainSelector(
            store,
            weights=getattr(args, "chain_weights", (20, 40, 30)),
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
            predictor,
            store,
            doubao_detector,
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
        multi_bot_orchestrator = MultiBotOrchestrator()
        _ORCHESTRATORS_BY_SERVICES[id(services)] = multi_bot_orchestrator
        for config, adapter in zip(configs, adapters, strict=True):
            multi_bot_orchestrator.register(BotDescriptor.from_adapter_config(config), adapter)
            runtime_args = argparse.Namespace(**vars(args))
            if getattr(args, "bots_config", None):
                # 多实例配置中的文档同步由一个明确的飞书实例负责；
                # 不能把旧全局文档配置无意间复制给所有 QQ/飞书实例。
                runtime_args.catalog_document_id = config.catalog_document_id
                runtime_args.catalog_section_block_id = config.catalog_section_block_id
                # 企业表情 ID 只在对应租户可用，多实例时按机器人单独配置。
                runtime_args.feishu_emoji_ids_file = config.settings.get("emoji_ids_file")
            tasks.append(
                asyncio.create_task(
                    run_adapter(runtime_args, adapter, services),
                    name=f"bot:{config.instance_id}",
                )
            )
        await asyncio.gather(*tasks)
    finally:
        if "services" in locals():
            _ORCHESTRATORS_BY_SERVICES.pop(id(services), None)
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
        if (
            not isinstance(entries, dict)
            or not entries
            or any(
                not name.strip()
                or not isinstance(emoji_id, str)
                or not re.fullmatch(r"[0-9]+", emoji_id)
                for name, emoji_id in entries.items()
            )
        ):
            raise ValueError("Expected a JSON object of names and numeric ID strings")
        return {name.strip(): emoji_id for name, emoji_id in entries.items()}
    except (OSError, ValueError):
        LOGGER.warning("Could not load Feishu enterprise emoji mapping")
        return {}


async def run_adapter(
    args: argparse.Namespace,
    channel: BotAdapter,
    services: BackendServices,
    *,
    mod_registry: ModRegistry | None = None,
    ai_dispatcher: Any = None,
    multi_bot_orchestrator: Any = None,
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
    active_mod_registry = mod_registry if mod_registry is not None else build_default_mod_registry()
    card_action_registry = CardActionRegistry()
    resolved_orchestrator = (
        multi_bot_orchestrator or _ORCHESTRATORS_BY_SERVICES.get(id(services))
    )
    active_ai_dispatcher = (
        ai_dispatcher
        if ai_dispatcher is not None
        else AIModDispatcher(
            qwen_url=os.getenv("NAILONG_QWEN_URL"),
            qwen_token=os.getenv("NAILONG_QWEN_TOKEN"),
            catalog_source=active_mod_registry,
        )
    )

    @lru_cache(maxsize=512)
    def recent_mention_replies(chat_id: str) -> deque[str]:
        # 每个平台实例单独记已发出的台词，群消息锁保证同群按发送顺序更新。
        return deque(maxlen=48)

    @lru_cache(maxsize=512)
    def recent_blind_box_draws(chat_id: str) -> deque[str]:
        # 避免同群连续开盲盒短时间内反复抽到同一位奶家族成员。
        return deque(maxlen=12)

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

    async def _tracked_send(
        chat_id: str, content: dict[str, Any], options: dict[str, Any] | None = None
    ):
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
        if channel.scope.platform == "feishu"
        else {}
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
        card_banner_override: tuple[str, dict[str, str]] | None = None,
        collapsible: bool = True,
    ):
        is_feishu = channel.scope.platform == "feishu"
        if is_feishu:
            if card_banner_override is not None:
                banner_variant, card_banner = card_banner_override
            else:
                banner_variant, card_banner = choose_card_banner()
            card = build_banner_reply_card(
                card,
                mention_open_id=(
                    None if not collapsible else channel.scope.raw("user", message.sender_id)
                ),
                banner_variant=banner_variant,
                collapsible=collapsible,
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

    async def send_milk_egg_dm(
        open_id: str,
        card: dict[str, Any],
        fallback_text: str,
        *,
        banner_variant: str = "milk-egg",
        banner: dict[str, str] | None = None,
    ) -> SendResult:
        """通过私聊直接给用户发送带横幅的奶亲/奶蛋卡片，绝不打扰群聊。"""
        sender = getattr(channel, "send_to_user", None)
        if not callable(sender) or not open_id:
            return SendResult(False, error=SendError("dm_not_supported"))
        is_feishu = channel.scope.platform == "feishu"
        payload: dict[str, Any] = {"fallback_text": fallback_text}
        if is_feishu:
            payload["card"] = build_banner_reply_card(
                card,
                mention_open_id=None,
                banner_variant=banner_variant,
                collapsible=False,
            )
            payload["card_banner"] = banner or MILK_EGG_BANNER
        else:
            payload["card"] = card
        result = await sender(open_id, payload)
        if not result.success:
            LOGGER.warning(
                "Failed to send milk egg DM open_id=%s error=%s",
                open_id,
                result.error,
            )
        return result

    async def fortune_milk_name(message) -> str:
        """直接喊已登记的奶名；首次抽签分配一次，普通抽签不触发换名或额外发图。"""
        assigned = await asyncio.to_thread(store.milk_name_for_user, message.sender_id)
        if assigned is not None:
            return assigned.milk_name
        member = await asyncio.to_thread(store.milk_family_member, message.sender_id)
        display_name = (
            message.sender_name or (member.display_name if member else None) or ""
        ).strip()
        name_known = bool(display_name and display_name not in LEGACY_NAME_FALLBACKS)
        original_name = display_name if name_known else "神秘奶友"
        assigned = await asyncio.to_thread(
            store.assign_milk_name,
            message.sender_id,
            original_name=original_name,
            milk_name=make_milk_name(original_name),
            name_options=await current_milk_name_options(),
            original_name_known=name_known,
            replace_existing=False,
        )
        return assigned.milk_name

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
        chat_id: str,
        text: str,
        *,
        reply_to: str | None = None,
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
                {
                    "audio": {
                        "source": audio.opus,
                        "duration_ms": audio.duration_ms,
                    }
                },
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
        image_bot_open_id = args.milk_image_generator_open_id or milk_image_generator_ids.get(
            message.chat_id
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
        candidates.extend((mention.user_id, mention.name) for mention in message.mentions)
        for user_id, display_name in candidates:
            if (
                user_id
                and display_name
                and display_name.strip() == target_name
                and channel.scope.owns("user", user_id)
            ):
                milk_image_generator_ids[message.chat_id] = channel.scope.raw("user", user_id)
                LOGGER.info(
                    "Milk name image bot remembered instance=%s",
                    channel.scope.instance_id,
                )
                return

    async def enroll_existing_group_members() -> None:
        """启动时把已知活跃群的成员补登记为奶家人。"""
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
        """为 Aily 视觉模型获取可用的飞书原生 CDN 图片地址（仅 v3_ 公开表情资源）。"""

        def _is_aily_fetchable(url: str | None) -> bool:
            if not url:
                return False
            return not (
                sticker_describer and sticker_describer.requires_feishu_cdn and "/img_v3_" in url
            )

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
            source_id for source_id in source_ids if channel.scope.owns("message", source_id)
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

    async def _upload_milk_plan_qr_key() -> str | None:
        uploader = getattr(channel, "upload_card_image", None)
        if not callable(uploader) or not MILK_PLAN_QR_PATH.is_file():
            return None
        return await uploader(
            MILK_PLAN_QR_PATH,
            cache_key="card-qr-milk-plan-v1",
        )

    async def _resolve_milk_plan_label(
        chat_id: str,
        user_id: str,
        fallback: str | None = None,
    ) -> str:
        """优先返回生效中的临时黑称，否则返回奶名/昵称。"""
        curse = await asyncio.to_thread(store.active_milk_nick_curse, chat_id, user_id)
        if curse:
            return curse
        label, _ = await _resolve_user_label(user_id, fallback)
        return label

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

    async def reply_usage(message, *, unknown_command: bool = False) -> None:
        text = format_help_message(
            args.daily_report_time,
            platform=channel.scope.platform,
            allow_proactive=getattr(channel, "allow_proactive", False),
            speech_enabled=services.speech_client is not None,
            mod_registry=active_mod_registry,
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
                message,
                build_help_card(text),
                text,
                in_thread=message.chat_type in {"group", "topic"},
            )
        elif channel.scope.platform == "qq":
            if suggestion:
                command, _, section = suggestion
                buttons: tuple[tuple[tuple[str, str, bool], ...], ...] = (
                    (
                        (command, command, True),
                        (f"查看{section}", f"help {section}", True),
                        ("返回目录", "help", True),
                    ),
                )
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

    def build_help_plan(context: MessageContext) -> ResponsePlan:
        section = parse_help_section(context.text)
        text = format_help_message(
            args.daily_report_time,
            platform=context.platform,
            allow_proactive=getattr(channel, "allow_proactive", False),
            speech_enabled=services.speech_client is not None,
            section=section,
            mod_registry=active_mod_registry,
        )
        if feishu_emoji_ids and section == "识图":
            text += (
                "\n\n奶龙表情 点赞\n"
                "发送「奶龙表情」查看可用列表；把「点赞」换成表情名即可点播。"
            )
        if context.platform == "feishu":
            banner_variant, card_banner = choose_card_banner()
            options: dict[str, Any] = {}
            content: dict[str, Any] = {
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
            await import_social_link(bot_runtime, message, url, announce=False)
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
            if quiet
            else "收到，恢复正常参与。"
        )
        return ResponsePlan(
            messages=(
                MessageAction(
                    content={"text": text},
                    options={"reply_to": context.message_id},
                ),
            ),
            handled=True,
        )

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
                ResourceRef(resource.type, resource.file_key) for resource in message.resources
            ),
            mentions=tuple(
                MentionRef(mention.user_id, mention.name, mention.is_bot)
                for mention in message.mentions
            ),
            metadata={
                "legacy_message": message,
                "feishu_emoji_enabled": bool(feishu_emoji_ids),
                "guess_answers_with_mention": bool(
                    getattr(channel, "guess_answers_with_mention", False)
                ),
            },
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
                context.chat_type == "group"
                and context.content_type == "text"
                and not context.mentions
                and not context.reply_to_message_id
                and not context.resources
                and 1 <= len(text) <= 120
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
            if not await maybe_random_contest_showcase(
                bot_runtime, message, last_contest_showcase=last_contest_showcase
            ) and not await maybe_douyin_video_push(message):
                await maybe_random_push(
                    bot_runtime, message, last_random_push=last_random_push
                )
            return None

        return ResponsePlan(
            tasks=(
                AsyncTask(
                    name="proactive_content",
                    lane="proactive",
                    run=run_proactive,
                ),
            ),
            handled=True,
        )

    async def run_invited_play(message, play: InvitedPlay) -> None:
        # 保留原消息 ID、群和玩家。借现有玩法执行器，不重新投递用户消息或重入群锁。
        command = replace(
            message,
            body_text=play.command,
            content_text=play.command,
            mentions=(),
            resources=(),
            reply_to_message_id=None,
        )
        if play is InvitedPlay.GUESS:
            await start_guess(command, reuse_open=True)
        elif play is InvitedPlay.STICKER:
            context = build_message_context(command)
            sticker_mod = active_mod_registry.get("stickers")
            if sticker_mod is not None:
                plan = await sticker_mod.handle(context, bot_runtime)
                await execute_response_plan(context, plan)
        elif (invited_mod := active_mod_registry.get(play.capability)) is not None:
            context = build_message_context(command)
            plan = await invited_mod.handle(context, bot_runtime)
            await execute_response_plan(context, plan)
        else:
            await reply(message, "这把没开起来，等我缓一下")

    async def build_media_plan(context: MessageContext) -> ResponsePlan:
        if context.metadata.get("ai_dispatched"):
            return ResponsePlan(handled=False)
        await handle_media_message(bot_runtime, context.metadata["legacy_message"])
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
                    message.mentioned_bot
                    and message.chat_type in {"group", "topic"}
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
                    if mention.user_id
                    and mention.name
                    and not mention.is_bot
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
                        "Routed addressed message platform=%s handler=%s text=%r mentions=%r",
                        channel.scope.platform,
                        matched_handler.name if matched_handler else "none",
                        context.text[:80],
                        [(m.name, m.is_bot) for m in context.mentions],
                    )
                plan = await matched_handler.handle(context) if matched_handler else ResponsePlan()
                await execute_response_plan(context, plan)
                # 兜底：被明确 @ 或私聊却意外吞消息未产生任何回复（且无异步任务接管）时，
                # 回一句随机冷暴力。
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

    def _spawn_detached_task(coro, *, name: str) -> asyncio.Task:
        task = asyncio.create_task(coro, name=name)
        detached_tasks.add(task)
        task.add_done_callback(detached_tasks.discard)
        return task

    async def deliver_sticker_search(
        context: MessageContext, asset: AssetRecord, caption: str
    ) -> bool:
        result = await pipeline_send_milk_image(
            bot_runtime,
            context.metadata["legacy_message"],
            asset,
            hdr_probability=0,
            reply_to=True,
            caption=caption,
        )
        return bool(result and result.success)

    sticker_search = StickerSearchService(store, deliver_sticker_search)

    bot_runtime = BotRuntime(
        store=store,
        delivery=delivery,
        channel=channel,
        platform=channel.scope.platform,
        chat_message_locks=chat_message_locks,
        banners={
            **MILK_PLAN_BANNERS,
            "milk_kinship": MILK_KINSHIP_BANNER,
            "milk_egg": MILK_EGG_BANNER,
        },
        resolve_user_label=_resolve_user_label,
        resolve_milk_plan_label=_resolve_milk_plan_label,
        upload_feishu_card_image=_upload_feishu_card_image,
        timezone=LOCAL_TIMEZONE,
        ai_dispatcher=active_ai_dispatcher,
        multi_bot_orchestrator=resolved_orchestrator,
        services=services,
        responses=responses,
        speech_dispatcher=speech_dispatcher,
        work_scheduler=services.work_scheduler,
        sticker_search=sticker_search,
        meme_knowledge=meme_knowledge,
        sticker_describer=sticker_describer,
        args=args,
        asset_dir=CARD_ASSET_DIR,
        reply=reply,
        reply_card=reply_card,
        reply_image=reply_image,
        send_text_with_optional_speech=responses.send_text_with_optional_speech,
        resolve_target_image=partial(resolve_image_target, channel),
        resolve_analysis_image_url=resolve_analysis_image_url,
        extra_helpers={
            "spawn_detached_task": _spawn_detached_task,
            "describe_historical_sticker_asset": describe_historical_sticker_asset,
            "describe_sticker_asset": describe_sticker_asset,
            "inference_dispatcher": inference_dispatcher,
            "doubao_detector": doubao_detector,
            "gif_recognition_frame": gif_recognition_frame,
            "download_target": getattr(channel, "download_target", None),
            "speech_error_type": SpeechError,
            "upload_milk_plan_qr_key": _upload_milk_plan_qr_key,
            "choose_card_banner": choose_card_banner,
            "build_banner_reply_card": build_banner_reply_card,
            "build_daily_stats_card": build_daily_stats_card,
            "build_milk_fortune_card": build_milk_fortune_card,
            "build_milk_egg_ready_card": build_milk_egg_ready_card,
            "build_milk_kinship_card": build_milk_kinship_card,
            "build_prediction_card": build_prediction_card,
            "build_help_card": build_help_card,
            "handdrawn_card": _handdrawn_card,
            "theme_highlights": _theme_highlights,
            "theme_panel": _theme_panel,
            "format_daily_stats": format_daily_stats,
            "format_prediction": format_prediction,
            "format_concentration": format_concentration,
            "format_mention_reply": format_mention_reply,
            "format_milk_name_welcome": format_milk_name_welcome,
            "format_milk_name_welcome_speech": format_milk_name_welcome_speech,
            "format_milk_kinship_speech": format_milk_kinship_speech,
            "milk_concentration": milk_concentration,
            "make_milk_name": make_milk_name,
            "quote_attribution": quote_attribution,
            "send_milk_egg_dm": send_milk_egg_dm,
            "fetch_avatar_bytes": _fetch_avatar_bytes,
            "recent_blind_box_draws": recent_blind_box_draws,
            "recent_mention_replies": recent_mention_replies,
            "mentioned_user_ids": mentioned_user_ids,
            "milk_kinship_banner": MILK_KINSHIP_BANNER,
            "milk_egg_banner": MILK_EGG_BANNER,
            "send_milk_name_speech": send_milk_name_speech,
            "reply_with_speech": reply_with_speech,
            "request_milk_name_image": request_milk_name_image,
            "family_member_ids": family_member_ids,
            "current_milk_name_options": current_milk_name_options,
            "fortune_milk_name": fortune_milk_name,
            "feishu_emoji_ids": feishu_emoji_ids,
            "feishu_emoji_lookup": feishu_emoji_lookup,
            "cached_douyin_videos": cached_douyin_videos,
            "choose_douyin_video": choose_douyin_video,
            "is_asset_allowed_for_channel": is_asset_allowed_for_channel,
            "guess_lock": guess_lock,
            "chain_lock": chain_lock,
            "social_import_lock": social_import_lock,
            "reply_catalog": reply_catalog,
            "start_guess": start_guess,
            "settle_guess": settle_guess,
            "contact_resolver": contact_resolver,
            "active_mod_registry": active_mod_registry,
            "get_feature_router": lambda: feature_router,
            "build_message_context": build_message_context,
            "execute_response_plan": execute_response_plan,
            "suggest_command": suggest_command,
            "reply_usage": reply_usage,
            "run_invited_play": run_invited_play,
            "last_contest_showcase": last_contest_showcase,
            "last_random_push": last_random_push,
            "catalog_document": catalog_document,
            "catalog_sync_lock": catalog_sync_lock,
            "catalog_sync_event": catalog_sync_event,
        },
    )
    bot_runtime.send_milk_image = partial(pipeline_send_milk_image, bot_runtime)
    bot_runtime.extra_helpers.update(
        {
            "build_contest_card_payload": partial(build_contest_card_payload, bot_runtime),
            "contest_showcase_pool": partial(contest_showcase_pool, bot_runtime),
            "contest_promo_card": partial(contest_promo_card, bot_runtime),
            "send_contest_showcase_to_chat": partial(send_contest_showcase_to_chat, bot_runtime),
            "send_annual_report_speech": partial(send_annual_report_speech, bot_runtime),
            "annual_web_url_for_channel": partial(annual_web_url_for_channel, bot_runtime),
        }
    )

    silhouette_mod = active_mod_registry.get("silhouette_guess")
    if silhouette_mod is not None and hasattr(silhouette_mod, "bind_store"):
        silhouette_mod.bind_store(store)
    active_mod_registry.register_card_actions(card_action_registry, bot_runtime)

    feature_router = FeatureRouter(
        FeatureRegistry(
            (
                HelpFeature(build_help_plan),
                InitializationFeature(partial(initialize_group, bot_runtime)),
                drift_bottle,
                *active_mod_registry.to_feature_handlers(bot_runtime),
                SocialImportFeature(find_social_link, build_social_plan),
                AdminFeature(build_admin_plan),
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
            )
        )
    )

    async def handle_card_action(event: CardAction) -> None:
        if SILHOUETTE_GUESS_FIELD in event.form_value:
            if silhouette_mod is not None and hasattr(silhouette_mod, "handle_submit_card"):
                async with chat_message_locks.setdefault(event.chat_id, asyncio.Lock()):
                    await silhouette_mod.handle_submit_card(event, bot_runtime)
            return
        if COMMENT_FIELD in event.form_value:
            async with chat_message_locks.setdefault(event.chat_id, asyncio.Lock()):
                await drift_bottle.comment_on_bottle(event)
            return
        if not isinstance(event.value, dict):
            return
        if await card_action_registry.dispatch(event, bot_runtime):
            return
        if event.value.get("action") == OPEN_BOTTLE_ACTION:
            async with chat_message_locks.setdefault(event.chat_id, asyncio.Lock()):
                await drift_bottle.open_bottle(event)
            return
        mention_open_id = event.value.get("_mention_open_id")
        if not isinstance(mention_open_id, str) or not mention_open_id:
            mention_open_id = None
        banner_variant, card_banner = choose_card_banner(event.value.get("_banner_variant"))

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
                mod_registry=active_mod_registry,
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

    event_router = FeatureRouter(
        FeatureRegistry(
            (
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
                    lambda context: build_event_plan(
                        context, partial(handle_user_added, bot_runtime)
                    ),
                ),
            )
        )
    )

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

    cron_scheduler = build_default_cron_scheduler(
        bot_runtime,
        poll_interval_seconds=DAILY_REPORT_POLL_SECONDS,
        catalog_document=catalog_document,
        include_milk_egg_dms=channel.scope.platform == "feishu",
        include_catalog_sync=False,
    )
    bot_runtime.extra_helpers["cron_scheduler"] = cron_scheduler
    cron_scheduler.start()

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
        asyncio.create_task(
            catalog_document_sync_loop(
                bot_runtime,
                catalog_document=catalog_document,
                catalog_sync_event=catalog_sync_event,
                catalog_sync_lock=catalog_sync_lock,
            )
        )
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
        await cron_scheduler.stop()
        tasks = [*detached_tasks]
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
