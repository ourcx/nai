"""统一周期任务调度器（CronScheduler）与定时/主动推送作业实现。"""

from __future__ import annotations

import asyncio
import ctypes
import gc
import logging
import os
import re
import secrets
import time as time_module
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any, Literal

from ..adapters.base import ErrorCode
from ..domain.annual_report import (
    build_annual_web_url,
    build_group_annual_card,
    build_group_annual_speech_line,
    format_group_report_text,
)
from ..domain.contest import (
    CONTEST_TRACKS,
    OFFICIAL_SAMPLE_WORKS,
    TRACK_BY_KEY,
    ContestDocumentWork,
    build_promo_card,
    build_work_showcase_card,
    get_contest_phase,
)
from ..domain.holiday_greetings import due_holiday_greetings
from ..domain.milk_family import build_sticker_dub_line
from ..imaging.annual_report_poster import render_group_annual_poster
from ..imaging.image_fingerprint import (
    find_duplicate,
    try_content_hash,
    try_file_content_hash,
)
from ..imaging.milk_text import pick_random_meme_caption, render_milk_meme
from ..persistence.storage import ContestEntryRecord, DailyStats
from .dispatch import AsyncTaskDegraded
from .media_pipeline import gif_recognition_frame, send_milk_image
from .runtime import DEFAULT_TIMEZONE, BotRuntime

LOGGER = logging.getLogger(__name__)

ShowcaseWork = ContestEntryRecord | tuple[str, ContestDocumentWork]

DAILY_REPORT_POLL_SECONDS = 60
DEFAULT_DAILY_REPORT_TIME = time(hour=23, minute=55)
DEFAULT_CATALOG_SYNC_RETRY_SECONDS = 60
MAX_CATALOG_SYNC_RETRY_SECONDS = 60 * 60
CATALOG_SYNC_BATCH_LIMIT = 20
CATALOG_SYNC_MAX_ATTEMPTS = 12
CATALOG_SYNC_MAX_CONSECUTIVE_FAILURES = 3

DEFAULT_ANNUAL_BROADCAST_MONTH = 12
DEFAULT_ANNUAL_BROADCAST_DAY = 30
DEFAULT_ANNUAL_BROADCAST_TIME = time(10, 30)


def _trim_process_memory() -> None:
    """触发一次垃圾回收并归还 glibc 空闲堆内存，防止长驻进程 RSS 持续爬升。"""
    gc.collect()
    with suppress(OSError, AttributeError):
        ctypes.CDLL("libc.so.6").malloc_trim(0)


def _default_format_daily_stats(stats: DailyStats) -> str:
    return (
        f"今日含奶量：{stats.milk_percent}%\n"
        f"奶龙 {stats.nailong} · 奶蛙 {stats.naiwa} · 其他 {stats.other}\n"
        f"今日共识别 {stats.total} 张图片/表情，新收录奶龙 {stats.new_nailong} 张。"
    )


def _default_quote_attribution(*, source: str, speaker: str) -> str | None:
    if source == "cnmeme-remix":
        return None
    label = {
        "naiva-abstract": "语录档案",
        "public-abstract": "公开语料蒸馏",
        "gengwiki": "梗Wiki",
        "cnmeme-remix": "梗大全二创",
    }.get(source, "语录档案")
    return f"{speaker} · {label}"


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
        with suppress(ValueError):
            trigger_time = datetime.strptime(time_override, "%H:%M").time()
    return now.time() >= trigger_time


@dataclass
class CronJob:
    """声明式周期任务定义。"""

    name: str
    interval_seconds: float
    run: Callable[[datetime], Awaitable[None]]
    enabled: bool = True
    run_immediately: bool = False
    initial_delay_seconds: float = 0.0


@dataclass
class _JobRuntimeState:
    runs: int = 0
    failures: int = 0
    last_run_at: datetime | None = None
    last_error: str | None = None
    running: bool = False


class CronScheduler:
    """统一的周期任务调度器：按 job 隔离异常，支持观测快照与单次触发。"""

    def __init__(
        self,
        *,
        now_fn: Callable[[], datetime] | None = None,
        timezone: tzinfo = DEFAULT_TIMEZONE,
    ) -> None:
        self._timezone = timezone
        self._now_fn = now_fn or (lambda: datetime.now(self._timezone))
        self._jobs: dict[str, CronJob] = {}
        self._states: dict[str, _JobRuntimeState] = {}
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._stop_event: asyncio.Event | None = None

    def register(self, job: CronJob) -> CronJob:
        """注册周期任务；不允许重名或非正间隔。"""
        if not job.name or not job.name.strip():
            raise ValueError("CronJob name must be non-empty")
        if job.interval_seconds <= 0:
            raise ValueError(f"CronJob interval_seconds must be > 0, got {job.interval_seconds}")
        if job.initial_delay_seconds < 0:
            raise ValueError(
                f"CronJob initial_delay_seconds must be >= 0, got {job.initial_delay_seconds}"
            )
        if job.name in self._jobs:
            raise ValueError(f"Duplicate cron job name: {job.name}")
        self._jobs[job.name] = job
        self._states[job.name] = _JobRuntimeState()
        return job

    def jobs(self) -> tuple[CronJob, ...]:
        """按注册顺序返回所有任务定义。"""
        return tuple(self._jobs.values())

    def start(self) -> list[asyncio.Task[Any]]:
        """启动所有已启用且尚未运行的周期任务。"""
        if self._stop_event is None or self._stop_event.is_set():
            self._stop_event = asyncio.Event()
        started: list[asyncio.Task[Any]] = []
        for job in self._jobs.values():
            if not job.enabled:
                continue
            existing = self._tasks.get(job.name)
            if existing is not None and not existing.done():
                started.append(existing)
                continue
            task = asyncio.create_task(
                self._job_loop(job),
                name=f"cron:{job.name}",
            )
            self._tasks[job.name] = task
            started.append(task)
        return started

    async def stop(self) -> None:
        """优雅停止所有周期任务并等待协程退出。"""
        if self._stop_event is not None:
            self._stop_event.set()
        tasks = list(self._tasks.values())
        for task in tasks:
            if not task.done():
                task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()
        for state in self._states.values():
            state.running = False

    async def run_once(self, name: str, now: datetime | None = None) -> bool:
        """立即执行指定任务一次（带异常隔离）；返回是否成功。"""
        if name not in self._jobs:
            raise KeyError(f"Unknown cron job: {name}")
        job = self._jobs[name]
        return await self._execute_job(job, now or self._now_fn())

    def snapshot(self) -> dict[str, dict[str, Any]]:
        """返回每个任务的运行统计与最近状态快照。"""
        return {
            name: {
                "enabled": job.enabled,
                "interval_seconds": job.interval_seconds,
                "runs": self._states[name].runs,
                "failures": self._states[name].failures,
                "last_run_at": (
                    self._states[name].last_run_at.isoformat()
                    if self._states[name].last_run_at is not None
                    else None
                ),
                "last_error": self._states[name].last_error,
                "running": self._states[name].running,
            }
            for name, job in self._jobs.items()
        }

    async def _sleep_or_stop(self, seconds: float) -> bool:
        """等待指定秒数；若期间触发 stop 则返回 True。"""
        if seconds <= 0:
            return bool(self._stop_event and self._stop_event.is_set())
        if self._stop_event is None:
            await asyncio.sleep(seconds)
            return False
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
            return True
        except TimeoutError:
            return False

    async def _execute_job(self, job: CronJob, now: datetime) -> bool:
        state = self._states[job.name]
        state.running = True
        state.runs += 1
        state.last_run_at = now
        try:
            await job.run(now)
            state.last_error = None
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            state.failures += 1
            state.last_error = f"{type(exc).__name__}: {exc}"
            LOGGER.exception("Cron job failed name=%s", job.name)
            return False
        finally:
            state.running = False

    async def _job_loop(self, job: CronJob) -> None:
        if job.initial_delay_seconds > 0 and await self._sleep_or_stop(
            job.initial_delay_seconds
        ):
            return
        if job.run_immediately:
            await self._execute_job(job, self._now_fn())
        while not (self._stop_event and self._stop_event.is_set()):
            if await self._sleep_or_stop(job.interval_seconds):
                return
            await self._execute_job(job, self._now_fn())


# ---------------------------------------------------------------------------
# 1. 每日含奶量播报
# ---------------------------------------------------------------------------


async def send_pending_daily_reports_for_day(
    runtime: BotRuntime,
    report_day: str,
) -> bool:
    """向指定日期尚未发送含奶量播报的活跃群补发播报卡片。"""
    # QQ 群已取消定时含奶量播报，避免借用户 5 分钟被动窗口突袭发送或每分钟报错轮询。
    if runtime.platform == "qq":
        return True
    targets = await runtime.run_blocking(
        runtime.store.pending_daily_report_targets,
        report_day,
    )
    if targets:
        LOGGER.info(
            "Daily report pending report_day=%s targets=%d",
            report_day,
            len(targets),
        )
    choose_card_banner = runtime.helper("choose_card_banner")
    build_banner_reply_card = runtime.helper("build_banner_reply_card")
    build_daily_stats_card = runtime.helper("build_daily_stats_card")
    format_daily_stats = runtime.helper("format_daily_stats") or _default_format_daily_stats

    all_sent = True
    for target in targets:
        if not runtime.channel.scope.owns("chat", target.chat_id):
            continue
        try:
            stats = await runtime.run_blocking(
                runtime.store.daily_stats,
                target.chat_id,
                day=target.report_day,
            )
            fallback_text = f"每日含奶量播报\n{format_daily_stats(stats)}"
            if choose_card_banner and build_banner_reply_card and build_daily_stats_card:
                banner_variant, card_banner = choose_card_banner()
                payload: dict[str, Any] = {
                    "card": build_banner_reply_card(
                        build_daily_stats_card(
                            stats,
                            title="每日含奶量播报",
                        ),
                        mention_open_id=None,
                        banner_variant=banner_variant,
                    ),
                    "card_banner": card_banner,
                    "fallback_text": fallback_text,
                }
            else:
                payload = {"text": fallback_text}
            result = await runtime.send_message(target.chat_id, payload)
            if (
                "card" in payload
                and not result.success
                and not (
                    result.error
                    and result.error.code in {ErrorCode.TARGET_REVOKED, ErrorCode.SEND_TIMEOUT}
                )
            ):
                LOGGER.warning(
                    "Daily report card failed; falling back to plain text "
                    "chat_hash=%s error=%s",
                    runtime.store.identity_hash(target.chat_id),
                    result.error,
                )
                result = await runtime.send_message(
                    target.chat_id,
                    {"text": fallback_text},
                )
            if not result.success:
                all_sent = False
                if result.error and result.error.code == ErrorCode.TARGET_REVOKED:
                    # 机器人已被踢出该群，标记失效，不再反复尝试刷错误日志。
                    await runtime.run_blocking(runtime.store.deactivate_chat, target.chat_id)
                    LOGGER.warning(
                        "Deactivated revoked chat chat_hash=%s",
                        runtime.store.identity_hash(target.chat_id),
                    )
                    continue
                LOGGER.error(
                    "Failed to send daily report chat_hash=%s error=%s",
                    runtime.store.identity_hash(target.chat_id),
                    result.error,
                )
                continue
            await runtime.run_blocking(
                runtime.store.mark_daily_report_sent,
                chat_id=target.chat_id,
                report_day=target.report_day,
                response_message_id=result.message_id,
            )
            LOGGER.info(
                "Sent daily report chat_hash=%s report_day=%s",
                runtime.store.identity_hash(target.chat_id),
                target.report_day,
            )
        except Exception:
            all_sent = False
            LOGGER.exception(
                "Daily report failed chat_hash=%s report_day=%s",
                runtime.store.identity_hash(target.chat_id),
                target.report_day,
            )
    return all_sent


async def send_pending_daily_reports(
    runtime: BotRuntime,
    now: datetime | str,
) -> bool:
    """按当前时间或指定日期字符串补发每日含奶量播报。"""
    if isinstance(now, str):
        return await send_pending_daily_reports_for_day(runtime, now)
    daily_report_time = getattr(runtime.args, "daily_report_time", DEFAULT_DAILY_REPORT_TIME)
    tz = now.tzinfo or runtime.timezone
    report_at = datetime.combine(now.date(), daily_report_time, tzinfo=tz)
    report_days = [(now.date() - timedelta(days=1)).isoformat()]
    if now >= report_at:
        report_days.append(now.date().isoformat())
    all_sent = True
    for report_day in report_days:
        try:
            ok = await send_pending_daily_reports_for_day(runtime, report_day)
            all_sent = all_sent and ok
        except Exception:
            all_sent = False
            LOGGER.exception("Daily report polling failed report_day=%s", report_day)
    return all_sent


# ---------------------------------------------------------------------------
# 2. 节日祝福播报
# ---------------------------------------------------------------------------


async def send_pending_holiday_greetings(runtime: BotRuntime, now: datetime) -> None:
    """节日到达发送窗口时，向所有开启主动互动的飞书活跃群发送一次纯文字祝福。"""
    if runtime.platform == "qq":
        return
    due_list = due_holiday_greetings(now)
    if not due_list:
        return
    for greeting in due_list:
        targets = await runtime.run_blocking(
            runtime.store.pending_holiday_greeting_targets,
            greeting.key,
        )
        targets = [chat_id for chat_id in targets if runtime.channel.scope.owns("chat", chat_id)]
        for chat_id in targets:
            try:
                res = await runtime.send_message(chat_id, {"text": greeting.text}, None)
            except Exception:
                LOGGER.warning(
                    "Holiday greeting delivery failed key=%s",
                    greeting.key,
                    exc_info=True,
                )
                continue
            if res.success:
                await runtime.run_blocking(
                    runtime.store.mark_holiday_greeting_sent,
                    chat_id,
                    greeting.key,
                )
            elif res.error and res.error.code == ErrorCode.TARGET_REVOKED:
                await runtime.run_blocking(runtime.store.deactivate_chat, chat_id)
            await asyncio.sleep(0.2)


# ---------------------------------------------------------------------------
# 3. 奶蛙大赛推广与作品展播
# ---------------------------------------------------------------------------


def build_contest_card_payload(
    runtime: BotRuntime,
    card: dict[str, Any],
    plain: str,
    *,
    mention_open_id: str | None = None,
) -> dict[str, Any]:
    """构造大赛专属的奶龙横幅卡片（正文直接展开，不折叠）；非飞书回退纯文本。"""
    if runtime.platform != "feishu":
        return {"text": plain}
    choose_card_banner = runtime.helper("choose_card_banner")
    build_banner_reply_card = runtime.helper("build_banner_reply_card")
    if not choose_card_banner or not build_banner_reply_card:
        return {"card": card, "fallback_text": plain}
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


async def contest_submission_counts(runtime: BotRuntime) -> dict[str, int] | None:
    count_submissions = getattr(runtime.channel, "count_contest_submissions", None)
    if runtime.platform != "feishu" or count_submissions is None:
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
    runtime: BotRuntime,
    today: date,
    *,
    mention_all: bool = False,
    entry_count: int | None = None,
) -> tuple[dict[str, Any], str]:
    if get_contest_phase(today).key != "submission":
        return build_promo_card(today, mention_all=mention_all)
    if runtime.platform == "feishu":
        counts = await contest_submission_counts(runtime)
        return build_promo_card(
            today,
            entry_count=None,
            submission_count=sum(counts.values()) if counts is not None else None,
            mention_all=mention_all,
        )
    if entry_count is None:
        counts = await runtime.run_blocking(runtime.store.contest_track_counts)
        entry_count = sum(counts.values())
    return build_promo_card(today, entry_count=entry_count, mention_all=mention_all)


async def contest_showcase_pool(
    runtime: BotRuntime,
    track_key: str | None = None,
) -> tuple[
    list[ContestEntryRecord],
    list[tuple[str, ContestDocumentWork]],
    dict[str, int] | None,
]:
    registrations = await runtime.run_blocking(
        runtime.store.list_contest_entries,
        track_key=track_key,
        limit=-1,
    )
    read_submissions = getattr(runtime.channel, "list_contest_submissions", None)
    if runtime.platform != "feishu" or read_submissions is None:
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
                author_hash = runtime.store.identity_hash(
                    runtime.channel.scope.key("user", work.author_open_id),
                )
                if (track.key, title, author_hash) in registered_authors:
                    continue
            if work.author_name and (track.key, title, work.author_name) in registered_names:
                continue
            documents.append((track.key, work))
    return registrations, documents, counts


async def pick_contest_showcase(
    runtime: BotRuntime,
    track_key: str | None,
    rotation_day: date | None = None,
) -> ShowcaseWork | None:
    registrations, documents, _ = await contest_showcase_pool(runtime, track_key)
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
    runtime: BotRuntime,
    chat_id: str,
    track_key: str,
    work: ContestDocumentWork,
    options: dict[str, Any] | None,
    mention_open_id: str | None,
) -> bool:
    author = work.author_name
    if not author and work.author_open_id:
        author = await runtime.channel.resolve(
            runtime.channel.scope.key("user", work.author_open_id),
            fallback="参赛奶友",
        )
    image_keys = ()
    prepare_images = getattr(runtime.channel, "contest_image_keys", None)
    if prepare_images is not None and work.image_tokens:
        try:
            image_keys = await asyncio.wait_for(
                prepare_images(work.document_id, work.anchor, work.image_tokens),
                timeout=21,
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
    payload = build_contest_card_payload(runtime, card, plain, mention_open_id=mention_open_id)
    return (await runtime.send_message(chat_id, payload, options)).success


async def send_contest_showcase_to_chat(
    runtime: BotRuntime,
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
    chosen = entry or await pick_contest_showcase(runtime, track_key, rotation_day)
    if isinstance(chosen, tuple):
        track, work = chosen
        return await send_contest_document_work(
            runtime,
            chat_id,
            track,
            work,
            options,
            mention_open_id,
        )

    is_asset_allowed = runtime.helper("is_asset_allowed_for_channel")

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
            runtime,
            card,
            plain,
            mention_open_id=mention_open_id,
        )
        res = await runtime.send_message(chat_id, payload, options)
        if not res.success:
            return False
        if chosen.asset_id is not None:
            asset = await runtime.run_blocking(runtime.store.get_asset, chosen.asset_id)
            if (
                asset is not None
                and asset.path.exists()
                and (is_asset_allowed is None or await is_asset_allowed(asset))
            ):
                await runtime.send_message(
                    chat_id,
                    {"image": {"source": asset.path}},
                    options,
                )
        return True

    if not allow_sample:
        return False
    pool = [
        s for s in OFFICIAL_SAMPLE_WORKS if not track_key or s.track_key == track_key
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
        runtime,
        card,
        plain,
        mention_open_id=mention_open_id,
    )
    res = await runtime.send_message(chat_id, payload, options)
    return res.success


async def send_pending_contest_broadcasts(runtime: BotRuntime, now: datetime) -> None:
    """活动期间定时向活跃群发送大赛推广（11:30）与优质作品冠名展播（16:30）。"""
    if runtime.platform == "qq":
        return
    today = now.date()
    phase = get_contest_phase(today)
    if not phase.active:
        return
    day_str = today.isoformat()

    # 11:30 每日活动倒计时 / 推广播报
    if now.time() >= time(11, 30):
        promo_key = f"contest-promo:{day_str}"
        targets = await runtime.run_blocking(
            runtime.store.pending_contest_broadcast_targets,
            promo_key,
        )
        targets = [chat_id for chat_id in targets if runtime.channel.scope.owns("chat", chat_id)]
        if targets:
            card, plain = await contest_promo_card(runtime, today)
            payload = build_contest_card_payload(runtime, card, plain)
            for chat_id in targets:
                try:
                    res = await runtime.send_message(chat_id, payload)
                except Exception:
                    LOGGER.warning("Contest promotion delivery failed", exc_info=True)
                    continue
                if res.success:
                    await runtime.run_blocking(
                        runtime.store.mark_contest_broadcast_sent,
                        chat_id,
                        promo_key,
                    )
                elif res.error and res.error.code == ErrorCode.TARGET_REVOKED:
                    await runtime.run_blocking(runtime.store.deactivate_chat, chat_id)

    # 16:30 每日优质作品冠名展播
    if now.time() >= time(16, 30):
        show_key = f"contest-showcase:{day_str}"
        targets = await runtime.run_blocking(
            runtime.store.pending_contest_broadcast_targets,
            show_key,
        )
        targets = [chat_id for chat_id in targets if runtime.channel.scope.owns("chat", chat_id)]
        if not targets:
            return
        chosen = await pick_contest_showcase(runtime, None, today)
        allow_sample = phase.key == "preheat" or runtime.platform != "feishu"
        if chosen is None and not allow_sample:
            return
        for chat_id in targets:
            try:
                sent_ok = await send_contest_showcase_to_chat(
                    runtime,
                    chat_id,
                    entry=chosen,
                    banner_reason="每日优质作品冠名播放",
                    allow_sample=allow_sample,
                )
            except Exception:
                LOGGER.warning("Contest showcase delivery failed", exc_info=True)
                continue
            if sent_ok:
                await runtime.run_blocking(
                    runtime.store.mark_contest_broadcast_sent,
                    chat_id,
                    show_key,
                )


async def maybe_random_contest_showcase(
    runtime: BotRuntime,
    message: Any,
    *,
    last_contest_showcase: dict[str, float] | None = None,
) -> bool:
    """活动期间群聊按低概率+4小时冷却随机触发优质作品冠名展播或大赛安利。"""
    if runtime.platform == "qq":
        return False
    if message.chat_type not in {"group", "topic"}:
        return False
    if not await runtime.run_blocking(runtime.store.proactive_enabled, message.chat_id):
        return False
    today = runtime.now().date()
    if not get_contest_phase(today).active:
        return False
    cooldown_map = (
        last_contest_showcase
        if last_contest_showcase is not None
        else runtime.helper("last_contest_showcase")
    )
    if cooldown_map is None:
        cooldown_map = {}
    now_mono = time_module.monotonic()
    last = cooldown_map.get(message.chat_id)
    if last is not None and now_mono - last < 4 * 3600:
        return False
    # 约 2% 概率触发，保持轻量不刷屏
    if secrets.randbelow(100) >= 2:
        return False
    cooldown_map[message.chat_id] = now_mono
    chosen = await pick_contest_showcase(runtime, None)
    if chosen is not None or secrets.randbelow(2) == 0:
        return await send_contest_showcase_to_chat(
            runtime,
            message.chat_id,
            entry=chosen,
            banner_reason="随机掉落 · 优质作品冠名展播",
        )
    card, plain = await contest_promo_card(runtime, today, entry_count=0)
    payload = build_contest_card_payload(runtime, card, plain)
    res = await runtime.send_message(message.chat_id, payload)
    return res.success


# ---------------------------------------------------------------------------
# 4. 年度报告播报与 TTS 语音彩蛋
# ---------------------------------------------------------------------------


def annual_web_url_for_channel(
    runtime: BotRuntime,
    *,
    year: int,
    scope: Literal["personal", "group"],
    chat_hash: str | None = None,
    user_hash: str | None = None,
) -> str | None:
    """QQ 群外网无法访问开发机内网 IP；仅在配置了公网域名时才附带 H5 链接。"""
    if runtime.platform == "qq":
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


async def send_annual_report_speech(
    runtime: BotRuntime,
    chat_id: str,
    voice: str,
    spoken_text: str,
    *,
    reply_to: str | None = None,
    user_id: str = "",
) -> None:
    """年度报告 TTS 语音彩蛋；失败、繁忙、超时或熔断时静默降级，不影响海报卡片。"""
    speech_dispatcher = runtime.speech_dispatcher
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
        result = await runtime.send_message(
            chat_id,
            {
                "audio": {
                    "source": audio.wav if runtime.platform == "qq" else audio.opus,
                    "duration_ms": audio.duration_ms,
                }
            },
            options,
        )
        if not result.success:
            LOGGER.warning(
                "Annual report speech send failed instance=%s",
                runtime.channel.scope.instance_id,
            )
    except AsyncTaskDegraded:
        LOGGER.info(
            "Annual report speech degraded instance=%s",
            runtime.channel.scope.instance_id,
        )
    except Exception:
        LOGGER.warning(
            "Annual report speech generation failed instance=%s",
            runtime.channel.scope.instance_id,
            exc_info=True,
        )


async def send_pending_annual_broadcasts(runtime: BotRuntime, now: datetime) -> None:
    """每年 12 月 30 日定时向活跃且允许主动互动的群推送群年度报告 + TTS 语音彩蛋。"""
    if not should_broadcast_annual_report(now):
        return
    year = now.year
    broadcast_key = f"annual-report:{year}:{now.month:02d}-{now.day:02d}"
    targets = await runtime.run_blocking(
        runtime.store.pending_contest_broadcast_targets,
        broadcast_key,
    )
    targets = [chat_id for chat_id in targets if runtime.channel.scope.owns("chat", chat_id)]
    if not targets:
        return
    today_tag = now.strftime("%Y%m%d")
    for chat_id in targets:
        try:
            report = await runtime.run_blocking(
                runtime.store.group_annual_report,
                year=year,
                chat_id=chat_id,
            )
            web_url = annual_web_url_for_channel(
                runtime,
                year=year,
                scope="group",
                chat_hash=report.chat_hash,
            )
            fallback_text = format_group_report_text(report, web_url=web_url)
            poster_bytes = await runtime.run_blocking(
                render_group_annual_poster,
                report,
                assets_dir=runtime.store.assets_dir,
            )
            if runtime.platform == "feishu":
                card = build_group_annual_card(report, web_url=web_url)
                res = await runtime.send_message(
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
                res = await runtime.send_message(
                    chat_id,
                    {"image": {"source": poster_bytes}},
                )
                if res.success:
                    await runtime.send_message(chat_id, {"text": fallback_text})
        except Exception:
            LOGGER.warning(
                "Annual report broadcast failed instance=%s",
                runtime.channel.scope.instance_id,
                exc_info=True,
            )
            continue
        if res.success:
            await runtime.run_blocking(
                runtime.store.mark_contest_broadcast_sent,
                chat_id,
                broadcast_key,
            )
            voice, spoken_text = build_group_annual_speech_line(report)
            await send_annual_report_speech(
                runtime,
                chat_id,
                voice,
                spoken_text,
            )
        elif res.error and res.error.code == ErrorCode.TARGET_REVOKED:
            await runtime.run_blocking(runtime.store.deactivate_chat, chat_id)


# ---------------------------------------------------------------------------
# 5. 神秘奶蛋私聊巡检
# ---------------------------------------------------------------------------


async def send_pending_milk_egg_dms(runtime: BotRuntime, now: datetime) -> None:
    """巡检满 24 小时的 1v1 奶亲并私聊发送神秘奶蛋卡片，绝不打扰群聊。"""
    if runtime.platform != "feishu":
        return
    build_milk_egg_ready_card = runtime.helper("build_milk_egg_ready_card")
    send_milk_egg_dm = runtime.helper("send_milk_egg_dm")
    if not build_milk_egg_ready_card or not send_milk_egg_dm:
        return
    await runtime.run_blocking(runtime.store.spawn_due_milk_eggs, now=now)
    pending_eggs = await runtime.run_blocking(runtime.store.pending_dm_milk_eggs)
    for egg in pending_eggs:
        card = build_milk_egg_ready_card(
            egg_id=egg.id,
            parent_a_name=egg.parent_a_name,
            parent_b_name=egg.parent_b_name,
            egg_flavor=egg.egg_flavor,
        )
        fallback = (
            "🥚 叮咚！你和奶亲的 24 小时神秘奶蛋成熟啦！\n"
            f"蛋况：{egg.egg_flavor}\n"
            "快点开私聊发送「孵奶蛋」或点击卡片按钮敲开，双方同步解锁 108 位奶家族新成员！"
        )
        delivered = False
        for open_id in (egg.parent_a_open_id, egg.parent_b_open_id):
            if not open_id:
                continue
            res = await send_milk_egg_dm(open_id, card, fallback)
            if res.success:
                delivered = True
                LOGGER.info("Sent milk egg DM egg_id=%s open_id=%s", egg.id, open_id)
        if delivered:
            await runtime.run_blocking(
                runtime.store.mark_milk_egg_dm_notified,
                egg.id,
                now=now,
            )


# ---------------------------------------------------------------------------
# 6. 图鉴文档同步
# ---------------------------------------------------------------------------


async def load_catalog_document_hashes(
    runtime: BotRuntime,
    *,
    catalog_document: Any | None = None,
) -> dict[str, str]:
    """返回图鉴章节里现有图片的「素材 token → 内容指纹」；没算过的素材下载一次后缓存。"""
    doc = catalog_document or runtime.helper("catalog_document")
    document_id = getattr(runtime.args, "catalog_document_id", None)
    if not doc or not document_id:
        return {}
    tokens = await doc.list_section_image_tokens()
    cached = await runtime.run_blocking(
        runtime.store.catalog_document_image_hashes,
        document_id=document_id,
    )
    for token in tokens:
        if token in cached:
            continue
        image_bytes = await doc.download_media(token)
        cached[token] = await runtime.run_blocking(try_content_hash, image_bytes)
        await runtime.run_blocking(
            runtime.store.record_catalog_document_image_hash,
            document_id=document_id,
            file_token=token,
            content_hash=cached[token],
        )
    return {token: cached[token] for token in tokens if cached.get(token) is not None}


async def sync_catalog_document_once(
    runtime: BotRuntime,
    *,
    catalog_document: Any | None = None,
    catalog_sync_lock: asyncio.Lock | None = None,
) -> tuple[int, int]:
    """执行一轮飞书图鉴文档图片同步，返回 (synced_count, failed_count)。"""
    doc = catalog_document or runtime.helper("catalog_document")
    document_id = getattr(runtime.args, "catalog_document_id", None)
    if not doc or not document_id:
        return 0, 0
    lock = (
        catalog_sync_lock
        or runtime.helper("catalog_sync_lock")
        or runtime.chat_lock("__catalog_sync__")
    )
    retry_base_seconds = getattr(
        runtime.args,
        "catalog_sync_retry_seconds",
        DEFAULT_CATALOG_SYNC_RETRY_SECONDS,
    )
    synced_count = 0
    failed_count = 0
    async with lock:
        try:
            records = await runtime.run_blocking(
                runtime.store.pending_catalog_document_sync,
                document_id=document_id,
                limit=CATALOG_SYNC_BATCH_LIMIT,
            )
            if not records:
                return 0, 0
            # 同一张图换个尺寸或编码字节 hash 就变了，追加前按内容指纹和文档里已有的图比一遍。
            # 文档指纹拿不全时宁可这轮不追加新图，等下一轮重试，避免把重复图放进文档。
            known_hashes: dict[str, str] | None
            try:
                known_hashes = await load_catalog_document_hashes(
                    runtime,
                    catalog_document=doc,
                )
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
                        asset_hash = await runtime.run_blocking(
                            try_file_content_hash,
                            record.asset.path,
                        )
                        duplicate_of = (
                            find_duplicate(asset_hash, known_hashes) if asset_hash else None
                        )
                        if duplicate_of:
                            await runtime.run_blocking(
                                runtime.store.mark_catalog_document_duplicate,
                                document_id=document_id,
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
                            parent_block_id = await doc.resolve_target_column()
                            await runtime.run_blocking(
                                runtime.store.mark_catalog_document_target_assigned,
                                document_id=document_id,
                                asset_id=record.asset.id,
                                parent_block_id=parent_block_id,
                            )
                        image_block_id = await doc.create_image_block(
                            parent_block_id=parent_block_id,
                            client_token=doc.client_token(
                                record.asset.sha256,
                                "create-image-block",
                            ),
                        )
                        await runtime.run_blocking(
                            runtime.store.mark_catalog_document_block_created,
                            document_id=document_id,
                            asset_id=record.asset.id,
                            image_block_id=image_block_id,
                        )

                    if not file_token:
                        file_token = await doc.upload_image(
                            record.asset.path,
                            image_block_id=image_block_id,
                        )
                        await runtime.run_blocking(
                            runtime.store.mark_catalog_document_media_uploaded,
                            document_id=document_id,
                            asset_id=record.asset.id,
                            image_block_id=image_block_id,
                            file_token=file_token,
                        )

                    await doc.replace_image(
                        image_block_id=image_block_id,
                        file_token=file_token,
                        client_token=doc.client_token(
                            record.asset.sha256,
                            "replace-image",
                        ),
                    )
                    await runtime.run_blocking(
                        runtime.store.mark_catalog_document_synced,
                        document_id=document_id,
                        asset_id=record.asset.id,
                        image_block_id=image_block_id,
                        file_token=file_token,
                    )
                    if asset_hash:
                        # 刚上传的素材本地就有原图，直接记指纹，下一轮不用再下载。
                        await runtime.run_blocking(
                            runtime.store.record_catalog_document_image_hash,
                            document_id=document_id,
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
                        retry_base_seconds * (1 << min(record.attempt_count, 6)),
                        MAX_CATALOG_SYNC_RETRY_SECONDS,
                    )
                    await runtime.run_blocking(
                        runtime.store.mark_catalog_document_sync_failed,
                        document_id=document_id,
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


async def catalog_document_sync_loop(
    runtime: BotRuntime,
    *,
    catalog_document: Any | None = None,
    catalog_sync_event: asyncio.Event | None = None,
    catalog_sync_lock: asyncio.Lock | None = None,
) -> None:
    """事件驱动 + 超时轮询的图鉴文档同步循环。"""
    doc = catalog_document or runtime.helper("catalog_document")
    if not doc:
        return
    event = catalog_sync_event or runtime.helper("catalog_sync_event") or asyncio.Event()
    retry_seconds = getattr(
        runtime.args,
        "catalog_sync_retry_seconds",
        DEFAULT_CATALOG_SYNC_RETRY_SECONDS,
    )
    event.set()
    while True:
        with suppress(TimeoutError):
            await asyncio.wait_for(event.wait(), timeout=retry_seconds)
        event.clear()
        synced_count, _ = await sync_catalog_document_once(
            runtime,
            catalog_document=doc,
            catalog_sync_lock=catalog_sync_lock,
        )
        if synced_count:
            event.set()


# ---------------------------------------------------------------------------
# 7. 群聊主动随机推送
# ---------------------------------------------------------------------------


async def maybe_random_push(
    runtime: BotRuntime,
    message: Any,
    *,
    last_random_push: dict[str, float] | None = None,
) -> None:
    """群聊有人说话时，按概率+冷却冷不丁丢一张抽象奶图，只发图不说话。

    仅在群聊生效；被踢出的群和冷却期内跳过；发送遇到 TARGET_REVOKED 标记该群失效。
    """
    scheduler = runtime.work_scheduler or (
        getattr(runtime.services, "work_scheduler", None) if runtime.services else None
    )
    speech_dispatcher = runtime.speech_dispatcher
    if (scheduler and scheduler.busy("social")) or (
        speech_dispatcher and speech_dispatcher.busy
    ):
        return
    if message.chat_type not in {"group", "topic"}:
        return
    if not await runtime.run_blocking(runtime.store.proactive_enabled, message.chat_id):
        return
    random_push_probability = getattr(runtime.args, "random_push_probability", 0.0)
    if random_push_probability <= 0:
        return
    cooldown_map = (
        last_random_push
        if last_random_push is not None
        else runtime.helper("last_random_push")
    )
    if cooldown_map is None:
        cooldown_map = {}
    cooldown_seconds = getattr(runtime.args, "random_push_cooldown_seconds", 7200)
    now = time_module.monotonic()
    last = cooldown_map.get(message.chat_id)
    if last is not None and now - last < cooldown_seconds:
        return
    if secrets.SystemRandom().random() >= random_push_probability:
        return

    message_text = message.body_text or message.content_text
    avoid_quote = any(
        keyword in message_text
        for keyword in ("报错", "故障", "求助", "紧急", "难受", "怎么办", "帮忙")
    )
    quote_record = (
        None
        if avoid_quote
        else await runtime.run_blocking(runtime.store.random_quote, message_text)
    )
    quote_attr_fn = runtime.helper("quote_attribution") or _default_quote_attribution
    if quote_record and secrets.choice((True, True, False)):
        cooldown_map[message.chat_id] = now
        quote_text = quote_record.text
        attribution = quote_attr_fn(
            source=quote_record.source,
            speaker=quote_record.speaker,
        )
        if attribution:
            quote_text += f"\n\n{attribution}"
        result = await runtime.send_message(
            message.chat_id,
            {"text": quote_text},
        )
        if result.success:
            LOGGER.info(
                "Contextual quote sent chat_hash=%s quote_id=%d",
                runtime.store.identity_hash(message.chat_id),
                quote_record.id,
            )
            return

    is_external_platform = runtime.platform != "feishu"
    asset = await runtime.run_blocking(
        runtime.store.contextual_milk_asset,
        message_text,
        external_only=is_external_platform,
    )
    if not asset:
        return
    # 先占住冷却，避免并发消息同时触发多张。
    cooldown_map[message.chat_id] = now

    async def _send_milk(
        msg: Any,
        target_asset: Any,
        *,
        hdr_probability: float,
        reply_to: bool,
    ) -> Any:
        if runtime.send_milk_image is not None:
            return await runtime.send_milk_image(
                msg,
                target_asset,
                hdr_probability=hdr_probability,
                reply_to=reply_to,
            )
        return await send_milk_image(
            runtime,
            msg,
            target_asset,
            hdr_probability=hdr_probability,
            reply_to=reply_to,
        )

    if runtime.platform == "feishu":
        push_roll = secrets.randbelow(100)
        if push_roll < 30:
            # 30% 概率推送一张现做的真实奶图搞笑梗图。
            try:
                raw_bytes = await runtime.run_blocking(asset.path.read_bytes)
                meme_caption = pick_random_meme_caption(asset.label)
                meme_png = await runtime.run_blocking(
                    render_milk_meme,
                    raw_bytes,
                    meme_caption,
                    role=asset.label,
                )
                meme_result = await runtime.send_message(
                    message.chat_id,
                    {"image": {"source": meme_png}},
                )
                if meme_result.success:
                    LOGGER.info(
                        "Random meme push sent chat_hash=%s asset_id=%d caption=%s",
                        runtime.store.identity_hash(message.chat_id),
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
                raw_bytes = await runtime.run_blocking(asset.path.read_bytes)
                rec_bytes = await runtime.run_blocking(gif_recognition_frame, raw_bytes)
                spoken_text: str | None = None
                sticker_describer = runtime.sticker_describer
                if sticker_describer is not None:
                    cdn_url = (
                        await runtime.resolve_analysis_image_url(
                            rec_bytes,
                            asset_id=asset.id,
                            allow_shared_feishu=True,
                        )
                        if runtime.resolve_analysis_image_url is not None
                        else None
                    )
                    if cdn_url or not sticker_describer.requires_feishu_cdn:
                        spoken_text = await sticker_describer.generate_dub_line(
                            rec_bytes,
                            voice=voice,
                            image_url=cdn_url,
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
                img_result = await _send_milk(
                    message,
                    asset,
                    hdr_probability=0.0,
                    reply_to=False,
                )
                if img_result and img_result.success:
                    await runtime.send_message(
                        message.chat_id,
                        {
                            "audio": {
                                "source": audio.opus_bytes,
                                "duration_ms": audio.duration_ms,
                            }
                        },
                    )
                    LOGGER.info(
                        "Random vision-dub push sent chat_hash=%s asset_id=%d voice=%s",
                        runtime.store.identity_hash(message.chat_id),
                        asset.id,
                        voice,
                    )
                    return
            except Exception:
                LOGGER.debug("Random dub push fallback to plain milk image", exc_info=True)

    hdr_probability = getattr(runtime.args, "random_push_hdr_probability", 0.0)
    result = await _send_milk(
        message,
        asset,
        hdr_probability=hdr_probability,
        reply_to=False,
    )
    if result and result.success:
        LOGGER.info(
            "Random push sent chat_hash=%s asset_id=%d",
            runtime.store.identity_hash(message.chat_id),
            asset.id,
        )
        return
    if result and result.error and result.error.code == ErrorCode.TARGET_REVOKED:
        await runtime.run_blocking(runtime.store.deactivate_chat, message.chat_id)
        LOGGER.warning(
            "Deactivated revoked chat chat_hash=%s",
            runtime.store.identity_hash(message.chat_id),
        )
    elif result:
        LOGGER.error("Random push failed error=%s", result.error)


# ---------------------------------------------------------------------------
# 8. 默认调度器组装
# ---------------------------------------------------------------------------


def build_default_cron_scheduler(
    runtime: BotRuntime,
    *,
    poll_interval_seconds: float = DAILY_REPORT_POLL_SECONDS,
    initial_delay_seconds: float = 10.0,
    milk_egg_initial_delay_seconds: float = 15.0,
    catalog_document: Any | None = None,
    include_milk_egg_dms: bool = True,
    include_catalog_sync: bool = True,
    extra_jobs: Mapping[str, CronJob] | None = None,
) -> CronScheduler:
    """构建并注册默认周期任务集合的 CronScheduler。"""
    scheduler = CronScheduler(now_fn=runtime.now, timezone=runtime.timezone)

    async def _run_daily_reports(now: datetime) -> None:
        await send_pending_daily_reports(runtime, now)

    async def _run_contest_broadcasts(now: datetime) -> None:
        await send_pending_contest_broadcasts(runtime, now)

    async def _run_annual_broadcasts(now: datetime) -> None:
        await send_pending_annual_broadcasts(runtime, now)

    async def _run_holiday_greetings(now: datetime) -> None:
        await send_pending_holiday_greetings(runtime, now)

    async def _run_milk_egg_dms(now: datetime) -> None:
        await send_pending_milk_egg_dms(runtime, now)

    doc = catalog_document or runtime.helper("catalog_document")
    catalog_interval = float(
        getattr(
            runtime.args,
            "catalog_sync_retry_seconds",
            DEFAULT_CATALOG_SYNC_RETRY_SECONDS,
        )
    )

    async def _run_catalog_sync(_now: datetime) -> None:
        await sync_catalog_document_once(runtime, catalog_document=doc)

    scheduler.register(
        CronJob(
            name="daily_reports",
            interval_seconds=poll_interval_seconds,
            run=_run_daily_reports,
            enabled=runtime.platform != "qq",
            run_immediately=True,
            initial_delay_seconds=initial_delay_seconds,
        )
    )
    scheduler.register(
        CronJob(
            name="contest_broadcasts",
            interval_seconds=poll_interval_seconds,
            run=_run_contest_broadcasts,
            enabled=runtime.platform != "qq",
            run_immediately=True,
            initial_delay_seconds=initial_delay_seconds,
        )
    )
    scheduler.register(
        CronJob(
            name="annual_broadcasts",
            interval_seconds=poll_interval_seconds,
            run=_run_annual_broadcasts,
            enabled=True,
            run_immediately=True,
            initial_delay_seconds=initial_delay_seconds,
        )
    )
    scheduler.register(
        CronJob(
            name="holiday_greetings",
            interval_seconds=poll_interval_seconds,
            run=_run_holiday_greetings,
            enabled=runtime.platform != "qq",
            run_immediately=True,
            initial_delay_seconds=initial_delay_seconds,
        )
    )
    scheduler.register(
        CronJob(
            name="milk_egg_dms",
            interval_seconds=poll_interval_seconds,
            run=_run_milk_egg_dms,
            enabled=include_milk_egg_dms and runtime.platform == "feishu",
            run_immediately=True,
            initial_delay_seconds=milk_egg_initial_delay_seconds,
        )
    )
    scheduler.register(
        CronJob(
            name="catalog_document_sync",
            interval_seconds=catalog_interval,
            run=_run_catalog_sync,
            enabled=include_catalog_sync and bool(doc),
            run_immediately=True,
            initial_delay_seconds=0.0,
        )
    )
    if extra_jobs:
        for job in extra_jobs.values():
            scheduler.register(job)
    return scheduler


__all__ = [
    "CATALOG_SYNC_BATCH_LIMIT",
    "CATALOG_SYNC_MAX_ATTEMPTS",
    "CATALOG_SYNC_MAX_CONSECUTIVE_FAILURES",
    "DAILY_REPORT_POLL_SECONDS",
    "DEFAULT_ANNUAL_BROADCAST_DAY",
    "DEFAULT_ANNUAL_BROADCAST_MONTH",
    "DEFAULT_ANNUAL_BROADCAST_TIME",
    "DEFAULT_CATALOG_SYNC_RETRY_SECONDS",
    "DEFAULT_DAILY_REPORT_TIME",
    "MAX_CATALOG_SYNC_RETRY_SECONDS",
    "CronJob",
    "CronScheduler",
    "ShowcaseWork",
    "annual_web_url_for_channel",
    "build_contest_card_payload",
    "build_default_cron_scheduler",
    "catalog_document_sync_loop",
    "contest_promo_card",
    "contest_showcase_pool",
    "contest_submission_counts",
    "load_catalog_document_hashes",
    "maybe_random_contest_showcase",
    "maybe_random_push",
    "pick_contest_showcase",
    "send_annual_report_speech",
    "send_contest_document_work",
    "send_contest_showcase_to_chat",
    "send_pending_annual_broadcasts",
    "send_pending_contest_broadcasts",
    "send_pending_daily_reports",
    "send_pending_daily_reports_for_day",
    "send_pending_holiday_greetings",
    "send_pending_milk_egg_dms",
    "should_broadcast_annual_report",
    "sync_catalog_document_once",
]
