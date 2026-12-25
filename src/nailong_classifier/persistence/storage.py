from __future__ import annotations

import hashlib
import io
import json
import re
import secrets
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image

from .annual_report import (
    build_group_annual_report,
    build_personal_annual_report,
)
from ..domain.annual_report import GroupAnnualReport, PersonalAnnualReport
from ..domain.milk_fortune import (
    FORTUNE_SETS,
    FortuneCollection,
    FortuneEntry,
    MilkFortune,
    make_milk_fortune,
)
from ..domain.meme_remix import remix_fortune, safe_for_auto_remix
from ..domain.abstract_quotes import ABSTRACT_QUOTES
from ..domain.milk_family import (
    FAMILY_CHARACTERS,
    FAMILY_EASTER_EGG_CHARACTERS,
    choose_relevant_milk_partner,
    milk_pair_relevance,
    milk_relationship_tier,
)
from ..domain.milk_kinship import pick_milk_egg_flavor
from ..domain.rarity import Rarity, classify_rarity
from ..domain.sticker_search import SearchDocument, rank_documents
from ..imaging.image_fingerprint import try_content_hash

LABELS = {"nailong", "naiwa", "other"}
LEGACY_NAME_FALLBACKS = {"神秘奶友", "新朋友"}
# 盲盒猜图在奶龙/奶蛙/其他三类之间出题。
GUESS_LABELS = {"nailong", "naiwa", "other"}
LOCAL_TIMEZONE = ZoneInfo("Asia/Shanghai")
FORMAT_SUFFIXES = {
    "GIF": ".gif",
    "JPEG": ".jpg",
    "MPO": ".jpg",
    "PNG": ".png",
    "WEBP": ".webp",
}


@dataclass(frozen=True)
class MilkFamilyUnlockRecord:
    character: str
    is_first_time: bool
    is_group_first: bool
    draw_count: int
    unlocked_total: int
    total_characters: int
    already_drawn_today: bool = False


@dataclass(frozen=True)
class MilkSilhouetteRound:
    id: int
    character: str
    status: str
    winner_name: str | None = None
    card_message_id: str | None = None
    puzzle_image_key: str = ""
    attempts: tuple[str, ...] = ()
    created_at: str = ""


@dataclass(frozen=True)
class MilkSilhouetteSettleResult:
    character: str
    correct: bool
    first_correct: bool
    already_settled: bool
    score: int
    unlock: MilkFamilyUnlockRecord | None = None
    round_id: int = 0
    winner_name: str | None = None
    card_message_id: str | None = None
    puzzle_image_key: str = ""
    attempts: tuple[str, ...] = ()


@dataclass(frozen=True)
class MilkBrawlPlayerRecord:
    display_name: str
    wins: int
    losses: int
    drumsticks: int
    win_streak: int
    best_streak: int


@dataclass(frozen=True)
class HallOfFameRecord:
    id: int
    entry_no: int
    author_id: str
    author_name: str
    author_milk_name: str
    quote_text: str
    roast_text: str
    created_day: str


@dataclass(frozen=True)
class AssetRecord:
    id: int
    sha256: str
    label: str
    confidence: float
    path: Path
    first_seen_at: str
    seen_count: int
    corrected: bool
    origin: str
    # 首次入典时记下的发图者昵称；老库存量图或拿不到名字时为 None，图鉴不显示「首发」行。
    discoverer_name: str | None = None
    description: str | None = None
    description_source: str | None = None
    asset_kind: str | None = None
    description_status: str = "pending"
    description_error: str | None = None


@dataclass(frozen=True)
class DriftBottle:
    id: int
    token: str
    body: str


@dataclass(frozen=True)
class QuoteRecord:
    id: int
    source: str
    source_id: str
    speaker: str
    text: str
    tags: tuple[str, ...]
    context: str
    source_url: str | None = None


@dataclass(frozen=True)
class MemeRecord:
    id: int
    source: str
    source_id: str
    title: str
    aliases: tuple[str, ...]
    summary: str
    usage_scenario: str
    source_url: str | None = None


@dataclass(frozen=True)
class ContestEntryRecord:
    id: int
    track_key: str
    title: str
    author_name: str
    summary: str
    link_url: str | None
    asset_id: int | None
    cheer_count: int
    created_at: str
    featured: bool = False
    author_hash: str | None = None


@dataclass(frozen=True)
class ChainCandidate:
    asset: AssetRecord
    fingerprint: str | None
    weird: bool = False
    feature: bytes | None = None


@dataclass(frozen=True)
class ObservationRecord:
    id: int
    asset: AssetRecord
    is_new_asset: bool
    is_new_observation: bool


@dataclass(frozen=True)
class CorrectionResult:
    observation_id: int
    asset_id: int
    old_label: str
    new_label: str
    asset_path: Path


@dataclass(frozen=True)
class DailyStats:
    total: int
    nailong: int
    naiwa: int
    other: int
    new_nailong: int

    @property
    def milk(self) -> int:
        return self.nailong + self.naiwa

    @property
    def milk_percent(self) -> Decimal:
        if not self.total:
            return Decimal("0.0")
        return (
            Decimal(self.milk) * Decimal("100") / Decimal(self.total)
        ).quantize(Decimal("0.1"))


@dataclass(frozen=True)
class CatalogStats:
    total: int
    nailong: int
    naiwa: int
    today_new: int


@dataclass(frozen=True)
class DailyReportTarget:
    chat_id: str
    report_day: str


@dataclass(frozen=True)
class CatalogDocumentSyncRecord:
    asset: AssetRecord
    status: str
    parent_block_id: str | None
    image_block_id: str | None
    file_token: str | None
    attempt_count: int


@dataclass(frozen=True)
class GuessRound:
    """一局盲盒猜图：出题的图鉴图、正确答案和开局时间。"""

    id: int
    asset: AssetRecord
    answer: str
    started_at: str


@dataclass(frozen=True)
class GuessResult:
    """一次抢答的结果。first_correct 为 True 表示这是本局第一个答对、拿分的人。"""

    round_id: int
    answer: str
    correct: bool
    first_correct: bool
    already_settled: bool
    winner_hash: str | None


@dataclass(frozen=True)
class GuessRanking:
    """猜图积分榜上的一行：玩家名、答对次数、积分。"""

    sender_hash: str
    display_name: str
    wins: int
    score: int


@dataclass(frozen=True)
class HunterRanking:
    """奶龙猎人榜上的一行：发图者昵称、首发入典的奶图数量。"""

    display_name: str
    discovered: int


@dataclass(frozen=True)
class MilkFamilyMember:
    """一个被机器人见过并登记过的奶家人。"""

    display_name: str | None
    first_seen_at: str
    last_seen_at: str


@dataclass(frozen=True)
class FreeKinshipBond:
    """1v1 双向自由奶亲记录（区别于拉人进群产生的引路奶亲）。"""

    id: int
    chat_hash: str
    chat_id: str
    user_a_hash: str
    user_b_hash: str
    user_a_open_id: str
    user_b_open_id: str
    user_a_name: str
    user_b_name: str
    proposer_hash: str
    status: str  # "pending" | "active" | "rejected" | "dissolved" | "expired"
    card_message_id: str | None
    created_at: str
    accepted_at: str | None
    dissolved_at: str | None
    next_egg_at: str | None


@dataclass(frozen=True)
class MilkEggRecord:
    """1v1 奶亲满 24 小时产下的神秘奶蛋，仅私聊推送与孵化。"""

    id: int
    bond_id: int
    chat_hash: str
    chat_id: str
    parent_a_hash: str
    parent_b_hash: str
    parent_a_open_id: str
    parent_b_open_id: str
    parent_a_name: str
    parent_b_name: str
    egg_flavor: str
    status: str  # "ready" | "hatched" | "expired"
    dm_notified_at: str | None
    hatched_by_hash: str | None
    hatched_character: str | None
    created_at: str
    hatched_at: str | None


@dataclass(frozen=True)
class MilkPlanWalletSnapshot:
    user_hash: str
    month_key: str
    display_name: str
    base_quota_cents: int
    base_spent_cents: int
    booster_total_cents: int
    booster_spent_cents: int
    booster_count: int
    monthly_milk_images: int
    monthly_fortunes: int
    guess_wins: int
    brawl_wins: int
    collection_count: int

    @property
    def base_remaining_cents(self) -> int:
        return max(0, self.base_quota_cents - self.base_spent_cents)

    @property
    def booster_remaining_cents(self) -> int:
        return max(0, self.booster_total_cents - self.booster_spent_cents)

    @property
    def total_available_cents(self) -> int:
        return self.base_remaining_cents + self.booster_remaining_cents


@dataclass(frozen=True)
class MilkPlanTransferResult:
    order_id: str
    amount_cents: int
    payer_wallet: MilkPlanWalletSnapshot
    recipient_wallet: MilkPlanWalletSnapshot


@dataclass(frozen=True)
class MilkPlanLeaderboardEntry:
    user_hash: str
    display_name: str
    total_available_cents: int
    base_quota_cents: int
    booster_total_cents: int
    booster_count: int


@dataclass(frozen=True)
class MilkRedPacketClaim:
    claimer_hash: str
    claimer_name: str
    amount_cents: int
    claimed_at: str


@dataclass(frozen=True)
class MilkRedPacketSnapshot:
    packet_id: str
    sender_hash: str
    sender_name: str
    total_cents: int
    remaining_cents: int
    total_count: int
    claimed_count: int
    blessing: str
    status: str  # "open" | "finished"
    claims: tuple[MilkRedPacketClaim, ...] = ()


@dataclass(frozen=True)
class MilkRedPacketClaimResult:
    packet: MilkRedPacketSnapshot
    claimer_name: str
    claimed_cents: int
    best_claim: MilkRedPacketClaim | None = None
    worst_claim: MilkRedPacketClaim | None = None


@dataclass(frozen=True)
class MilkHeistResult:
    succeeded: bool
    robber_name: str
    target_name: str
    ticket_cents: int
    transfer_cents: int  # stolen amount if succeeded else penalty paid to target
    robber_remaining_cents: int
    target_remaining_cents: int
    heist_id: str
    reflected_by_shield: bool = False


@dataclass(frozen=True)
class MilkScratchResult:
    scratch_id: str
    player_name: str
    tier: str  # "jackpot" | "double" | "force_red_packet" | "small" | "miss"
    cost_cents: int
    reward_cents: int
    remaining_cents: int
    red_packet: MilkRedPacketSnapshot | None = None


@dataclass(frozen=True)
class MilkBombPassResult:
    bomb_id: str
    starter_name: str
    passer_name: str
    pass_count: int
    exploded: bool
    reward_cents: int
    penalty_cents: int
    history: tuple[tuple[str, str, int], ...]  # (user_hash, name, delta_cents)
    starter_reward_note: str = ""


@dataclass(frozen=True)
class MilkCurseResult:
    reflected: bool
    caster_name: str
    victim_name: str
    nickname: str
    expires_clock: str
    cost_cents: int
    caster_remaining_cents: int


@dataclass(frozen=True)
class CyberAppleRecord:
    apple_id: str
    season_year: int
    sender_hash: str
    sender_name: str
    recipient_hash: str
    recipient_name: str
    blessing: str
    tier_code: str
    reward_cents: int
    bite_quote: str
    opened: bool
    egg_unlocked: bool
    created_at: str
    opened_at: str | None = None


@dataclass(frozen=True)
class MyApplesSummary:
    season_year: int
    sent_count: int
    received_count: int
    opened_count: int
    golden_count: int
    today_sent_count: int
    unopened: tuple[CyberAppleRecord, ...]


@dataclass(frozen=True)
class AppleLeaderboardSummary:
    season_year: int
    total_apples: int
    top_receivers: tuple[tuple[str, int, int], ...]  # (name, total_received, golden_count)
    top_senders: tuple[tuple[str, int], ...]  # (name, total_sent)


@dataclass(frozen=True)
class ChristmasStockingRecord:
    season_year: int
    user_hash: str
    user_name: str
    wish: str
    opened: bool
    reward_cents: int
    santa_reply: str
    egg_unlocked: bool
    created_at: str
    opened_at: str | None = None
    total_group_stockings: int = 1
    updated: bool = False


@dataclass(frozen=True)
class ChristmasTreeSnapshot:
    season_year: int
    total_apples: int
    stockings: tuple[tuple[str, str, bool], ...]  # (user_name, wish, opened)
    viewer_has_stocking: bool
    viewer_stocking_opened: bool


@dataclass(frozen=True)
class MilkEggHatchResult:
    """敲开奶蛋后的双亲共同解锁结果。"""

    egg: MilkEggRecord
    character: str
    parent_a_unlock: MilkFamilyUnlockRecord
    parent_b_unlock: MilkFamilyUnlockRecord


@dataclass(frozen=True)
class MilkName:
    """首次原昵称与最新奶名；日常改昵称和重启不改名，求赐名或取奶名才更新。"""

    original_name: str
    milk_name: str
    assigned_at: str
    # 兜底称呼不算真实原昵称；之后得到真实昵称可补全对应关系，不改已赐奶名。
    original_name_known: bool = True


class MilkNameTakenError(ValueError):
    """自选奶名已被当前或历史记录占用，调用方提示换名，不自动补后缀。"""

    def __init__(self, milk_name: str) -> None:
        super().__init__(f"「{milk_name}」这个奶名已经被用过啦，换一个吧。")


class MilkNameCooldownError(ValueError):
    """自选奶名的七天额度尚未恢复；随机求赐名不使用这份额度。"""

    def __init__(self, available_at: datetime) -> None:
        self.available_at = available_at
        super().__init__(
            "一周只能取一次奶名，"
            f"下次可在 {available_at.strftime('%Y-%m-%d %H:%M:%S')}（北京时间）取名。\n"
            "想随机换个奶名，可以发送「求赐名」，不限次数。"
        )


class BotStore:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.assets_dir = state_dir / "assets"
        self.database_path = state_dir / "bot.sqlite3"
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @staticmethod
    def identity_hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def claim_mention_play(self, scoped_message_id: str) -> bool:
        # 同一平台实例和会话范围内的原消息只能触发一次，重启后收到重投也不能再换奶名或开局。
        with self._connect() as connection:
            return connection.execute(
                "INSERT OR IGNORE INTO mention_play_triggers (message_hash) VALUES (?)",
                (self.identity_hash(scoped_message_id),),
            ).rowcount == 1

    def mention_play_claimed(self, scoped_message_id: str) -> bool:
        with self._connect() as connection:
            return connection.execute(
                "SELECT 1 FROM mention_play_triggers WHERE message_hash = ?",
                (self.identity_hash(scoped_message_id),),
            ).fetchone() is not None

    def draw_milk_fortune(self, *, chat_id: str, sender_id: str, day: str) -> MilkFortune:
        if not sender_id:
            raise ValueError("A fortune requires a known sender")
        day = date.fromisoformat(day).isoformat()
        identity = (self.identity_hash(chat_id), self.identity_hash(sender_id), day)
        fortune = make_milk_fortune(chat_id=chat_id, sender_id=sender_id, day=day)
        with self._connect() as connection:
            meme_rows = connection.execute(
                "SELECT source_id, title, aliases, summary FROM meme_entries "
                "WHERE source = 'cnmeme' ORDER BY updated_at DESC, id DESC LIMIT 80"
            ).fetchall()
            safe_rows = [
                row for row in meme_rows
                if safe_for_auto_remix(
                    row["title"],
                    f"{row['summary']} {' '.join(json.loads(row['aliases'] or '[]'))}",
                )
            ]
            remix_identity = ":".join(identity)
            remix_digest = hashlib.sha256(
                f"fortune-remix:{remix_identity}".encode()
            ).digest()
            # 只改写奶龙/奶蛙原签，避免把豆包、DeepSeek 的收集图鉴人设改乱。
            # 两个奶系角色内部约 70% 命中，折算全部日签仍约为 35%。
            if (
                safe_rows
                and fortune.character in {"奶龙", "奶蛙"}
                and remix_digest[0] < 180
            ):
                meme_row = min(
                    safe_rows,
                    key=lambda row: hashlib.sha256(
                        f"{remix_identity}:{row['source_id']}".encode()
                    ).digest(),
                )
                fortune = remix_fortune(
                    fortune,
                    meme_title=meme_row["title"],
                    identity=remix_identity,
                )
            # 主键冲突时保留首次快照，并发请求返回同一条已经落库的签。
            connection.execute(
                "INSERT OR IGNORE INTO milk_fortunes "
                "(chat_hash, sender_hash, fortune_day, payload_version, payload) "
                "VALUES (?, ?, ?, 3, ?)",
                (*identity, json.dumps(asdict(fortune), ensure_ascii=False)),
            )
            row = connection.execute(
                "SELECT payload FROM milk_fortunes "
                "WHERE chat_hash = ? AND sender_hash = ? AND fortune_day = ?",
                identity,
            ).fetchone()
        return MilkFortune(**json.loads(row["payload"]))

    def milk_fortune_on(self, *, chat_id: str, sender_id: str, day: str) -> MilkFortune | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM milk_fortunes "
                "WHERE chat_hash = ? AND sender_hash = ? AND fortune_day = ?",
                (self.identity_hash(chat_id), self.identity_hash(sender_id), day),
            ).fetchone()
        return MilkFortune(**json.loads(row["payload"])) if row else None

    def milk_fortune_collection(
        self, *, chat_id: str, sender_id: str, today: str, page: int = 1,
    ) -> FortuneCollection:
        if not 1 <= page <= 10000:
            raise ValueError("Fortune page must be between 1 and 10000")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT fortune_day, payload FROM milk_fortunes "
                "WHERE chat_hash = ? AND sender_hash = ? ORDER BY fortune_day DESC",
                (self.identity_hash(chat_id), self.identity_hash(sender_id)),
            ).fetchall()
        entries = tuple(
            FortuneEntry(row["fortune_day"], MilkFortune(**json.loads(row["payload"])))
            for row in rows
        )
        faces = frozenset(entry.fortune.face for entry in entries if entry.fortune.face)
        days = sorted(date.fromisoformat(entry.day) for entry in entries)
        run = longest = 0
        previous = None
        for current in days:
            run = (
                int(Decimal(run) + Decimal(1))
                if previous and current == previous + timedelta(days=1) else 1
            )
            longest = max(longest, run)
            previous = current
        # 今天还没抽时保留昨天结束的连签；断了一整天后才归零。
        streak = run if days and (date.fromisoformat(today) - days[-1]).days in {0, 1} else 0
        pages = max(1, int((Decimal(len(entries)) / Decimal(6)).to_integral_value(
            rounding="ROUND_CEILING"
        )))
        start = int((Decimal(page) - Decimal(1)) * Decimal(6))
        stop = int(Decimal(start) + Decimal(6))
        return FortuneCollection(
            total=len(entries), faces=faces, streak=streak, longest_streak=longest,
            entries=entries[start:stop], page=page, pages=pages,
            completed_sets=tuple(
                name for name, required in FORTUNE_SETS.items() if set(required) <= faces
            ),
        )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS assets (
                    id INTEGER PRIMARY KEY,
                    sha256 TEXT NOT NULL UNIQUE,
                    label TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    file_name TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL,
                    first_seen_day TEXT,
                    last_seen_at TEXT NOT NULL,
                    seen_count INTEGER NOT NULL DEFAULT 1,
                    corrected INTEGER NOT NULL DEFAULT 0,
                    origin TEXT NOT NULL DEFAULT 'collected',
                    -- 感知指纹：同一张表情不同版本的 phash 相近，用来数“撞脸数”算稀有度。
                    -- 为空表示这张图解析不了，统计时跳过。
                    phash TEXT,
                    -- 首发人：图片首次入典时记下发图者身份哈希和当时昵称（成就署名，定格）。
                    -- 老库存量图这两列为 NULL，图鉴不显示「首发」行，无法补（哈希不可逆）。
                    discoverer_hash TEXT,
                    discoverer_name TEXT,
                    -- Aily 或人工生成的表情概括，用于自然语言找图和语境发图。
                    description TEXT,
                    description_source TEXT,
                    description_updated_at TEXT,
                    asset_kind TEXT,
                    description_status TEXT NOT NULL DEFAULT 'pending',
                    description_error TEXT,
                    description_attempts INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY,
                    source_message_id TEXT NOT NULL UNIQUE,
                    response_message_id TEXT UNIQUE,
                    asset_id INTEGER NOT NULL REFERENCES assets(id),
                    chat_hash TEXT NOT NULL,
                    sender_hash TEXT NOT NULL,
                    predicted_label TEXT NOT NULL,
                    final_label TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    accepted INTEGER NOT NULL,
                    observed_at TEXT NOT NULL,
                    observed_day TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_observations_chat_day
                ON observations(chat_hash, observed_day);

                CREATE INDEX IF NOT EXISTS idx_observations_sender_day
                ON observations(sender_hash, observed_day);

                CREATE INDEX IF NOT EXISTS idx_assets_label
                ON assets(label);

                CREATE TABLE IF NOT EXISTS chat_targets (
                    chat_hash TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL,
                    chat_type TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    -- 机器人被踢出群后标记为 0，不再向它发送每日播报和主动推送。
                    active INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS daily_reports (
                    chat_hash TEXT NOT NULL REFERENCES chat_targets(chat_hash),
                    report_day TEXT NOT NULL,
                    sent_at TEXT NOT NULL,
                    response_message_id TEXT,
                    PRIMARY KEY (chat_hash, report_day)
                );

                CREATE TABLE IF NOT EXISTS chain_replies (
                    id INTEGER PRIMARY KEY,
                    chat_hash TEXT NOT NULL,
                    label TEXT NOT NULL,
                    asset_id INTEGER NOT NULL REFERENCES assets(id),
                    response_message_id TEXT NOT NULL UNIQUE,
                    sent_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_chain_replies_rotation
                ON chain_replies(chat_hash, label, asset_id, sent_at);

                -- 特征与人工怪图标签独立保存，不改变分类器的奶龙/奶蛙标签。
                CREATE TABLE IF NOT EXISTS chain_features (
                    asset_id INTEGER NOT NULL REFERENCES assets(id),
                    model_id TEXT NOT NULL,
                    feature BLOB NOT NULL,
                    PRIMARY KEY (asset_id, model_id)
                );
                CREATE TABLE IF NOT EXISTS weird_assets (
                    asset_id INTEGER PRIMARY KEY REFERENCES assets(id)
                );

                -- 自动推送抖音链接：发送前先占位，保证并发消息和服务重启后仍按群限制滚动窗口次数。
                CREATE TABLE IF NOT EXISTS video_link_pushes (
                    id INTEGER PRIMARY KEY,
                    chat_hash TEXT NOT NULL,
                    reserved_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_video_link_pushes_window
                ON video_link_pushes(chat_hash, reserved_at);

                CREATE TABLE IF NOT EXISTS catalog_document_sync (
                    document_id TEXT NOT NULL,
                    asset_id INTEGER NOT NULL REFERENCES assets(id),
                    status TEXT NOT NULL,
                    parent_block_id TEXT,
                    image_block_id TEXT,
                    file_token TEXT,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    next_retry_at TEXT,
                    updated_at TEXT NOT NULL,
                    synced_at TEXT,
                    PRIMARY KEY (document_id, asset_id)
                );

                CREATE INDEX IF NOT EXISTS idx_catalog_document_sync_status
                ON catalog_document_sync(document_id, status, updated_at);

                -- 文档图鉴章节里已有图片的内容指纹缓存，按素材 token 记录，避免每轮重复下载。
                -- content_hash 为空表示这张素材解析不了，比较时跳过。
                CREATE TABLE IF NOT EXISTS catalog_document_images (
                    document_id TEXT NOT NULL,
                    file_token TEXT NOT NULL,
                    content_hash TEXT,
                    recorded_at TEXT NOT NULL,
                    PRIMARY KEY (document_id, file_token)
                );

                -- 盲盒猜图：每局记录出的图鉴图、正确答案、是否已被抢答，以及第一个答对的人。
                -- winner_hash 非空即代表本局已结算，后来的答对者不再加分。
                CREATE TABLE IF NOT EXISTS guess_rounds (
                    id INTEGER PRIMARY KEY,
                    chat_hash TEXT NOT NULL,
                    asset_id INTEGER NOT NULL REFERENCES assets(id),
                    answer TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    settled_at TEXT,
                    winner_hash TEXT,
                    winner_name TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_guess_rounds_open
                ON guess_rounds(chat_hash, settled_at);

                -- 猜图积分：按群聊 + 玩家累计答对次数，每答对一次 +1 分。
                CREATE TABLE IF NOT EXISTS guess_scores (
                    chat_hash TEXT NOT NULL,
                    sender_hash TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    wins INTEGER NOT NULL DEFAULT 0,
                    score INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, sender_hash)
                );

                -- 奶家人：只保存用户 open_id 的不可逆哈希，不保存原始飞书用户标识。
                -- 用户发过一条可被机器人收到的消息后登记；昵称为空时后续拿到再补。
                CREATE TABLE IF NOT EXISTS milk_family_members (
                    user_hash TEXT PRIMARY KEY,
                    display_name TEXT,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                );

                -- 奶名绑定平台适配层的用户身份哈希，不按昵称匹配，避免重名串号。
                -- 原昵称保留赐名时的快照；日常成员昵称更新不会覆盖已赐的奶名。
                CREATE TABLE IF NOT EXISTS milk_names (
                    user_hash TEXT PRIMARY KEY REFERENCES milk_family_members(user_hash),
                    original_name TEXT NOT NULL,
                    milk_name TEXT NOT NULL,
                    assigned_at TEXT NOT NULL,
                    original_name_known INTEGER NOT NULL DEFAULT 1
                );

                -- 配对只使用本群登记成员；身份仍然只存不可逆哈希。
                CREATE TABLE IF NOT EXISTS milk_group_members (
                    chat_hash TEXT NOT NULL,
                    user_hash TEXT NOT NULL,
                    avatar BLOB,
                    PRIMARY KEY (chat_hash, user_hash)
                );
                CREATE TABLE IF NOT EXISTS milk_daily_pairs (
                    chat_hash TEXT NOT NULL,
                    user_hash TEXT NOT NULL,
                    pair_day TEXT NOT NULL,
                    partner_hash TEXT NOT NULL,
                    compatibility INTEGER NOT NULL,
                    rerolled INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (chat_hash, user_hash, pair_day)
                );

                -- 已赐过的名字永久占位；换名后旧名仍不能重新分给自己或其他人。
                -- 只存名字，不额外保存用户标识或历史原昵称。
                CREATE TABLE IF NOT EXISTS milk_name_reservations (
                    milk_name TEXT PRIMARY KEY
                );

                -- 仅记录主动“取奶名”成功的时间；随机求赐名不消耗或重置七天额度。
                CREATE TABLE IF NOT EXISTS milk_name_custom_cooldowns (
                    user_hash TEXT PRIMARY KEY REFERENCES milk_names(user_hash),
                    changed_at TEXT NOT NULL
                );

                -- 入群事件会重投，同一个人在同一个群只起一次奶名。
                CREATE TABLE IF NOT EXISTS milk_name_welcomes (
                    chat_hash TEXT NOT NULL,
                    user_hash TEXT NOT NULL,
                    welcomed_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, user_hash)
                );

                -- 每个群保留首位可归因的邀请人，退群重进或事件重投不会改写奶亲。
                CREATE TABLE IF NOT EXISTS milk_kinships (
                    chat_hash TEXT NOT NULL,
                    newcomer_hash TEXT NOT NULL,
                    inviter_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, newcomer_hash)
                );

                -- 1v1 双向自由奶亲：群内每人同时最多 1 位，满 24 小时产下一颗奶蛋。
                CREATE TABLE IF NOT EXISTS milk_free_kinships (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_hash TEXT NOT NULL,
                    chat_id TEXT NOT NULL DEFAULT '',
                    user_a_hash TEXT NOT NULL,
                    user_b_hash TEXT NOT NULL,
                    user_a_open_id TEXT NOT NULL DEFAULT '',
                    user_b_open_id TEXT NOT NULL DEFAULT '',
                    user_a_name TEXT NOT NULL DEFAULT '',
                    user_b_name TEXT NOT NULL DEFAULT '',
                    proposer_hash TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    card_message_id TEXT,
                    created_at TEXT NOT NULL,
                    accepted_at TEXT,
                    dissolved_at TEXT,
                    next_egg_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_milk_free_kinships_chat_status
                ON milk_free_kinships(chat_hash, status);

                CREATE TABLE IF NOT EXISTS milk_eggs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bond_id INTEGER NOT NULL REFERENCES milk_free_kinships(id),
                    chat_hash TEXT NOT NULL,
                    chat_id TEXT NOT NULL DEFAULT '',
                    parent_a_hash TEXT NOT NULL,
                    parent_b_hash TEXT NOT NULL,
                    parent_a_open_id TEXT NOT NULL DEFAULT '',
                    parent_b_open_id TEXT NOT NULL DEFAULT '',
                    parent_a_name TEXT NOT NULL DEFAULT '',
                    parent_b_name TEXT NOT NULL DEFAULT '',
                    egg_flavor TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'ready',
                    dm_notified_at TEXT,
                    hatched_by_hash TEXT,
                    hatched_character TEXT,
                    created_at TEXT NOT NULL,
                    hatched_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_milk_eggs_bond_status
                ON milk_eggs(bond_id, status);

                CREATE INDEX IF NOT EXISTS idx_milk_eggs_dm_pending
                ON milk_eggs(status, dm_notified_at);

                -- 默认允许机器人参与群聊；关闭后只响应明确 @ 或命令，不再主动发图、接龙或欢迎新人。
                CREATE TABLE IF NOT EXISTS chat_bot_settings (
                    chat_hash TEXT PRIMARY KEY REFERENCES chat_targets(chat_hash),
                    proactive_enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS drift_bottles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    token TEXT NOT NULL UNIQUE,
                    chat_hash TEXT NOT NULL,
                    recipient_hash TEXT,
                    body TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    proactive INTEGER NOT NULL,
                    message_hash TEXT,
                    opened_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_drift_bottles_chat_recent
                    ON drift_bottles(chat_hash, proactive, created_at);
                CREATE INDEX IF NOT EXISTS idx_drift_bottles_message
                    ON drift_bottles(message_hash);
                CREATE TABLE IF NOT EXISTS drift_bottle_letters (
                    id INTEGER PRIMARY KEY,
                    pool_key TEXT NOT NULL,
                    author_hash TEXT NOT NULL,
                    source_message_hash TEXT NOT NULL UNIQUE,
                    body TEXT NOT NULL,
                    delivery_id INTEGER UNIQUE REFERENCES drift_bottles(id)
                );
                CREATE INDEX IF NOT EXISTS idx_drift_bottle_letters_pool
                    ON drift_bottle_letters(pool_key, delivery_id);
                CREATE INDEX IF NOT EXISTS idx_drift_bottle_letters_author
                    ON drift_bottle_letters(pool_key, author_hash, id);
                CREATE TABLE IF NOT EXISTS drift_bottle_comments (
                    id INTEGER PRIMARY KEY,
                    bottle_id INTEGER NOT NULL REFERENCES drift_bottles(id),
                    author_hash TEXT NOT NULL,
                    body TEXT NOT NULL,
                    UNIQUE(bottle_id, author_hash, body)
                );

                CREATE TABLE IF NOT EXISTS drift_bottle_subscriptions (
                    chat_hash TEXT PRIMARY KEY REFERENCES chat_targets(chat_hash),
                    recipient_hash TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1
                );

                -- 每人每群每天只存首次签文；以后改文案或算法不改已收藏的历史。
                -- 身份使用适配层隔离后的哈希，不保存原始用户或群标识。
                CREATE TABLE IF NOT EXISTS milk_fortunes (
                    chat_hash TEXT NOT NULL,
                    sender_hash TEXT NOT NULL,
                    fortune_day TEXT NOT NULL,
                    payload_version INTEGER NOT NULL DEFAULT 1,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, sender_hash, fortune_day)
                );

                CREATE TABLE IF NOT EXISTS quote_entries (
                    id INTEGER PRIMARY KEY,
                    source TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    speaker TEXT NOT NULL,
                    text TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '[]',
                    context TEXT NOT NULL DEFAULT '',
                    source_url TEXT,
                    updated_at TEXT NOT NULL,
                    UNIQUE(source, source_id)
                );

                CREATE INDEX IF NOT EXISTS idx_quote_entries_source
                ON quote_entries(source, updated_at);

                CREATE TABLE IF NOT EXISTS meme_entries (
                    id INTEGER PRIMARY KEY,
                    source TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    aliases TEXT NOT NULL DEFAULT '[]',
                    summary TEXT NOT NULL,
                    usage_scenario TEXT NOT NULL DEFAULT '',
                    source_url TEXT,
                    updated_at TEXT NOT NULL,
                    UNIQUE(source, source_id)
                );

                CREATE INDEX IF NOT EXISTS idx_meme_entries_source
                ON meme_entries(source, updated_at);

                -- 收藏与负反馈按聊天和用户隔离，避免群友互相影响找图结果。
                CREATE TABLE IF NOT EXISTS sticker_favorites (
                    chat_hash TEXT NOT NULL,
                    sender_hash TEXT NOT NULL,
                    asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, sender_hash, asset_id)
                );
                CREATE TABLE IF NOT EXISTS sticker_search_feedback (
                    chat_hash TEXT NOT NULL,
                    sender_hash TEXT NOT NULL,
                    query_key TEXT NOT NULL,
                    asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, sender_hash, query_key, asset_id)
                );

                CREATE TABLE IF NOT EXISTS contest_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    track_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    author_name TEXT NOT NULL,
                    author_hash TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    link_url TEXT,
                    asset_id INTEGER REFERENCES assets(id) ON DELETE SET NULL,
                    created_at TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    featured INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_contest_entries_track
                ON contest_entries(active, track_key, id);

                CREATE TABLE IF NOT EXISTS contest_cheers (
                    entry_id INTEGER NOT NULL REFERENCES contest_entries(id) ON DELETE CASCADE,
                    sender_hash TEXT NOT NULL,
                    cheer_day TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (entry_id, sender_hash, cheer_day)
                );

                CREATE TABLE IF NOT EXISTS mention_play_triggers (
                    message_hash TEXT PRIMARY KEY
                ) WITHOUT ROWID;

                CREATE TABLE IF NOT EXISTS contest_broadcasts (
                    chat_hash TEXT NOT NULL,
                    broadcast_key TEXT NOT NULL,
                    sent_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, broadcast_key)
                );

                CREATE TABLE IF NOT EXISTS milk_family_collection (
                    chat_hash TEXT NOT NULL,
                    user_hash TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    character TEXT NOT NULL,
                    draw_count INTEGER NOT NULL DEFAULT 1,
                    first_obtained_at TEXT NOT NULL,
                    last_obtained_at TEXT NOT NULL,
                    first_source TEXT NOT NULL DEFAULT 'blind_box',
                    PRIMARY KEY (chat_hash, user_hash, character)
                );

                CREATE INDEX IF NOT EXISTS idx_milk_family_collection_chat_char
                ON milk_family_collection(chat_hash, character);

                CREATE TABLE IF NOT EXISTS milk_family_blind_box_draws (
                    chat_hash TEXT NOT NULL,
                    user_hash TEXT NOT NULL,
                    draw_day TEXT NOT NULL,
                    character TEXT NOT NULL,
                    is_first_time INTEGER NOT NULL DEFAULT 0,
                    is_group_first INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, user_hash, draw_day)
                );

                CREATE TABLE IF NOT EXISTS milk_silhouette_rounds (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_hash TEXT NOT NULL,
                    character TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    winner_hash TEXT,
                    winner_name TEXT,
                    card_message_id TEXT,
                    puzzle_image_key TEXT NOT NULL DEFAULT '',
                    attempts_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    settled_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_milk_silhouette_rounds_chat_status
                ON milk_silhouette_rounds(chat_hash, status);

                CREATE TABLE IF NOT EXISTS milk_silhouette_scores (
                    chat_hash TEXT NOT NULL,
                    user_hash TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    score INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, user_hash)
                );

                CREATE TABLE IF NOT EXISTS milk_brawl_stats (
                    chat_hash TEXT NOT NULL,
                    user_hash TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    wins INTEGER NOT NULL DEFAULT 0,
                    losses INTEGER NOT NULL DEFAULT 0,
                    drumsticks INTEGER NOT NULL DEFAULT 5,
                    win_streak INTEGER NOT NULL DEFAULT 0,
                    best_streak INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, user_hash)
                );

                CREATE TABLE IF NOT EXISTS hall_of_fame_quotes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_hash TEXT NOT NULL,
                    entry_no INTEGER NOT NULL,
                    source_message_id TEXT,
                    author_id TEXT NOT NULL DEFAULT '',
                    author_hash TEXT NOT NULL,
                    author_name TEXT NOT NULL,
                    author_milk_name TEXT NOT NULL DEFAULT '',
                    quote_text TEXT NOT NULL,
                    roast_text TEXT NOT NULL,
                    nominator_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    created_day TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_hall_of_fame_chat
                ON hall_of_fame_quotes(chat_hash, entry_no DESC);

                -- 奶力 Plan 月度钱包：按不可逆 user_hash + 自然月持久化，支持后续货币系统扩展。
                CREATE TABLE IF NOT EXISTS milk_plan_wallets (
                    user_hash TEXT NOT NULL,
                    month_key TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    base_quota_cents INTEGER NOT NULL DEFAULT 5000,
                    base_spent_cents INTEGER NOT NULL DEFAULT 0,
                    booster_total_cents INTEGER NOT NULL DEFAULT 0,
                    booster_spent_cents INTEGER NOT NULL DEFAULT 0,
                    booster_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (user_hash, month_key)
                );

                -- 奶力 Plan 双式流水账本：order_id 唯一防重刷，金额统一以整数分（100 分 = 1 奶币）存储。
                CREATE TABLE IF NOT EXISTS milk_plan_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_id TEXT UNIQUE,
                    month_key TEXT NOT NULL,
                    chat_hash TEXT NOT NULL,
                    tx_type TEXT NOT NULL,
                    from_user_hash TEXT NOT NULL,
                    to_user_hash TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL,
                    subsidy_cny_cents INTEGER NOT NULL DEFAULT 0,
                    reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_milk_plan_ledger_month_chat
                ON milk_plan_ledger(month_key, chat_hash, id DESC);

                CREATE TABLE IF NOT EXISTS milk_red_packets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    packet_id TEXT NOT NULL UNIQUE,
                    month_key TEXT NOT NULL,
                    chat_hash TEXT NOT NULL,
                    sender_hash TEXT NOT NULL,
                    sender_name TEXT NOT NULL,
                    total_cents INTEGER NOT NULL,
                    remaining_cents INTEGER NOT NULL,
                    total_count INTEGER NOT NULL,
                    claimed_count INTEGER NOT NULL DEFAULT 0,
                    blessing TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL,
                    finished_at TEXT
                );

                CREATE TABLE IF NOT EXISTS milk_red_packet_claims (
                    packet_id TEXT NOT NULL,
                    claimer_hash TEXT NOT NULL,
                    claimer_name TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL,
                    claimed_at TEXT NOT NULL,
                    PRIMARY KEY (packet_id, claimer_hash)
                );

                CREATE TABLE IF NOT EXISTS holiday_greetings_sent (
                    chat_hash TEXT NOT NULL,
                    holiday_key TEXT NOT NULL,
                    sent_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, holiday_key)
                );

                -- 圣诞特别篇：赛博平安果互送与咬开记录
                CREATE TABLE IF NOT EXISTS christmas_apples (
                    apple_id TEXT PRIMARY KEY,
                    chat_hash TEXT NOT NULL,
                    season_year INTEGER NOT NULL,
                    sender_hash TEXT NOT NULL,
                    sender_name TEXT NOT NULL,
                    recipient_hash TEXT NOT NULL,
                    recipient_name TEXT NOT NULL,
                    blessing TEXT NOT NULL,
                    tier_code TEXT NOT NULL,
                    reward_cents INTEGER NOT NULL DEFAULT 0,
                    bite_quote TEXT NOT NULL DEFAULT '',
                    opened INTEGER NOT NULL DEFAULT 0,
                    egg_unlocked INTEGER NOT NULL DEFAULT 0,
                    created_date TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    opened_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_christmas_apples_chat_year
                    ON christmas_apples(chat_hash, season_year, created_at);
                CREATE INDEX IF NOT EXISTS idx_christmas_apples_sender_day
                    ON christmas_apples(chat_hash, sender_hash, created_date);
                CREATE INDEX IF NOT EXISTS idx_christmas_apples_recipient
                    ON christmas_apples(chat_hash, recipient_hash, opened);

                -- 圣诞特别篇：挂圣诞袜许愿与拆礼记录
                CREATE TABLE IF NOT EXISTS christmas_stockings (
                    chat_hash TEXT NOT NULL,
                    season_year INTEGER NOT NULL,
                    user_hash TEXT NOT NULL,
                    user_name TEXT NOT NULL,
                    wish TEXT NOT NULL,
                    opened INTEGER NOT NULL DEFAULT 0,
                    reward_cents INTEGER NOT NULL DEFAULT 0,
                    santa_reply TEXT NOT NULL DEFAULT '',
                    egg_unlocked INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    opened_at TEXT,
                    PRIMARY KEY (chat_hash, season_year, user_hash)
                );

                -- 奶蛙反伤甲：24 小时内抵挡并反弹一次打劫或黑称攻击。
                CREATE TABLE IF NOT EXISTS milk_shop_shields (
                    chat_hash TEXT NOT NULL,
                    user_hash TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, user_hash)
                );

                -- 临时黑称卡：生效期间机器人在群内所有奶力/小卖部卡片均称呼该黑称。
                CREATE TABLE IF NOT EXISTS milk_nick_curses (
                    chat_hash TEXT NOT NULL,
                    target_hash TEXT NOT NULL,
                    nickname TEXT NOT NULL,
                    caster_name TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (chat_hash, target_hash)
                );

                -- 鸡腿传球炸弹：随机引爆次数，安全传球每人 +$2，炸中倒霉蛋赔 $20。
                CREATE TABLE IF NOT EXISTS milk_bombs (
                    bomb_id TEXT PRIMARY KEY,
                    chat_hash TEXT NOT NULL,
                    starter_hash TEXT NOT NULL,
                    starter_name TEXT NOT NULL,
                    fuse_limit INTEGER NOT NULL,
                    pass_count INTEGER NOT NULL DEFAULT 0,
                    last_holder_hash TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    history_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );
                """
            )
            sil_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(milk_silhouette_rounds)"
                ).fetchall()
            }
            if "card_message_id" not in sil_columns:
                connection.execute(
                    "ALTER TABLE milk_silhouette_rounds ADD COLUMN card_message_id TEXT"
                )
            if "puzzle_image_key" not in sil_columns:
                connection.execute(
                    "ALTER TABLE milk_silhouette_rounds "
                    "ADD COLUMN puzzle_image_key TEXT NOT NULL DEFAULT ''"
                )
            if "attempts_json" not in sil_columns:
                connection.execute(
                    "ALTER TABLE milk_silhouette_rounds "
                    "ADD COLUMN attempts_json TEXT NOT NULL DEFAULT '[]'"
                )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_milk_silhouette_rounds_card "
                "ON milk_silhouette_rounds(card_message_id)"
            )
            sync_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(catalog_document_sync)"
                ).fetchall()
            }
            if "parent_block_id" not in sync_columns:
                connection.execute(
                    """
                    ALTER TABLE catalog_document_sync
                    ADD COLUMN parent_block_id TEXT
                    """
                )
            if "duplicate_of" not in sync_columns:
                connection.execute(
                    """
                    ALTER TABLE catalog_document_sync
                    ADD COLUMN duplicate_of TEXT
                    """
                )
            if "next_retry_at" not in sync_columns:
                connection.execute(
                    """
                    ALTER TABLE catalog_document_sync
                    ADD COLUMN next_retry_at TEXT
                    """
                )
            asset_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(assets)").fetchall()
            }
            if "phash" not in asset_columns:
                connection.execute("ALTER TABLE assets ADD COLUMN phash TEXT")
            if "discoverer_hash" not in asset_columns:
                connection.execute("ALTER TABLE assets ADD COLUMN discoverer_hash TEXT")
            if "discoverer_name" not in asset_columns:
                connection.execute("ALTER TABLE assets ADD COLUMN discoverer_name TEXT")
            if "description" not in asset_columns:
                connection.execute("ALTER TABLE assets ADD COLUMN description TEXT")
            if "description_source" not in asset_columns:
                connection.execute("ALTER TABLE assets ADD COLUMN description_source TEXT")
            if "description_updated_at" not in asset_columns:
                connection.execute("ALTER TABLE assets ADD COLUMN description_updated_at TEXT")
            if "asset_kind" not in asset_columns:
                connection.execute("ALTER TABLE assets ADD COLUMN asset_kind TEXT")
            if "description_status" not in asset_columns:
                connection.execute(
                    "ALTER TABLE assets ADD COLUMN description_status TEXT "
                    "NOT NULL DEFAULT 'pending'"
                )
            if "description_error" not in asset_columns:
                connection.execute("ALTER TABLE assets ADD COLUMN description_error TEXT")
            if "description_attempts" not in asset_columns:
                connection.execute(
                    "ALTER TABLE assets ADD COLUMN description_attempts INTEGER "
                    "NOT NULL DEFAULT 0"
                )
            stale_annotation_cutoff = (
                datetime.now(LOCAL_TIMEZONE) - timedelta(minutes=5)
            ).isoformat()
            connection.execute(
                """
                UPDATE assets
                SET description_status = CASE
                    WHEN description IS NOT NULL AND TRIM(description) != '' THEN 'ready'
                    WHEN description_status = 'processing'
                     AND (
                         description_updated_at IS NULL
                         OR description_updated_at < ?
                     ) THEN 'pending'
                    ELSE COALESCE(description_status, 'pending')
                END
                """,
                (stale_annotation_cutoff,),
            )
            now = datetime.now(LOCAL_TIMEZONE).isoformat()
            connection.executemany(
                """
                INSERT OR IGNORE INTO quote_entries (
                    source, source_id, speaker, text, tags, context,
                    source_url, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        quote.source,
                        quote.key,
                        quote.speaker,
                        quote.text,
                        json.dumps(quote.tags, ensure_ascii=False),
                        quote.context,
                        quote.source_url,
                        now,
                    )
                    for quote in ABSTRACT_QUOTES
                ],
            )
            chat_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(chat_targets)"
                ).fetchall()
            }
            if "active" not in chat_columns:
                connection.execute(
                    "ALTER TABLE chat_targets ADD COLUMN active INTEGER NOT NULL DEFAULT 1"
                )
            # 旧版本允许同昵称用户撞奶名：只调整重复组里较晚的记录，再建立唯一索引。
            # 迁移和多实例启动共用写锁，不会出现清理完重复、建索引前又插入重复的窗口。
            connection.commit()
            connection.execute("BEGIN IMMEDIATE")
            subscription_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(drift_bottle_subscriptions)")
            }
            if "enabled" not in subscription_columns:
                connection.execute(
                    "ALTER TABLE drift_bottle_subscriptions ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1"
                )
            name_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(milk_names)")
            }
            if "original_name_known" not in name_columns:
                connection.execute(
                    "ALTER TABLE milk_names ADD COLUMN "
                    "original_name_known INTEGER NOT NULL DEFAULT 1"
                )
                # 老版本只有两个固定兜底称呼，首次迁移时将它们标为待补昵称。
                connection.executemany(
                    "UPDATE milk_names SET original_name_known = 0 WHERE original_name = ?",
                    [(name,) for name in LEGACY_NAME_FALLBACKS],
                )
            connection.execute(
                """
                UPDATE milk_names SET
                    original_name = (
                        SELECT display_name FROM milk_family_members
                        WHERE user_hash = milk_names.user_hash
                    ),
                    original_name_known = 1
                WHERE original_name_known = 0 AND user_hash IN (
                    SELECT user_hash FROM milk_family_members
                    WHERE TRIM(COALESCE(display_name, '')) != ''
                    AND display_name NOT IN ('神秘奶友', '新朋友')
                )
                """
            )
            # 首次升级只能补回当前仍在库里的名字；旧版本覆盖掉的名字无从恢复。
            # 先占位再处理旧重复记录，修复产生的新名字也在同一写锁内占位。
            connection.execute(
                "INSERT OR IGNORE INTO milk_name_reservations (milk_name) "
                "SELECT milk_name FROM milk_names"
            )
            duplicates = connection.execute(
                """
                SELECT user_hash, milk_name FROM milk_names
                WHERE milk_name IN (
                    SELECT milk_name FROM milk_names GROUP BY milk_name HAVING COUNT(*) > 1
                )
                ORDER BY assigned_at, user_hash
                """
            ).fetchall()
            retained: set[str] = set()
            for row in duplicates:
                name = row["milk_name"]
                if name not in retained:
                    retained.add(name)
                    continue
                unique_name = self._available_milk_name(
                    connection, candidates=(), fallback_name=name
                )
                connection.execute(
                    "UPDATE milk_names SET milk_name = ? WHERE user_hash = ?",
                    (unique_name, row["user_hash"]),
                )
                connection.execute(
                    "INSERT INTO milk_name_reservations (milk_name) VALUES (?)",
                    (unique_name,),
                )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_milk_names_unique ON milk_names(milk_name)"
            )
        # 老库新增 phash 列后为存量图回填一次指纹，让稀有度统计立刻可用。
        self._backfill_phashes()

    def _backfill_phashes(self) -> None:
        """为还没算过感知指纹的图补算一次。解析不了的图写入空串占位，避免每次启动反复重试。"""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, file_name FROM assets WHERE phash IS NULL"
            ).fetchall()
            for row in rows:
                path = self.assets_dir / row["file_name"]
                try:
                    phash = try_content_hash(path.read_bytes())
                except OSError:
                    phash = None
                connection.execute(
                    "UPDATE assets SET phash = ? WHERE id = ?",
                    (phash or "", row["id"]),
                )

    @staticmethod
    def _image_suffix(image_bytes: bytes) -> str:
        with Image.open(io.BytesIO(image_bytes)) as image:
            image_format = image.format or ""
            image.verify()
        return FORMAT_SUFFIXES.get(image_format.upper(), ".bin")

    def _write_asset(self, image_bytes: bytes, digest: str) -> str:
        suffix = self._image_suffix(image_bytes)
        file_name = f"{digest}{suffix}"
        path = self.assets_dir / file_name
        if not path.exists():
            temporary = path.with_suffix(path.suffix + ".tmp")
            temporary.write_bytes(image_bytes)
            temporary.replace(path)
        return file_name

    def register_seed(self, image_bytes: bytes, label: str) -> AssetRecord:
        self._validate_label(label)
        digest = hashlib.sha256(image_bytes).hexdigest()
        file_name = self._write_asset(image_bytes, digest)
        phash = try_content_hash(image_bytes) or ""
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO assets (
                    sha256, label, confidence, file_name, first_seen_at,
                    first_seen_day, last_seen_at, seen_count, corrected, origin,
                    phash
                )
                VALUES (?, ?, 1.0, ?, ?, NULL, ?, 0, 1, 'seed', ?)
                ON CONFLICT(sha256) DO NOTHING
                """,
                (digest, label, file_name, now, now, phash),
            )
            row = connection.execute(
                "SELECT * FROM assets WHERE sha256 = ?",
                (digest,),
            ).fetchone()
        return self._asset_from_row(row)

    def record_observation(
        self,
        *,
        image_bytes: bytes,
        source_message_id: str,
        chat_id: str,
        chat_type: str,
        sender_id: str,
        predicted_label: str,
        confidence: float,
        accepted: bool,
        discoverer_name: str | None = None,
        promote_seed: bool = False,
        asset_kind: str | None = None,
    ) -> ObservationRecord:
        self._validate_label(predicted_label)
        now = datetime.now(LOCAL_TIMEZONE)
        now_iso = now.isoformat()
        day = now.date().isoformat()
        digest = hashlib.sha256(image_bytes).hexdigest()
        file_name = self._write_asset(image_bytes, digest)
        phash = try_content_hash(image_bytes) or ""
        chat_hash = self.identity_hash(chat_id)
        sender_hash = self.identity_hash(sender_id)
        final_label = predicted_label if accepted else "other"

        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO chat_targets (
                    chat_hash, chat_id, chat_type, last_seen_at
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_hash) DO UPDATE SET
                    chat_id = excluded.chat_id,
                    chat_type = excluded.chat_type,
                    last_seen_at = excluded.last_seen_at
                """,
                (chat_hash, chat_id, chat_type, now_iso),
            )
            existing_observation = connection.execute(
                """
                SELECT observations.id AS observation_id, assets.*
                FROM observations
                JOIN assets ON assets.id = observations.asset_id
                WHERE observations.source_message_id = ?
                """,
                (source_message_id,),
            ).fetchone()
            if existing_observation:
                return ObservationRecord(
                    id=existing_observation["observation_id"],
                    asset=self._asset_from_row(existing_observation),
                    is_new_asset=False,
                    is_new_observation=False,
                )

            existing_asset = connection.execute(
                "SELECT id FROM assets WHERE sha256 = ?",
                (digest,),
            ).fetchone()
            is_new_asset = existing_asset is None
            connection.execute(
                """
                INSERT INTO assets (
                    sha256, label, confidence, file_name, first_seen_at,
                    first_seen_day, last_seen_at, seen_count, corrected, origin,
                    phash, discoverer_hash, discoverer_name
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, 'collected', ?, ?, ?)
                ON CONFLICT(sha256) DO UPDATE SET
                    last_seen_at = excluded.last_seen_at,
                    seen_count = assets.seen_count + 1,
                    label = CASE
                        WHEN assets.corrected = 1 THEN assets.label
                        ELSE excluded.label
                    END,
                    confidence = CASE
                        WHEN assets.corrected = 1 THEN assets.confidence
                        ELSE excluded.confidence
                    END,
                    phash = CASE
                        WHEN assets.phash IS NULL OR assets.phash = ''
                        THEN excluded.phash
                        ELSE assets.phash
                    END,
                    -- 用户分享链接收录的图即使原来属于种子库，也要进入文档同步队列。
                    origin = CASE WHEN ? THEN 'collected' ELSE assets.origin END
                """,
                (
                    digest,
                    final_label,
                    confidence,
                    file_name,
                    now_iso,
                    day,
                    now_iso,
                    phash,
                    sender_hash,
                    discoverer_name,
                    int(promote_seed),
                ),
            )
            asset_row = connection.execute(
                "SELECT * FROM assets WHERE sha256 = ?",
                (digest,),
            ).fetchone()
            if asset_kind and not self._row_value(asset_row, "asset_kind"):
                connection.execute(
                    "UPDATE assets SET asset_kind = ? WHERE id = ?",
                    (asset_kind, asset_row["id"]),
                )
                asset_row = connection.execute(
                    "SELECT * FROM assets WHERE id = ?",
                    (asset_row["id"],),
                ).fetchone()
            final_label = asset_row["label"]
            cursor = connection.execute(
                """
                INSERT INTO observations (
                    source_message_id, asset_id, chat_hash, sender_hash,
                    predicted_label, final_label, confidence, accepted,
                    observed_at, observed_day
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_message_id,
                    asset_row["id"],
                    chat_hash,
                    sender_hash,
                    predicted_label,
                    final_label,
                    confidence,
                    int(accepted),
                    now_iso,
                    day,
                ),
            )
            observation_id = int(cursor.lastrowid)

        return ObservationRecord(
            id=observation_id,
            asset=self._asset_from_row(asset_row),
            is_new_asset=is_new_asset,
            is_new_observation=True,
        )

    def refresh_asset_predictions(
        self, predictions: list[tuple[str, str, float, bool]]
    ) -> dict[str, int]:
        """把新 CNN 的判定应用到存量图，不新增发图记录、不改人工确认标签。

        按图片 SHA 匹配，避免下载期间新增素材导致 ID 对错。最新观察保存本次
        模型候选，其余观察保留原候选；最终分类与图鉴一致，沿用人工纠正的
        统计口径。时间、出现次数、发送历史和首发信息均保留。
        """
        for _digest, label, confidence, _accepted in predictions:
            self._validate_label(label)
            if not 0 <= confidence <= 1:
                raise ValueError("Prediction confidence must be between 0 and 1")
        stats: Counter[str] = Counter(
            updated=0, reclassified=0, manual_preserved=0, missing=0
        )
        with self._connect() as connection:
            # 先拿写锁，再检查 corrected；群友同时纠正时不能在检查与更新之间被覆盖。
            connection.execute("BEGIN IMMEDIATE")
            for digest, label, confidence, accepted in predictions:
                asset = connection.execute(
                    "SELECT id, label, corrected FROM assets WHERE sha256 = ?", (digest,)
                ).fetchone()
                if asset is None:
                    stats.update(missing=1)
                    continue
                if asset["corrected"]:
                    stats.update(manual_preserved=1)
                    continue
                final_label = label if accepted else "other"
                connection.execute(
                    "UPDATE assets SET label = ?, confidence = ? WHERE id = ?",
                    (final_label, confidence, asset["id"]),
                )
                connection.execute(
                    """
                    UPDATE observations
                    SET predicted_label = ?, confidence = ?, accepted = ?
                    WHERE id = (SELECT MAX(id) FROM observations WHERE asset_id = ?)
                    """,
                    (label, confidence, int(accepted), asset["id"]),
                )
                connection.execute(
                    "UPDATE observations SET final_label = ? WHERE asset_id = ?",
                    (final_label, asset["id"]),
                )
                stats.update(updated=1)
                if asset["label"] != final_label:
                    stats.update(reclassified=1)
        return dict(stats)

    def attach_response(self, observation_id: int, response_message_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE observations
                SET response_message_id = ?
                WHERE id = ?
                """,
                (response_message_id, observation_id),
            )

    def _apply_label_correction(
        self,
        connection: sqlite3.Connection,
        observation: sqlite3.Row,
        label: str,
    ) -> CorrectionResult:
        connection.execute(
            """
            UPDATE assets
            SET label = ?, corrected = 1, confidence = 1.0
            WHERE id = ?
            """,
            (label, observation["asset_id"]),
        )
        connection.execute(
            """
            UPDATE observations
            SET final_label = ?
            WHERE asset_id = ?
            """,
            (label, observation["asset_id"]),
        )
        return CorrectionResult(
            observation_id=observation["id"],
            asset_id=observation["asset_id"],
            old_label=observation["label"],
            new_label=label,
            asset_path=self.assets_dir / observation["file_name"],
        )

    def correct_label(self, reference_message_id: str, label: str) -> CorrectionResult | None:
        self._validate_label(label)
        with self._connect() as connection:
            observation = connection.execute(
                """
                SELECT observations.id, observations.asset_id, assets.label, assets.file_name
                FROM observations
                JOIN assets ON assets.id = observations.asset_id
                WHERE observations.source_message_id = ?
                   OR observations.response_message_id = ?
                ORDER BY observations.id DESC
                LIMIT 1
                """,
                (reference_message_id, reference_message_id),
            ).fetchone()
            if not observation:
                return None
            return self._apply_label_correction(connection, observation, label)

    def correct_card_label(
        self,
        response_message_id: str,
        observation_id: int,
        label: str,
    ) -> CorrectionResult | None:
        """只纠正与当前卡片消息绑定的识别记录，避免回调值跨卡片误用。"""
        self._validate_label(label)
        with self._connect() as connection:
            observation = connection.execute(
                """
                SELECT observations.id, observations.asset_id, assets.label, assets.file_name
                FROM observations
                JOIN assets ON assets.id = observations.asset_id
                WHERE observations.id = ?
                  AND observations.response_message_id = ?
                LIMIT 1
                """,
                (observation_id, response_message_id),
            ).fetchone()
            if not observation:
                return None
            return self._apply_label_correction(connection, observation, label)

    def observation_by_id(self, observation_id: int) -> ObservationRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT assets.*, observations.id AS observation_id
                FROM observations
                JOIN assets ON assets.id = observations.asset_id
                WHERE observations.id = ?
                LIMIT 1
                """,
                (observation_id,),
            ).fetchone()
        if not row:
            return None
        return ObservationRecord(
            id=row["observation_id"],
            asset=self._asset_from_row(row),
            is_new_asset=False,
            is_new_observation=False,
        )

    _EXTERNAL_SAFE_SQL = (
        "(assets.origin = 'seed' OR EXISTS ("
        "SELECT 1 FROM observations AS ext_obs "
        "WHERE ext_obs.asset_id = assets.id "
        "AND (ext_obs.source_message_id LIKE 'bot:v1:qq:%' "
        "OR ext_obs.source_message_id LIKE '%:social:%')"
        "))"
    )

    def is_external_safe_asset(self, asset_id: int) -> bool:
        """判断素材是否允许发送到飞书以外的外部平台（排除仅来自飞书内部的图片与截图）。"""
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT 1 FROM assets WHERE id = ? AND {self._EXTERNAL_SAFE_SQL}",
                (asset_id,),
            ).fetchone()
        return row is not None

    def random_asset(
        self,
        label: str,
        *,
        exclude_sha256: str | None = None,
        external_only: bool = False,
    ) -> AssetRecord | None:
        self._validate_label(label)
        extra = f" AND {self._EXTERNAL_SAFE_SQL}" if external_only else ""
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM assets
                WHERE label = ?
                  AND (? IS NULL OR sha256 != ?)
                  {extra}
                """,
                (label, exclude_sha256, exclude_sha256),
            ).fetchall()
            if not rows and exclude_sha256:
                rows = connection.execute(
                    f"SELECT * FROM assets WHERE label = ?{extra}",
                    (label,),
                ).fetchall()
        return self._asset_from_row(secrets.choice(rows)) if rows else None

    def random_milk_asset(
        self,
        *,
        label: str | None = None,
        prefer_described: bool = False,
        external_only: bool = False,
    ) -> AssetRecord | None:
        """随机取一张奶龙或奶蛙图（含种子图）。

        未指定 label 时先在奶龙/奶蛙两类间等概率选一类再抽图；
        prefer_described=True 时优先从已有表情描述的图中抽取，没有再回退全量。
        external_only=True 时只允许发送对外安全的素材，排除飞书内部图片/截图。
        """
        labels = (label,) if label in {"nailong", "naiwa"} else ("nailong", "naiwa")
        extra = f" AND {self._EXTERNAL_SAFE_SQL}" if external_only else ""
        with self._connect() as connection:
            by_label: dict[str, list] = {}
            for item_label in labels:
                rows = []
                if prefer_described:
                    rows = connection.execute(
                        f"SELECT * FROM assets WHERE label = ? "
                        f"AND COALESCE(TRIM(description), '') != ''{extra}",
                        (item_label,),
                    ).fetchall()
                if not rows:
                    rows = connection.execute(
                        f"SELECT * FROM assets WHERE label = ?{extra}",
                        (item_label,),
                    ).fetchall()
                if rows:
                    by_label[item_label] = rows
            if not by_label:
                return None
            chosen_label = secrets.choice(sorted(by_label))
        return self._asset_from_row(secrets.choice(by_label[chosen_label]))

    def asset_for_reference(
        self,
        reference_id: str,
        *,
        external_only: bool = False,
    ) -> AssetRecord | None:
        """查找用户回复的原图、识别回复或机器人接龙图。"""
        extra = f" AND {self._EXTERNAL_SAFE_SQL}" if external_only else ""
        with self._connect() as connection:
            row = connection.execute(
                f"""
                SELECT assets.* FROM observations
                JOIN assets ON assets.id = observations.asset_id
                WHERE (observations.source_message_id = ?
                   OR observations.response_message_id = ?)
                  {extra}
                ORDER BY observations.id DESC LIMIT 1
                """,
                (reference_id, reference_id),
            ).fetchone()
            if row is None:
                row = connection.execute(
                    f"""
                    SELECT assets.* FROM chain_replies
                    JOIN assets ON assets.id = chain_replies.asset_id
                    WHERE chain_replies.response_message_id = ?
                      {extra}
                    ORDER BY chain_replies.id DESC LIMIT 1
                    """,
                    (reference_id,),
                ).fetchone()
        return self._asset_from_row(row) if row else None

    def set_asset_description(
        self,
        asset_id: int,
        description: str,
        *,
        source: str,
    ) -> AssetRecord | None:
        text = " ".join(description.split()).strip()
        if not text:
            raise ValueError("Sticker description must not be empty")
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE assets
                SET description = ?, description_source = ?, description_updated_at = ?,
                    description_status = 'ready', description_error = NULL
                WHERE id = ?
                """,
                (text, source, datetime.now(LOCAL_TIMEZONE).isoformat(), asset_id),
            )
            row = connection.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if row is None:
            return None
        self.export_sticker_quote_document()
        return self._asset_from_row(row)

    def claim_asset_description(self, asset_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE assets
                SET description_status = 'processing',
                    description_error = NULL,
                    description_attempts = description_attempts + 1,
                    description_updated_at = ?
                WHERE id = ?
                  AND (description IS NULL OR TRIM(description) = '')
                  AND description_status IN ('pending', 'failed')
                """,
                (datetime.now(LOCAL_TIMEZONE).isoformat(), asset_id),
            )
        return cursor.rowcount == 1

    def mark_asset_description_failed(
        self,
        asset_id: int,
        error: str,
        *,
        retryable: bool = True,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE assets
                SET description_status = ?,
                    description_error = ?,
                    description_updated_at = ?
                WHERE id = ?
                """,
                (
                    "failed" if retryable else "manual",
                    " ".join(error.split())[:500],
                    datetime.now(LOCAL_TIMEZONE).isoformat(),
                    asset_id,
                ),
            )

    def source_message_ids_for_asset(self, asset_id: int) -> list[str]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT source_message_id
                FROM observations
                WHERE asset_id = ?
                ORDER BY id DESC
                """,
                (asset_id,),
            ).fetchall()
        return [row["source_message_id"] for row in rows]

    def unannotated_assets(self, *, limit: int = 20) -> list[AssetRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM assets
                WHERE (label IN ('nailong', 'naiwa') OR asset_kind = 'sticker')
                  AND (description IS NULL OR TRIM(description) = '')
                  AND description_status IN ('pending', 'failed')
                ORDER BY CASE WHEN origin = 'collected' THEN 0 ELSE 1 END, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [self._asset_from_row(row) for row in rows]

    def annotation_stats(self) -> dict[str, int]:
        counts = {
            "pending": 0,
            "processing": 0,
            "ready": 0,
            "failed": 0,
            "manual": 0,
        }
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT description_status, COUNT(*) AS count
                FROM assets
                WHERE label IN ('nailong', 'naiwa') OR asset_kind = 'sticker'
                GROUP BY description_status
                """
            ).fetchall()
        for row in rows:
            status = row["description_status"] or "pending"
            if status in counts:
                counts[status] = int(row["count"])
        counts["total"] = sum(counts.values())
        return counts

    @staticmethod
    def _normalize_sticker_query(value: str) -> str:
        normalized = re.sub(r"[\W_]+", "", value.casefold())
        for filler in ("来一张", "找一张", "给我", "表情包", "表情", "图片"):
            normalized = normalized.replace(filler, "")
        return normalized

    def search_assets(
        self,
        query: str,
        *,
        limit: int = 5,
        labels: tuple[str, ...] | None = None,
        refinement: str = "",
        external_only: bool = False,
    ) -> list[AssetRecord]:
        normalized_query = self._normalize_sticker_query(query)
        if not normalized_query:
            return []
        clauses = ["description IS NOT NULL", "TRIM(description) != ''"]
        values: list[object] = []
        if labels:
            clauses.append("label IN (" + ",".join("?" for _ in labels) + ")")
            values.extend(labels)
        if external_only:
            clauses.append(self._EXTERNAL_SAFE_SQL)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM assets WHERE " + " AND ".join(clauses),
                values,
            ).fetchall()
        assets = {
            asset.id: asset for row in rows
            if (asset := self._asset_from_row(row)).path.is_file()
        }
        ranked = rank_documents(query, [
            SearchDocument(asset.id, asset.description or "", asset.label)
            for asset in assets.values()
        ], refinement=refinement)
        return [assets[asset_id] for asset_id in ranked[:max(0, limit)]]

    def sticker_asset(
        self,
        asset_id: int,
        *,
        external_only: bool = False,
    ) -> AssetRecord | None:
        extra = f" AND {self._EXTERNAL_SAFE_SQL}" if external_only else ""
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT * FROM assets WHERE id = ?{extra}",
                (asset_id,),
            ).fetchone()
        return self._asset_from_row(row) if row else None

    def set_sticker_favorite(
        self, *, chat_id: str, sender_id: str, asset_id: int, favorite: bool = True,
    ) -> bool:
        identity = (self.identity_hash(chat_id), self.identity_hash(sender_id), asset_id)
        with self._connect() as connection:
            if favorite:
                cursor = connection.execute(
                    """INSERT OR IGNORE INTO sticker_favorites
                    (chat_hash, sender_hash, asset_id, created_at)
                    SELECT ?, ?, id, ? FROM assets WHERE id = ?""",
                    (*identity[:2], datetime.now(LOCAL_TIMEZONE).isoformat(), asset_id),
                )
            else:
                cursor = connection.execute(
                    "DELETE FROM sticker_favorites WHERE chat_hash = ? AND sender_hash = ? "
                    "AND asset_id = ?", identity,
                )
        return cursor.rowcount == 1

    def favorite_stickers(
        self,
        *,
        chat_id: str,
        sender_id: str,
        page: int = 1,
        page_size: int = 8,
        external_only: bool = False,
    ) -> tuple[list[AssetRecord], int]:
        if page < 1 or page_size < 1:
            raise ValueError("Favorite page and size must be positive")
        identity = (self.identity_hash(chat_id), self.identity_hash(sender_id))
        extra = f" AND {self._EXTERNAL_SAFE_SQL}" if external_only else ""
        with self._connect() as connection:
            total = connection.execute(
                f"""SELECT COUNT(*) FROM sticker_favorites AS favorites
                JOIN assets ON assets.id = favorites.asset_id
                WHERE favorites.chat_hash = ? AND favorites.sender_hash = ?{extra}""",
                identity,
            ).fetchone()[0]
            rows = connection.execute(
                f"""SELECT assets.* FROM sticker_favorites AS favorites
                JOIN assets ON assets.id = favorites.asset_id
                WHERE favorites.chat_hash = ? AND favorites.sender_hash = ?{extra}
                ORDER BY favorites.created_at DESC, favorites.asset_id DESC LIMIT ? OFFSET ?""",
                (*identity, page_size, (page - 1) * page_size),
            ).fetchall()
        return [self._asset_from_row(row) for row in rows], total

    def favorite_sticker(
        self,
        *,
        chat_id: str,
        sender_id: str,
        asset_id: int,
        external_only: bool = False,
    ) -> AssetRecord | None:
        extra = f" AND {self._EXTERNAL_SAFE_SQL}" if external_only else ""
        with self._connect() as connection:
            row = connection.execute(
                f"""SELECT assets.* FROM sticker_favorites AS favorites
                JOIN assets ON assets.id = favorites.asset_id
                WHERE favorites.chat_hash = ? AND favorites.sender_hash = ?
                    AND favorites.asset_id = ?{extra}""",
                (self.identity_hash(chat_id), self.identity_hash(sender_id), asset_id),
            ).fetchone()
        return self._asset_from_row(row) if row else None

    def reject_sticker_result(
        self, *, chat_id: str, sender_id: str, query_key: str, asset_id: int,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO sticker_search_feedback
                (chat_hash, sender_hash, query_key, asset_id, created_at)
                SELECT ?, ?, ?, id, ? FROM assets WHERE id = ?""",
                (self.identity_hash(chat_id), self.identity_hash(sender_id), query_key,
                 datetime.now(LOCAL_TIMEZONE).isoformat(), asset_id),
            )

    def rejected_sticker_results(
        self, *, chat_id: str, sender_id: str, query_key: str,
    ) -> set[int]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT asset_id FROM sticker_search_feedback
                WHERE chat_hash = ? AND sender_hash = ? AND query_key = ?""",
                (self.identity_hash(chat_id), self.identity_hash(sender_id), query_key),
            ).fetchall()
        return {row["asset_id"] for row in rows}

    def contextual_milk_asset(
        self,
        context: str,
        *,
        external_only: bool = False,
    ) -> AssetRecord | None:
        matches = self.search_assets(
            context,
            limit=5,
            labels=("nailong", "naiwa"),
            external_only=external_only,
        )
        if matches:
            return secrets.choice(matches[:3])
        return self.random_milk_asset(external_only=external_only)

    def replace_meme_knowledge(
        self,
        *,
        source: str,
        memes: list[dict[str, object]],
        quotes: list[dict[str, object]],
    ) -> None:
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DELETE FROM meme_entries WHERE source = ?", (source,))
            connection.executemany(
                """
                INSERT INTO meme_entries (
                    source, source_id, title, aliases, summary,
                    usage_scenario, source_url, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        source,
                        str(item["source_id"]),
                        str(item["title"]),
                        json.dumps(item.get("aliases") or [], ensure_ascii=False),
                        str(item.get("summary") or ""),
                        str(item.get("usage_scenario") or ""),
                        str(item.get("source_url") or "") or None,
                        now,
                    )
                    for item in memes
                ],
            )
            connection.execute(
                "DELETE FROM quote_entries WHERE source = ?",
                (source,),
            )
            connection.executemany(
                """
                INSERT INTO quote_entries (
                    source, source_id, speaker, text, tags, context,
                    source_url, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        source,
                        str(item["source_id"]),
                        str(item["speaker"]),
                        str(item["text"]),
                        json.dumps(item.get("tags") or [], ensure_ascii=False),
                        str(item.get("context") or ""),
                        str(item.get("source_url") or "") or None,
                        now,
                    )
                    for item in quotes
                ],
            )
        self.export_sticker_quote_document()

    def upsert_meme_entries(
        self,
        *,
        source: str,
        memes: list[dict[str, object]],
    ) -> None:
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            connection.executemany(
                """
                INSERT INTO meme_entries (
                    source, source_id, title, aliases, summary,
                    usage_scenario, source_url, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, source_id) DO UPDATE SET
                    title = excluded.title,
                    aliases = excluded.aliases,
                    summary = excluded.summary,
                    usage_scenario = excluded.usage_scenario,
                    source_url = excluded.source_url,
                    updated_at = excluded.updated_at
                """,
                [
                    (
                        source,
                        str(item["source_id"]),
                        str(item["title"]),
                        json.dumps(item.get("aliases") or [], ensure_ascii=False),
                        str(item.get("summary") or ""),
                        str(item.get("usage_scenario") or ""),
                        str(item.get("source_url") or "") or None,
                        now,
                    )
                    for item in memes
                ],
            )

    def search_memes(self, query: str, *, limit: int = 5) -> list[MemeRecord]:
        normalized_query = self._normalize_sticker_query(query)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM meme_entries ORDER BY updated_at DESC, id DESC"
            ).fetchall()
        if not normalized_query:
            return [self._meme_from_row(row) for row in rows[:limit]]
        ranked = []
        for row in rows:
            aliases = tuple(json.loads(row["aliases"] or "[]"))
            candidate = " ".join((
                row["title"],
                *aliases,
                row["summary"],
                row["usage_scenario"],
            ))
            normalized_candidate = self._normalize_sticker_query(candidate)
            ratio = SequenceMatcher(
                None,
                normalized_query,
                normalized_candidate,
                autojunk=False,
            ).ratio()
            contains = normalized_query in normalized_candidate
            if contains or ratio >= 0.12:
                ranked.append(((contains, ratio), self._meme_from_row(row)))
        ranked.sort(key=lambda item: item[0], reverse=True)
        return [record for _score, record in ranked[:limit]]

    def meme_name_materials(self, *, limit: int = 60) -> tuple[str, ...]:
        """只给自动赐名返回适合主动二创的梗标题，不影响用户主动查梗。"""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT title, aliases, summary FROM meme_entries WHERE source = 'cnmeme' "
                "ORDER BY updated_at DESC, id DESC LIMIT ?",
                (max(1, min(limit, 200)),),
            ).fetchall()
        return tuple(dict.fromkeys(
            row["title"].strip()
            for row in rows
            if safe_for_auto_remix(
                row["title"],
                f"{row['summary']} {' '.join(json.loads(row['aliases'] or '[]'))}",
            )
        ))

    def random_quote(self, query: str = "") -> QuoteRecord | None:
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM quote_entries").fetchall()
        if not rows:
            return None
        if not query.strip():
            return self._quote_from_row(secrets.choice(rows))
        normalized_query = self._normalize_sticker_query(query)
        ranked = []
        for row in rows:
            candidate = " ".join((
                row["speaker"],
                row["text"],
                row["context"],
                " ".join(json.loads(row["tags"] or "[]")),
            ))
            normalized_candidate = self._normalize_sticker_query(candidate)
            ratio = SequenceMatcher(
                None,
                normalized_query,
                normalized_candidate,
                autojunk=False,
            ).ratio()
            contains = normalized_query in normalized_candidate
            overlaps = bool(set(normalized_query) & set(normalized_candidate))
            if contains or overlaps or ratio >= 0.12:
                ranked.append(((contains, ratio), row))
        if not ranked:
            return None
        ranked.sort(key=lambda item: item[0], reverse=True)
        candidates = [row for _score, row in ranked[:5]]
        return self._quote_from_row(secrets.choice(candidates))

    def daily_quote(
        self, *, chat_id: str, sender_id: str, day: str, character: str,
    ) -> QuoteRecord | None:
        day = date.fromisoformat(day).isoformat()
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM quote_entries").fetchall()
        if not rows:
            return None
        if character == "奶蛙":
            naiwa_rows = [
                row for row in rows if "奶蛙" in json.loads(row["tags"] or "[]")
            ]
            rows = naiwa_rows or rows
        identity = ":".join((
            self.identity_hash(chat_id),
            self.identity_hash(sender_id),
            day,
            character,
        ))
        row = min(
            rows,
            key=lambda candidate: hashlib.sha256(
                f"{identity}:{candidate['source']}:{candidate['source_id']}".encode("utf-8")
            ).digest(),
        )
        return self._quote_from_row(row)

    def quote_stats(self) -> dict[str, int]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT source, COUNT(*) AS count FROM quote_entries GROUP BY source"
            ).fetchall()
        result = {row["source"]: int(row["count"]) for row in rows}
        result["total"] = sum(result.values())
        return result

    def export_sticker_quote_document(self) -> Path:
        """把可检索描述同步成一份可直接查看和备份的 Markdown 语录档案。"""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, label, file_name, description, description_source,
                       discoverer_name, first_seen_at
                FROM assets
                WHERE description IS NOT NULL AND TRIM(description) != ''
                ORDER BY id DESC
                """
            ).fetchall()
            quote_rows = connection.execute(
                """
                SELECT source, speaker, text, context, source_url
                FROM quote_entries
                ORDER BY source, id
                """
            ).fetchall()
        lines = [
            "# 表情语录档案",
            "",
            f"更新时间：{datetime.now(LOCAL_TIMEZONE).strftime('%Y-%m-%d %H:%M:%S')}",
            "",
        ]
        for row in rows:
            lines.extend([
                f"## 图鉴 #{row['id']:04d}",
                "",
                f"![图鉴 #{row['id']:04d}](assets/{row['file_name']})",
                "",
                f"- 分类：{row['label']}",
                f"- 描述：{row['description']}",
                f"- 标注来源：{row['description_source'] or '未知'}",
                f"- 首发：{row['discoverer_name'] or '未记录'}",
                f"- 收录时间：{row['first_seen_at']}",
                "",
            ])
        lines.extend(["# 随机语录", ""])
        for row in quote_rows:
            lines.extend([
                f"> {row['text']}",
                "",
                f"来源人物：{row['speaker']}  ",
                f"适用语境：{row['context'] or '通用'}  ",
                f"数据来源：{row['source_url'] or row['source']}",
                "",
            ])
        target = self.state_dir / "表情语录档案.md"
        temporary = target.with_name(
            f".{target.name}.{secrets.token_hex(4)}.tmp"
        )
        try:
            temporary.write_text("\n".join(lines), encoding="utf-8")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        return target

    def record_milk_family_member(
        self,
        user_id: str,
        *,
        display_name: str | None = None,
        chat_id: str | None = None,
    ) -> None:
        """登记一位发过消息的奶家人，保留最早和最近被见到的时间。

        用户标识只以哈希形式落库。昵称是展示用快照，不拿空值覆盖已有昵称。
        """
        if not user_id:
            return
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        name = (display_name.strip() or None) if display_name else None
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO milk_family_members (
                    user_hash, display_name, first_seen_at, last_seen_at
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_hash) DO UPDATE SET
                    display_name = COALESCE(excluded.display_name, display_name),
                    last_seen_at = excluded.last_seen_at
                """,
                (self.identity_hash(user_id), name, now, now),
            )
            if name:
                self._fill_original_name(connection, self.identity_hash(user_id), name)
            if chat_id:
                connection.execute(
                    "INSERT OR IGNORE INTO milk_group_members (chat_hash, user_hash) VALUES (?, ?)",
                    (self.identity_hash(chat_id), self.identity_hash(user_id)),
                )

    def record_milk_family_members(
        self,
        members: list[tuple[str, str | None]],
        *, chat_id: str | None = None,
    ) -> int:
        """批量登记群成员，返回实际写入的非空用户数。"""
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        rows = [
            (
                self.identity_hash(user_id),
                (display_name.strip() or None) if display_name else None,
                now,
                now,
            )
            for user_id, display_name in members
            if user_id
        ]
        if not rows:
            return 0
        with self._connect() as connection:
            connection.executemany(
                """
                INSERT INTO milk_family_members (
                    user_hash, display_name, first_seen_at, last_seen_at
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_hash) DO UPDATE SET
                    display_name = COALESCE(excluded.display_name, display_name),
                    last_seen_at = excluded.last_seen_at
                """,
                rows,
            )
            for digest, name, _, _ in rows:
                if name:
                    self._fill_original_name(connection, digest, name)
            if chat_id:
                connection.executemany(
                    "INSERT OR IGNORE INTO milk_group_members (chat_hash, user_hash) VALUES (?, ?)",
                    [(self.identity_hash(chat_id), row[0]) for row in rows],
                )
        return len(rows)

    def daily_milk_pair(
        self, chat_id: str, user_id: str, *,
        name_options: Callable[[str], Iterable[str]], reroll: bool = False,
    ) -> dict | None:
        """每天固定一位群友；写锁内完成抽取和换人，每天只可成功换一次。"""
        chat_hash, user_hash = self.identity_hash(chat_id), self.identity_hash(user_id)
        day = datetime.now(LOCAL_TIMEZONE).date().isoformat()
        key = (chat_hash, user_hash, day)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM milk_daily_pairs WHERE chat_hash = ? AND user_hash = ? AND pair_day = ?",
                key,
            ).fetchone()
            notice = ""
            if reroll and existing is None:
                notice = "先给你抽今天的搭子，想换可以再发「配对换一个」。"
            if reroll and existing is not None and existing["rerolled"]:
                notice = "今天已经换过一次啦，明天再换吧。"
            if existing is None or (reroll and not existing["rerolled"]):
                requester = connection.execute(
                    """
                    SELECT m.display_name, n.milk_name
                    FROM milk_family_members m
                    LEFT JOIN milk_names n ON n.user_hash = m.user_hash
                    WHERE m.user_hash = ?
                    """,
                    (user_hash,),
                ).fetchone()
                candidates = connection.execute(
                    """
                    SELECT g.user_hash, m.display_name, n.milk_name
                    FROM milk_group_members g
                    JOIN milk_family_members m ON m.user_hash = g.user_hash
                    LEFT JOIN milk_names n ON n.user_hash = g.user_hash
                    WHERE g.chat_hash = ? AND g.user_hash != ? AND g.user_hash != ?
                    """,
                    (chat_hash, user_hash, existing["partner_hash"] if existing else ""),
                ).fetchall()
                if candidates:
                    partner, compatibility = choose_relevant_milk_partner(
                        requester["display_name"] if requester else None,
                        requester["milk_name"] if requester else None,
                        [
                            (row, row["display_name"], row["milk_name"])
                            for row in candidates
                        ],
                    )
                    original = partner["display_name"] or "神秘奶友"
                    assigned = connection.execute(
                        "SELECT 1 FROM milk_names WHERE user_hash = ?", (partner["user_hash"],),
                    ).fetchone()
                    if assigned is None:
                        name = self._available_milk_name(
                            connection, candidates=name_options(original), fallback_name="奶友",
                        )
                        connection.execute(
                            "INSERT INTO milk_name_reservations (milk_name) VALUES (?)", (name,),
                        )
                        connection.execute(
                            "INSERT INTO milk_names "
                            "(user_hash, original_name, milk_name, assigned_at, original_name_known) "
                            "VALUES (?, ?, ?, ?, ?)",
                            (partner["user_hash"], original, name,
                             datetime.now(LOCAL_TIMEZONE).isoformat(), bool(partner["display_name"])),
                        )
                    connection.execute(
                        "INSERT OR REPLACE INTO milk_daily_pairs VALUES (?, ?, ?, ?, ?, ?)",
                        (*key, partner["user_hash"], compatibility, int(existing is not None)),
                    )
                elif existing is None:
                    return None
                else:
                    notice = "本群没有其他可换的奶家人，这次不消耗换人次数。"
            row = connection.execute(
                """
                SELECT p.*, n.milk_name AS partner_name, g.avatar
                FROM milk_daily_pairs p JOIN milk_names n ON n.user_hash = p.partner_hash
                JOIN milk_group_members g ON g.chat_hash = p.chat_hash AND g.user_hash = p.partner_hash
                WHERE p.chat_hash = ? AND p.user_hash = ? AND p.pair_day = ?
                """, key,
            ).fetchone()
            return {**dict(row), "notice": notice} if row else None

    def _resolve_milk_labels(
        self,
        connection: sqlite3.Connection,
        user_hashes: Iterable[str],
    ) -> dict[str, tuple[str, str | None, str | None]]:
        """批量解析 user_hash -> (展示用奶名, display_name, milk_name)。"""
        unique = tuple(dict.fromkeys(h for h in user_hashes if h))
        if not unique:
            return {}
        placeholders = ",".join("?" for _ in unique)
        rows = connection.execute(
            f"""
            SELECT u.user_hash, m.display_name, n.milk_name
            FROM (
                SELECT user_hash FROM milk_family_members WHERE user_hash IN ({placeholders})
                UNION
                SELECT user_hash FROM milk_names WHERE user_hash IN ({placeholders})
            ) u
            LEFT JOIN milk_family_members m ON m.user_hash = u.user_hash
            LEFT JOIN milk_names n ON n.user_hash = u.user_hash
            """,
            (*unique, *unique),
        ).fetchall()
        resolved: dict[str, tuple[str, str | None, str | None]] = {}
        for row in rows:
            milk_name = row["milk_name"]
            display_name = row["display_name"]
            label = milk_name or display_name or "神秘奶友"
            resolved[row["user_hash"]] = (label, display_name, milk_name)
        return resolved

    def milk_pair_leaderboard(self, chat_id: str, *, limit: int = 8) -> dict:
        """汇总本群历史奶家人配对，输出 CP 榜与群内趣味称号。"""
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT user_hash, partner_hash, pair_day, compatibility
                FROM milk_daily_pairs
                WHERE chat_hash = ?
                ORDER BY pair_day DESC
                """,
                (chat_hash,),
            ).fetchall()
            if not rows:
                return {
                    "total_records": 0,
                    "top_pairs": [],
                    "most_varied": None,
                    "most_loyal": None,
                }

            pair_stats: dict[tuple[str, str], dict] = {}
            day_directions: dict[tuple[str, str, str], set[tuple[str, str]]] = {}
            user_partners: dict[str, Counter[str]] = {}
            involved: set[str] = set()

            for row in rows:
                u = row["user_hash"]
                p = row["partner_hash"]
                day = row["pair_day"]
                comp = int(row["compatibility"])
                involved.add(u)
                involved.add(p)
                a, b = (u, p) if u <= p else (p, u)
                bucket = pair_stats.setdefault(
                    (a, b),
                    {
                        "pair_count": 0,
                        "comp_sum": 0,
                        "max_compatibility": 0,
                        "last_day": day,
                        "mutual_days": 0,
                    },
                )
                bucket["pair_count"] += 1
                bucket["comp_sum"] += comp
                bucket["max_compatibility"] = max(bucket["max_compatibility"], comp)
                if day > bucket["last_day"]:
                    bucket["last_day"] = day
                day_directions.setdefault((day, a, b), set()).add((u, p))
                user_partners.setdefault(u, Counter())[p] += 1

            for (_day, a, b), dirs in day_directions.items():
                if len(dirs) >= 2:
                    pair_stats[(a, b)]["mutual_days"] += 1

            labels = self._resolve_milk_labels(connection, involved)
            name_of = lambda h: labels.get(h, ("神秘奶友", None, None))[0]

            ranked_pairs = sorted(
                pair_stats.items(),
                key=lambda item: (
                    item[1]["mutual_days"],
                    item[1]["pair_count"],
                    item[1]["comp_sum"] / item[1]["pair_count"],
                    item[1]["max_compatibility"],
                ),
                reverse=True,
            )[:limit]
            top_pairs = [
                {
                    "left_hash": a,
                    "right_hash": b,
                    "left_name": name_of(a),
                    "right_name": name_of(b),
                    "pair_count": stats["pair_count"],
                    "mutual_days": stats["mutual_days"],
                    "avg_compatibility": round(stats["comp_sum"] / stats["pair_count"]),
                    "max_compatibility": stats["max_compatibility"],
                    "last_day": stats["last_day"],
                }
                for (a, b), stats in ranked_pairs
            ]

            most_varied = None
            most_loyal = None
            varied_candidates = [
                (len(counter), sum(counter.values()), u)
                for u, counter in user_partners.items()
                if len(counter) >= 2
            ]
            if varied_candidates:
                distinct_cnt, total_cnt, u_hash = max(varied_candidates)
                most_varied = {
                    "user_hash": u_hash,
                    "name": name_of(u_hash),
                    "distinct_partners": distinct_cnt,
                    "total_pairs": total_cnt,
                }

            loyal_candidates = []
            for u, counter in user_partners.items():
                total_cnt = sum(counter.values())
                if total_cnt < 2:
                    continue
                top_partner, top_cnt = counter.most_common(1)[0]
                if top_cnt < 2:
                    continue
                loyal_candidates.append((top_cnt / total_cnt, top_cnt, u, top_partner))
            if loyal_candidates:
                ratio, top_cnt, u_hash, partner_hash = max(loyal_candidates)
                most_loyal = {
                    "user_hash": u_hash,
                    "name": name_of(u_hash),
                    "partner_name": name_of(partner_hash),
                    "pair_count": top_cnt,
                    "ratio_percent": round(ratio * 100),
                }

            return {
                "total_records": len(rows),
                "top_pairs": top_pairs,
                "most_varied": most_varied,
                "most_loyal": most_loyal,
            }

    def milk_pair_affinity(
        self,
        chat_id: str,
        user_id: str,
        target_user_id: str,
    ) -> dict:
        """查询本群两位奶家人的历史配对与名字缘分。"""
        chat_hash = self.identity_hash(chat_id)
        u_hash = self.identity_hash(user_id)
        t_hash = self.identity_hash(target_user_id)
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT user_hash, partner_hash, pair_day, compatibility
                FROM milk_daily_pairs
                WHERE chat_hash = ?
                  AND ((user_hash = ? AND partner_hash = ?)
                    OR (user_hash = ? AND partner_hash = ?))
                ORDER BY pair_day DESC
                """,
                (chat_hash, u_hash, t_hash, t_hash, u_hash),
            ).fetchall()
            labels = self._resolve_milk_labels(connection, (u_hash, t_hash))

        u_label, u_disp, u_milk = labels.get(u_hash, ("你", None, None))
        t_label, t_disp, t_milk = labels.get(t_hash, ("神秘奶友", None, None))

        a_to_b = sum(1 for r in rows if r["user_hash"] == u_hash)
        b_to_a = sum(1 for r in rows if r["user_hash"] == t_hash)
        day_sets: dict[str, set[str]] = {}
        for r in rows:
            day_sets.setdefault(r["pair_day"], set()).add(r["user_hash"])
        mutual_days = sum(1 for users in day_sets.values() if len(users) >= 2)
        total_pairs = len(rows)
        avg_comp = round(sum(int(r["compatibility"]) for r in rows) / total_pairs) if total_pairs else 0
        max_comp = max((int(r["compatibility"]) for r in rows), default=0)
        last_day = rows[0]["pair_day"] if rows else None
        relevance = milk_pair_relevance(u_disp, u_milk, t_disp, t_milk)
        tier = milk_relationship_tier(
            total_pairs=total_pairs,
            mutual_days=mutual_days,
            avg_compatibility=avg_comp,
            relevance_score=relevance,
        )
        return {
            "user_name": u_label,
            "target_name": t_label,
            "total_pairs": total_pairs,
            "a_to_b": a_to_b,
            "b_to_a": b_to_a,
            "mutual_days": mutual_days,
            "avg_compatibility": avg_comp,
            "max_compatibility": max_comp,
            "last_day": last_day,
            "relevance_percent": round(relevance * 100),
            "tier": tier,
        }

    def milk_family_genealogy(
        self,
        chat_id: str,
        user_id: str,
        *,
        limit: int = 6,
    ) -> dict:
        """查询个人在本群的奶族谱：最常配对的搭子与最常抽到自己的人。"""
        chat_hash = self.identity_hash(chat_id)
        u_hash = self.identity_hash(user_id)
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT user_hash, partner_hash, pair_day, compatibility
                FROM milk_daily_pairs
                WHERE chat_hash = ? AND (user_hash = ? OR partner_hash = ?)
                ORDER BY pair_day DESC
                """,
                (chat_hash, u_hash, u_hash),
            ).fetchall()
            if not rows:
                labels = self._resolve_milk_labels(connection, (u_hash,))
                return {
                    "user_name": labels.get(u_hash, ("你", None, None))[0],
                    "total_records": 0,
                    "distinct_partners": 0,
                    "partners": [],
                    "top_admirer": None,
                }

            partner_stats: dict[str, dict] = {}
            day_dirs: dict[tuple[str, str], set[str]] = {}
            admirer_counts: Counter[str] = Counter()
            involved: set[str] = {u_hash}

            for row in rows:
                other = row["partner_hash"] if row["user_hash"] == u_hash else row["user_hash"]
                involved.add(other)
                bucket = partner_stats.setdefault(
                    other,
                    {
                        "pair_count": 0,
                        "comp_sum": 0,
                        "max_compatibility": 0,
                        "mutual_days": 0,
                        "last_day": row["pair_day"],
                    },
                )
                bucket["pair_count"] += 1
                comp = int(row["compatibility"])
                bucket["comp_sum"] += comp
                bucket["max_compatibility"] = max(bucket["max_compatibility"], comp)
                if row["pair_day"] > bucket["last_day"]:
                    bucket["last_day"] = row["pair_day"]
                day_dirs.setdefault((row["pair_day"], other), set()).add(row["user_hash"])
                if row["partner_hash"] == u_hash:
                    admirer_counts[row["user_hash"]] += 1

            for (_day, other), users in day_dirs.items():
                if len(users) >= 2:
                    partner_stats[other]["mutual_days"] += 1

            labels = self._resolve_milk_labels(connection, involved)
            name_of = lambda h: labels.get(h, ("神秘奶友", None, None))[0]

            ranked = sorted(
                partner_stats.items(),
                key=lambda item: (
                    item[1]["mutual_days"],
                    item[1]["pair_count"],
                    item[1]["comp_sum"] / item[1]["pair_count"],
                ),
                reverse=True,
            )[:limit]
            partners = [
                {
                    "partner_hash": other,
                    "partner_name": name_of(other),
                    "pair_count": stats["pair_count"],
                    "mutual_days": stats["mutual_days"],
                    "avg_compatibility": round(stats["comp_sum"] / stats["pair_count"]),
                    "max_compatibility": stats["max_compatibility"],
                    "last_day": stats["last_day"],
                }
                for other, stats in ranked
            ]
            top_admirer = None
            if admirer_counts:
                admirer_hash, count = admirer_counts.most_common(1)[0]
                top_admirer = {
                    "user_hash": admirer_hash,
                    "name": name_of(admirer_hash),
                    "count": count,
                }
            return {
                "user_name": name_of(u_hash),
                "total_records": len(rows),
                "distinct_partners": len(partner_stats),
                "partners": partners,
                "top_admirer": top_admirer,
            }

    def save_milk_member_avatar(self, chat_id: str, user_hash: str, avatar: bytes) -> None:
        """缓存头像原图，不把带用户标识的头像地址落库。"""
        with self._connect() as connection:
            connection.execute(
                "UPDATE milk_group_members SET avatar = ? WHERE chat_hash = ? AND user_hash = ?",
                (avatar, self.identity_hash(chat_id), user_hash),
            )

    def remember_milk_family_names(self, members: list[tuple[str, str | None]]) -> None:
        """@ 显示名只补已有成员资料，不把“被提及”当作本人发言或认领奶家人。"""
        with self._connect() as connection:
            for user_id, display_name in members:
                name = display_name.strip() if display_name else ""
                if not user_id or not name:
                    continue
                digest = self.identity_hash(user_id)
                connection.execute(
                    "UPDATE milk_family_members SET display_name = ? WHERE user_hash = ?",
                    (name, digest),
                )
                self._fill_original_name(connection, digest, name)

    @staticmethod
    def _fill_original_name(connection: sqlite3.Connection, digest: str, name: str) -> None:
        """只补系统兜底留下的空缺；正常用户改昵称不覆盖首次原昵称，也不换奶名。"""
        connection.execute(
            """
            UPDATE milk_names SET original_name = ?, original_name_known = 1
            WHERE user_hash = ? AND original_name_known = 0
            """,
            (name, digest),
        )

    @staticmethod
    def _milk_name_from_row(row: sqlite3.Row) -> MilkName:
        return MilkName(
            original_name=row["original_name"], milk_name=row["milk_name"],
            assigned_at=row["assigned_at"], original_name_known=bool(row["original_name_known"]),
        )

    def milk_name_for_user(self, user_id: str) -> MilkName | None:
        """按用户身份查已赐奶名，不把原始平台用户标识写入数据库。"""
        if not user_id:
            return None
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM milk_names WHERE user_hash = ?",
                (self.identity_hash(user_id),),
            ).fetchone()
        return self._milk_name_from_row(row) if row is not None else None

    @staticmethod
    def _available_milk_name(
        connection: sqlite3.Connection, *, candidates: Iterable[str],
        fallback_name: str, previous_name: str | None = None,
    ) -> str:
        """在写锁内排除当前和已退役奶名；词库耗尽时短标记兜底也必须查重。"""
        def available(name: str) -> bool:
            return bool(name) and name != previous_name and connection.execute(
                "SELECT 1 FROM milk_name_reservations WHERE milk_name = ? "
                "UNION ALL SELECT 1 FROM milk_names WHERE milk_name = ? LIMIT 1",
                (name, name),
            ).fetchone() is None

        for candidate in candidates:
            name = candidate.strip()
            if available(name):
                return name
        # 有限词库或随机反复撞到同一个词时仍能赐名；兜底也须通过查重才能落库。
        for _ in range(64):
            name = f"{fallback_name}·{secrets.token_hex(4)}"
            if available(name):
                return name
        raise RuntimeError("Unable to allocate a unique milk name")

    def assign_milk_name(
        self, user_id: str, *, original_name: str, milk_name: str,
        name_options: Callable[[str], Iterable[str]] | None = None,
        original_name_known: bool = True,
        replace_existing: bool = True,
        exact_name: bool = False,
        weekly_limit: bool = False,
    ) -> MilkName:
        """原子登记奶名；入群欢迎也随机生成，但 replace_existing=False 保留已有名。

        取得写锁后才读取旧名、生成候选并排除旧名，避免同时求名读到同一旧值。
        候选函数使用库中首次原昵称，昵称改变或并发首授也不会让主体发生漂移。
        所有用户共用同一奶名空间，候选与已赐历史撞名时重抽，唯一约束再兜底。
        返回本次实际保存的映射，之后入群欢迎不会覆盖主动更换过的名字。
        exact_name 用于自选奶名：撞名直接拒绝并回滚，重复提交本人当前名字则保留。
        weekly_limit 仅由“取奶名”启用：每七天成功一次，失败或同名确认不消耗额度。
        """
        original_name, milk_name = original_name.strip(), milk_name.strip()
        if not user_id or not original_name or not milk_name:
            raise ValueError("User identity, original name and milk name must not be empty")
        if exact_name:
            if name_options is not None:
                raise ValueError("An exact milk name cannot have random candidates")
            if not milk_name.isprintable():
                raise ValueError("奶名请写在一行里，不要包含换行或控制字符。")
        digest = self.identity_hash(user_id)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = datetime.now(LOCAL_TIMEZONE).isoformat()
            if original_name_known:
                self._fill_original_name(connection, digest, original_name)
            existing = connection.execute(
                "SELECT original_name, milk_name FROM milk_names WHERE user_hash = ?",
                (digest,),
            ).fetchone()
            should_replace = replace_existing and (
                name_options is not None
                or (exact_name and existing is not None and existing["milk_name"] != milk_name)
            )
            if existing is None or should_replace:
                if weekly_limit:
                    cooldown = connection.execute(
                        "SELECT changed_at FROM milk_name_custom_cooldowns WHERE user_hash = ?",
                        (digest,),
                    ).fetchone()
                    if cooldown is not None:
                        available_at = (
                            datetime.fromisoformat(cooldown["changed_at"]) + timedelta(days=7)
                        )
                        if datetime.fromisoformat(now) < available_at:
                            raise MilkNameCooldownError(available_at)
                if exact_name:
                    # 查重与占位都在写锁内完成；两人同时取同名只能有一人成功。
                    # 自选名字必须原样保存，不能走随机名的重抽或后缀兜底。
                    taken = connection.execute(
                        "SELECT 1 FROM milk_name_reservations WHERE milk_name = ? "
                        "UNION ALL SELECT 1 FROM milk_names WHERE milk_name = ? LIMIT 1",
                        (milk_name, milk_name),
                    ).fetchone()
                    if taken is not None:
                        raise MilkNameTakenError(milk_name)
                else:
                    candidates = (
                        name_options(existing["original_name"] if existing else original_name)
                        if name_options is not None else (milk_name,)
                    )
                    milk_name = self._available_milk_name(
                        connection,
                        candidates=candidates,
                        fallback_name=milk_name,
                        previous_name=existing["milk_name"] if existing else None,
                    )
                # 占位与更新映射一起提交；中途失败会同时回滚，不会白白耗掉候选。
                connection.execute(
                    "INSERT INTO milk_name_reservations (milk_name) VALUES (?)",
                    (milk_name,),
                )
            connection.execute(
                """
                INSERT INTO milk_family_members (
                    user_hash, display_name, first_seen_at, last_seen_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(user_hash) DO UPDATE SET
                    -- 消息处理已更新当前昵称；使用首次原昵称换奶名时不要把它改回去。
                    display_name = COALESCE(display_name, excluded.display_name),
                    last_seen_at = excluded.last_seen_at
                """,
                (digest, original_name, now, now),
            )
            connection.execute(
                """
                INSERT INTO milk_names (
                    user_hash, original_name, milk_name, assigned_at, original_name_known
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_hash) DO NOTHING
                """,
                (digest, original_name, milk_name, now, int(original_name_known)),
            )
            if existing is not None and should_replace:
                connection.execute(
                    "UPDATE milk_names SET milk_name = ?, assigned_at = ? WHERE user_hash = ?",
                    (milk_name, now, digest),
                )
            if weekly_limit and (existing is None or should_replace):
                # 限额、占名、改名一起提交；撞名或写入失败会全部回滚。
                connection.execute(
                    "INSERT INTO milk_name_custom_cooldowns (user_hash, changed_at) VALUES (?, ?) "
                    "ON CONFLICT(user_hash) DO UPDATE SET changed_at = excluded.changed_at",
                    (digest, now),
                )
            row = connection.execute(
                "SELECT * FROM milk_names WHERE user_hash = ?",
                (digest,),
            ).fetchone()
        return self._milk_name_from_row(row)

    def record_milk_kinships(
        self, chat_id: str, inviter_id: str, newcomer_ids: Iterable[str],
    ) -> set[str]:
        """返回当前邀请人的奶亲成员集合，欢迎失败重试时仍可以补发祝福。"""
        chat_hash = self.identity_hash(chat_id)
        inviter_hash = self.identity_hash(inviter_id)
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        matched: set[str] = set()
        with self._connect() as connection:
            for newcomer_id in newcomer_ids:
                newcomer_hash = self.identity_hash(newcomer_id)
                connection.execute(
                    """
                    INSERT INTO milk_kinships (chat_hash, newcomer_hash, inviter_hash, created_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(chat_hash, newcomer_hash) DO NOTHING
                    """,
                    (chat_hash, newcomer_hash, inviter_hash, now),
                )
                row = connection.execute(
                    "SELECT inviter_hash FROM milk_kinships WHERE chat_hash = ? AND newcomer_hash = ?",
                    (chat_hash, newcomer_hash),
                ).fetchone()
                if row["inviter_hash"] == inviter_hash:
                    matched.add(newcomer_id)
        return matched

    def claim_milk_name_welcome(self, chat_id: str, user_id: str) -> bool:
        """原子占用一次入群欢迎资格，避免飞书事件重投时重复发消息。"""
        if not chat_id or not user_id:
            return False
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO milk_name_welcomes (chat_hash, user_hash, welcomed_at)
                VALUES (?, ?, ?)
                ON CONFLICT(chat_hash, user_hash) DO NOTHING
                """,
                (
                    self.identity_hash(chat_id),
                    self.identity_hash(user_id),
                    datetime.now(LOCAL_TIMEZONE).isoformat(),
                ),
            )
        return cursor.rowcount == 1

    def release_milk_name_welcome(self, chat_id: str, user_id: str) -> None:
        """欢迎未发送成功时归还本次占用，让后续入群事件仍能重试。"""
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM milk_name_welcomes WHERE chat_hash = ? AND user_hash = ?",
                (self.identity_hash(chat_id), self.identity_hash(user_id)),
            )

    def milk_family_member(self, user_id: str) -> MilkFamilyMember | None:
        """查询用户是否被机器人登记为奶家人。"""
        if not user_id:
            return None
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT display_name, first_seen_at, last_seen_at
                FROM milk_family_members
                WHERE user_hash = ?
                """,
                (self.identity_hash(user_id),),
            ).fetchone()
        if row is None:
            return None
        return MilkFamilyMember(
            display_name=row["display_name"],
            first_seen_at=row["first_seen_at"],
            last_seen_at=row["last_seen_at"],
        )

    def active_group_chat_ids(self) -> list[str]:
        """返回机器人运行库里已知且仍有效的群聊，用于补登记群成员。"""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT chat_id
                FROM chat_targets
                WHERE chat_type = 'group' AND active = 1
                ORDER BY last_seen_at
                """
            ).fetchall()
        return [str(row["chat_id"]) for row in rows]

    def proactive_enabled(self, chat_id: str) -> bool:
        """未设置的群默认允许主动互动，保持旧群行为不变。"""
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT proactive_enabled
                FROM chat_bot_settings
                WHERE chat_hash = ?
                """,
                (self.identity_hash(chat_id),),
            ).fetchone()
        return row is None or bool(row["proactive_enabled"])

    def set_proactive_enabled(self, chat_id: str, enabled: bool) -> None:
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO chat_bot_settings (chat_hash, proactive_enabled, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(chat_hash) DO UPDATE SET
                    proactive_enabled = excluded.proactive_enabled,
                    updated_at = excluded.updated_at
                """,
                (self.identity_hash(chat_id), int(enabled), now),
            )

    def record_chat(self, chat_id: str, chat_type: str) -> None:
        """记录机器人收到过的会话，让纯文字群也进入后续成员补登记范围。"""
        if not chat_id:
            return
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO chat_targets (
                    chat_hash, chat_id, chat_type, last_seen_at
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_hash) DO UPDATE SET
                    chat_id = excluded.chat_id,
                    chat_type = excluded.chat_type,
                    last_seen_at = excluded.last_seen_at,
                    active = 1
                """,
                (
                    self.identity_hash(chat_id),
                    chat_id,
                    chat_type,
                    datetime.now(LOCAL_TIMEZONE).isoformat(),
                ),
            )

    def set_drift_bottle_subscription(self, chat_id: str, user_id: str, enabled: bool) -> None:
        chat_hash, recipient_hash = self.identity_hash(chat_id), self.identity_hash(user_id)
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO drift_bottle_subscriptions (chat_hash, recipient_hash, enabled)"
                " VALUES (?, ?, ?) ON CONFLICT(chat_hash) DO UPDATE"
                " SET recipient_hash = excluded.recipient_hash, enabled = excluded.enabled",
                (chat_hash, recipient_hash, int(enabled)),
            )

    def private_drift_bottle_targets(self, cooldown: timedelta) -> list[tuple[str, str | None]]:
        cutoff = (datetime.now(LOCAL_TIMEZONE) - cooldown).isoformat()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT t.chat_id, s.recipient_hash
                FROM chat_targets t LEFT JOIN drift_bottle_subscriptions s USING (chat_hash)
                WHERE t.chat_type = 'p2p' AND t.active = 1
                  AND COALESCE(s.enabled, 1) = 1
                  AND NOT EXISTS (
                    SELECT 1 FROM drift_bottles b WHERE b.chat_hash = t.chat_hash
                      AND b.proactive = 1 AND b.created_at >= ?
                  )
                """,
                (cutoff,),
            ).fetchall()
        return [(row["chat_id"], row["recipient_hash"]) for row in rows]

    def create_drift_bottle(
        self, chat_id: str, recipient_hash: str | None, notes: tuple[str, ...], *,
        cooldown: timedelta | None = None,
        private_proactive: bool = False,
    ) -> DriftBottle | None:
        now = datetime.now(LOCAL_TIMEZONE)
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if private_proactive and connection.execute(
                "SELECT 1 FROM drift_bottle_subscriptions WHERE chat_hash = ? AND enabled = 0",
                (chat_hash,),
            ).fetchone():
                return None
            if cooldown is not None:
                if connection.execute(
                    "SELECT 1 FROM drift_bottles WHERE chat_hash = ? AND proactive = 1 AND created_at >= ?",
                    (chat_hash, (now - cooldown).isoformat()),
                ).fetchone():
                    return None
            recent = connection.execute(
                "SELECT body FROM drift_bottles WHERE chat_hash = ? ORDER BY id DESC LIMIT 1",
                (chat_hash,),
            ).fetchone()
            choices = tuple(note for note in notes if recent is None or note != recent["body"])
            body = secrets.choice(choices or notes)
            token = secrets.token_urlsafe(18)
            row = connection.execute(
                """
                INSERT INTO drift_bottles (token, chat_hash, recipient_hash, body, created_at, proactive)
                VALUES (?, ?, ?, ?, ?, ?) RETURNING id
                """,
                (token, chat_hash, recipient_hash, body, now.isoformat(), int(cooldown is not None)),
            ).fetchone()
        return DriftBottle(row["id"], token, body)

    def bind_drift_bottle_message(self, token: str, message_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE drift_bottles SET message_hash = ? WHERE token = ? AND message_hash IS NULL",
                (self.identity_hash(message_id), token),
            )

    def discard_unsent_drift_bottle(self, token: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM drift_bottles WHERE token = ? AND message_hash IS NULL", (token,),
            )

    def throw_drift_bottle(
        self, pool_key: str, author_id: str, source_message_id: str, body: str,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO drift_bottle_letters (pool_key, author_hash, source_message_hash, body)"
                " VALUES (?, ?, ?, ?) ON CONFLICT(source_message_hash) DO NOTHING",
                (pool_key, self.identity_hash(author_id), self.identity_hash(source_message_id), body),
            )

    def open_drift_bottle(
        self, token: str, chat_id: str, message_id: str | None, operator_id: str,
        *, pool_key: str,
    ) -> DriftBottle | None:
        chat_hash = self.identity_hash(chat_id)
        message_hash = self.identity_hash(message_id) if message_id else None
        operator_hash = self.identity_hash(operator_id)
        with self._connect() as connection:
            # 只有第一次拾取才抽信，同一封来信和同一张卡片都只结算一次。
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT id, token, body, opened_at, message_hash FROM drift_bottles
                WHERE token = ? AND chat_hash = ?
                  AND (recipient_hash IS NULL OR recipient_hash = ?)
                  AND (
                    (message_hash IS NULL AND ? IS NOT NULL) OR message_hash = ?
                    OR (? IS NULL AND message_hash IS NOT NULL)
                  )
                """,
                (token, chat_hash, operator_hash, message_hash, message_hash, message_hash),
            ).fetchone()
            if row is None:
                return None
            bottle_id, body = row["id"], row["body"]
            if row["opened_at"] is not None:
                return DriftBottle(bottle_id, token, body)
            letter = connection.execute(
                """
                SELECT id, body FROM drift_bottle_letters
                WHERE pool_key = ? AND delivery_id IS NULL AND author_hash != ?
                ORDER BY RANDOM() LIMIT 1
                """,
                (pool_key, operator_hash),
            ).fetchone()
            if letter is not None:
                body = letter["body"]
                connection.execute(
                    "UPDATE drift_bottle_letters SET delivery_id = ? WHERE id = ?",
                    (bottle_id, letter["id"]),
                )
            # 首次点击可能比发送回执更早；签发的随机令牌和会话身份均匹配时可先绑定。
            connection.execute(
                """
                UPDATE drift_bottles
                SET opened_at = ?, message_hash = ?, body = ? WHERE id = ?
                """,
                (datetime.now(LOCAL_TIMEZONE).isoformat(),
                 message_hash or row["message_hash"], body, bottle_id),
            )
        return DriftBottle(bottle_id, token, body)

    def drift_bottle_token(self, chat_id: str, bottle_id: int) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT token FROM drift_bottles WHERE chat_hash = ? AND id = ?"
                " AND message_hash IS NOT NULL",
                (self.identity_hash(chat_id), bottle_id),
            ).fetchone()
        return row["token"] if row else None

    @staticmethod
    def _drift_bottle_comments(connection: sqlite3.Connection, bottle_id: int) -> tuple[str, ...]:
        rows = connection.execute(
            "SELECT body FROM drift_bottle_comments WHERE bottle_id = ? ORDER BY id DESC LIMIT 5",
            (bottle_id,),
        ).fetchall()
        return tuple(row["body"] for row in reversed(rows))

    def drift_bottle_comments(self, bottle_id: int) -> tuple[str, ...]:
        with self._connect() as connection:
            return self._drift_bottle_comments(connection, bottle_id)

    def comment_on_drift_bottle(
        self, chat_id: str, message_id: str | None, operator_id: str, body: str,
        *, bottle_id: int | None = None,
    ) -> tuple[DriftBottle, tuple[str, ...]] | None:
        chat_hash = self.identity_hash(chat_id)
        message_hash = self.identity_hash(message_id) if message_id else None
        operator_hash = self.identity_hash(operator_id)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT id, token, body FROM drift_bottles
                WHERE chat_hash = ? AND opened_at IS NOT NULL
                  AND (message_hash = ? OR id = ?)
                  AND (recipient_hash IS NULL OR recipient_hash = ?)
                """,
                (chat_hash, message_hash, bottle_id, operator_hash),
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                "INSERT INTO drift_bottle_comments (bottle_id, author_hash, body) VALUES (?, ?, ?)"
                " ON CONFLICT(bottle_id, author_hash, body) DO NOTHING",
                (row["id"], operator_hash, body),
            )
            return (
                DriftBottle(row["id"], row["token"], row["body"]),
                self._drift_bottle_comments(connection, row["id"]),
            )

    def my_drift_bottles(
        self, pool_key: str, author_id: str,
    ) -> list[tuple[str, bool, tuple[str, ...]]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT body, delivery_id FROM drift_bottle_letters
                WHERE pool_key = ? AND author_hash = ? ORDER BY id DESC LIMIT 5
                """,
                (pool_key, self.identity_hash(author_id)),
            ).fetchall()
            return [
                (row["body"], row["delivery_id"] is not None,
                 self._drift_bottle_comments(connection, row["delivery_id"])
                 if row["delivery_id"] is not None else ())
                for row in rows
            ]

    def next_chain_asset(
        self,
        *,
        chat_id: str,
        label: str,
        exclude_sha256: str | None = None,
        external_only: bool = False,
    ) -> AssetRecord | None:
        self._validate_label(label)
        chat_hash = self.identity_hash(chat_id)
        extra = f" AND {self._EXTERNAL_SAFE_SQL}" if external_only else ""
        with self._connect() as connection:
            row = connection.execute(
                f"""
                SELECT assets.*, MAX(chain_replies.sent_at) AS last_sent_at
                FROM assets
                LEFT JOIN chain_replies
                  ON chain_replies.asset_id = assets.id
                 AND chain_replies.chat_hash = ?
                 AND chain_replies.label = ?
                WHERE assets.label = ?
                  AND (? IS NULL OR assets.sha256 != ?)
                  {extra}
                GROUP BY assets.id
                ORDER BY
                    CASE
                        WHEN MAX(chain_replies.sent_at) IS NULL THEN 0
                        ELSE 1
                    END,
                    CASE
                        WHEN MAX(chain_replies.sent_at) IS NULL
                         AND assets.origin = 'collected' THEN 0
                        ELSE 1
                    END,
                    MAX(chain_replies.sent_at) ASC,
                    RANDOM()
                LIMIT 1
                """,
                (
                    chat_hash,
                    label,
                    label,
                    exclude_sha256,
                    exclude_sha256,
                ),
            ).fetchone()
            if row is None and exclude_sha256:
                row = connection.execute(
                    f"""
                    SELECT assets.*, MAX(chain_replies.sent_at) AS last_sent_at
                    FROM assets
                    LEFT JOIN chain_replies
                      ON chain_replies.asset_id = assets.id
                     AND chain_replies.chat_hash = ?
                     AND chain_replies.label = ?
                    WHERE assets.label = ?
                      {extra}
                    GROUP BY assets.id
                    ORDER BY
                        CASE
                            WHEN MAX(chain_replies.sent_at) IS NULL THEN 0
                            ELSE 1
                        END,
                        CASE
                            WHEN MAX(chain_replies.sent_at) IS NULL
                             AND assets.origin = 'collected' THEN 0
                            ELSE 1
                        END,
                        MAX(chain_replies.sent_at) ASC,
                        RANDOM()
                    LIMIT 1
                    """,
                    (chat_hash, label, label),
                ).fetchone()
        return self._asset_from_row(row) if row else None

    def chain_candidates(
        self,
        label: str,
        model_id: str,
        *,
        external_only: bool = False,
    ) -> list[ChainCandidate]:
        """接龙保持同角色，特征尚未算好的图仍可参加随机和怪图分支。"""
        self._validate_label(label)
        extra = f" AND {self._EXTERNAL_SAFE_SQL}" if external_only else ""
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT assets.*, chain_features.feature, weird_assets.asset_id AS weird_id
                FROM assets
                LEFT JOIN chain_features
                  ON chain_features.asset_id = assets.id AND chain_features.model_id = ?
                LEFT JOIN weird_assets ON weird_assets.asset_id = assets.id
                WHERE assets.label = ?{extra}
                """,
                (model_id, label),
            ).fetchall()
        return [
            ChainCandidate(
                self._asset_from_row(row), row["phash"],
                row["weird_id"] is not None, row["feature"],
            )
            for row in rows
        ]

    def recent_chain_assets(self, chat_id: str) -> list[ChainCandidate]:
        """排除本群一天内最近二十张已发图，也排除它们的压缩/缩放版本。"""
        cutoff = (datetime.now(LOCAL_TIMEZONE) - timedelta(days=1)).isoformat()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT assets.*
                FROM chain_replies JOIN assets ON assets.id = chain_replies.asset_id
                WHERE chain_replies.chat_hash = ? AND chain_replies.sent_at >= ?
                ORDER BY chain_replies.sent_at DESC, chain_replies.id DESC LIMIT 20
                """,
                (self.identity_hash(chat_id), cutoff),
            ).fetchall()
        return [
            ChainCandidate(self._asset_from_row(row), row["phash"])
            for row in rows
        ]

    def unindexed_chain_assets(self, model_id: str) -> list[AssetRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT assets.* FROM assets
                LEFT JOIN chain_features
                  ON chain_features.asset_id = assets.id AND chain_features.model_id = ?
                WHERE assets.label IN ('nailong', 'naiwa') AND chain_features.asset_id IS NULL
                ORDER BY assets.id DESC
                """,
                (model_id,),
            ).fetchall()
        return [self._asset_from_row(row) for row in rows]

    def save_chain_feature(self, asset_id: int, model_id: str, feature: bytes) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO chain_features (asset_id, model_id, feature) "
                "VALUES (?, ?, ?)",
                (asset_id, model_id, feature),
            )

    def set_weird_asset(self, asset_id: int, weird: bool) -> None:
        with self._connect() as connection:
            if weird:
                connection.execute(
                    "INSERT OR IGNORE INTO weird_assets (asset_id) VALUES (?)", (asset_id,)
                )
            else:
                connection.execute("DELETE FROM weird_assets WHERE asset_id = ?", (asset_id,))

    def mark_weird_reference(self, reference_id: str, weird: bool) -> AssetRecord | None:
        """回复机器人发图时标记实际发出的图，不能误标当时收到的原图。"""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT assets.* FROM chain_replies "
                "JOIN assets ON assets.id = chain_replies.asset_id "
                "WHERE chain_replies.response_message_id = ?",
                (reference_id,),
            ).fetchone()
            if row is None:
                row = connection.execute(
                    "SELECT assets.* FROM observations "
                    "JOIN assets ON assets.id = observations.asset_id "
                    "WHERE observations.source_message_id = ? OR observations.response_message_id = ?",
                    (reference_id, reference_id),
                ).fetchone()
        if row is None or row["label"] not in {"nailong", "naiwa"}:
            return None
        asset = self._asset_from_row(row)
        self.set_weird_asset(asset.id, weird)
        return asset

    def record_chain_reply(
        self,
        *,
        chat_id: str,
        label: str,
        asset_id: int,
        response_message_id: str,
    ) -> None:
        self._validate_label(label)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO chain_replies (
                    chat_hash, label, asset_id, response_message_id, sent_at
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    self.identity_hash(chat_id),
                    label,
                    asset_id,
                    response_message_id,
                    datetime.now(LOCAL_TIMEZONE).isoformat(),
                ),
            )

    def reserve_video_link_push(
        self,
        chat_id: str,
        *,
        window_seconds: int,
        max_pushes: int,
        now: datetime | None = None,
    ) -> int | None:
        """为一条视频链接占用群聊额度；达到滚动窗口上限时返回 None。

        在发送前占位，避免同一时刻收到多条消息时突破上限。发送失败时调用
        release_video_link_push 释放这次占位。
        """
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if max_pushes <= 0:
            raise ValueError("max_pushes must be positive")
        reserved_at = now or datetime.now(LOCAL_TIMEZONE)
        cutoff = reserved_at - timedelta(seconds=window_seconds)
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "DELETE FROM video_link_pushes WHERE reserved_at <= ?",
                (cutoff.isoformat(),),
            )
            count = connection.execute(
                """
                SELECT COUNT(*) AS count
                FROM video_link_pushes
                WHERE chat_hash = ?
                  AND reserved_at > ?
                """,
                (chat_hash, cutoff.isoformat()),
            ).fetchone()["count"]
            if count >= max_pushes:
                return None
            cursor = connection.execute(
                """
                INSERT INTO video_link_pushes (chat_hash, reserved_at)
                VALUES (?, ?)
                """,
                (chat_hash, reserved_at.isoformat()),
            )
            return int(cursor.lastrowid)

    def release_video_link_push(self, reservation_id: int) -> None:
        """链接发送失败时释放预留额度。"""
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM video_link_pushes WHERE id = ?",
                (reservation_id,),
            )

    def daily_stats(self, chat_id: str, *, day: str | None = None) -> DailyStats:
        day = day or datetime.now(LOCAL_TIMEZONE).date().isoformat()
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN final_label = 'nailong' THEN 1 ELSE 0 END) AS nailong,
                    SUM(CASE WHEN final_label = 'naiwa' THEN 1 ELSE 0 END) AS naiwa,
                    SUM(CASE WHEN final_label = 'other' THEN 1 ELSE 0 END) AS other_count
                FROM observations
                WHERE chat_hash = ? AND observed_day = ?
                """,
                (chat_hash, day),
            ).fetchone()
            new_nailong = connection.execute(
                """
                SELECT COUNT(DISTINCT assets.id) AS count
                FROM assets
                JOIN observations ON observations.asset_id = assets.id
                WHERE assets.label = 'nailong'
                  AND assets.origin = 'collected'
                  AND assets.first_seen_day = ?
                  AND observations.chat_hash = ?
                  AND observations.observed_day = ?
                """,
                (day, chat_hash, day),
            ).fetchone()["count"]
        return DailyStats(
            total=row["total"] or 0,
            nailong=row["nailong"] or 0,
            naiwa=row["naiwa"] or 0,
            other=row["other_count"] or 0,
            new_nailong=new_nailong or 0,
        )

    def pending_daily_report_targets(
        self,
        report_day: str,
    ) -> list[DailyReportTarget]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT chat_targets.chat_id
                FROM chat_targets
                LEFT JOIN chat_bot_settings
                  ON chat_bot_settings.chat_hash = chat_targets.chat_hash
                WHERE chat_targets.chat_type IN ('group', 'topic')
                  AND chat_targets.active = 1
                  AND COALESCE(chat_bot_settings.proactive_enabled, 1) = 1
                  AND EXISTS (
                      SELECT 1
                      FROM observations
                      WHERE observations.chat_hash = chat_targets.chat_hash
                        AND observations.observed_day = ?
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM daily_reports
                      WHERE daily_reports.chat_hash = chat_targets.chat_hash
                        AND daily_reports.report_day = ?
                  )
                ORDER BY chat_targets.last_seen_at
                """,
                (report_day, report_day),
            ).fetchall()
        return [
            DailyReportTarget(chat_id=row["chat_id"], report_day=report_day)
            for row in rows
        ]

    def deactivate_chat(self, chat_id: str) -> None:
        """机器人被踢出群（发送返回 TARGET_REVOKED）后调用，标记该群失效，不再发送。"""
        with self._connect() as connection:
            connection.execute(
                "UPDATE chat_targets SET active = 0 WHERE chat_hash = ?",
                (self.identity_hash(chat_id),),
            )

    def mark_daily_report_sent(
        self,
        *,
        chat_id: str,
        report_day: str,
        response_message_id: str | None,
    ) -> None:
        chat_hash = self.identity_hash(chat_id)
        sent_at = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO daily_reports (
                    chat_hash, report_day, sent_at, response_message_id
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(chat_hash, report_day) DO NOTHING
                """,
                (chat_hash, report_day, sent_at, response_message_id),
            )

    def catalog_stats(self) -> CatalogStats:
        day = datetime.now(LOCAL_TIMEZONE).date().isoformat()
        with self._connect() as connection:
            counts = connection.execute(
                """
                WITH latest_predictions AS (
                    SELECT
                        observations.asset_id,
                        observations.predicted_label,
                        observations.accepted
                    FROM observations
                    JOIN (
                        SELECT asset_id, MAX(id) AS latest_id
                        FROM observations
                        GROUP BY asset_id
                    ) AS latest
                      ON latest.latest_id = observations.id
                ),
                catalog_candidates AS (
                    SELECT
                        assets.id,
                        assets.first_seen_day,
                        CASE
                            WHEN assets.corrected = 1 THEN assets.label
                            WHEN latest_predictions.accepted = 1
                                THEN latest_predictions.predicted_label
                            ELSE 'other'
                        END AS catalog_label
                    FROM assets
                    LEFT JOIN latest_predictions
                      ON latest_predictions.asset_id = assets.id
                    WHERE assets.origin = 'collected'
                )
                SELECT
                    COUNT(*) AS total,
                    SUM(
                        CASE WHEN catalog_label = 'nailong' THEN 1 ELSE 0 END
                    ) AS nailong,
                    SUM(
                        CASE WHEN catalog_label = 'naiwa' THEN 1 ELSE 0 END
                    ) AS naiwa,
                    SUM(
                        CASE WHEN first_seen_day = ? THEN 1 ELSE 0 END
                    ) AS today_new
                FROM catalog_candidates
                WHERE catalog_label IN ('nailong', 'naiwa')
                """,
                (day,),
            ).fetchone()
        return CatalogStats(
            total=counts["total"] or 0,
            nailong=counts["nailong"] or 0,
            naiwa=counts["naiwa"] or 0,
            today_new=counts["today_new"] or 0,
        )

    def catalog_assets(
        self,
        *,
        limit: int = 9,
        external_only: bool = False,
    ) -> list[AssetRecord]:
        extra = f" AND {self._EXTERNAL_SAFE_SQL}" if external_only else ""
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                WITH latest_predictions AS (
                    SELECT
                        observations.asset_id,
                        observations.predicted_label,
                        observations.accepted
                    FROM observations
                    JOIN (
                        SELECT asset_id, MAX(id) AS latest_id
                        FROM observations
                        GROUP BY asset_id
                    ) AS latest
                      ON latest.latest_id = observations.id
                ),
                catalog_candidates AS (
                    SELECT
                        assets.*,
                        CASE
                            WHEN assets.corrected = 1 THEN assets.label
                            WHEN latest_predictions.accepted = 1
                                THEN latest_predictions.predicted_label
                            ELSE 'other'
                        END AS catalog_label
                    FROM assets
                    LEFT JOIN latest_predictions
                      ON latest_predictions.asset_id = assets.id
                    WHERE assets.origin = 'collected'{extra}
                )
                SELECT * FROM catalog_candidates
                WHERE catalog_label IN ('nailong', 'naiwa')
                ORDER BY first_seen_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            self._asset_from_row(row, label_column="catalog_label")
            for row in rows
        ]

    def asset_rarity(self, asset_id: int) -> Rarity | None:
        """按这张图在群里被发送的累计次数（seen_count）评定稀有度。

        发得越多越烂大街，发得少才稀有。拿不到这张图时返回 None。
        """
        with self._connect() as connection:
            row = connection.execute(
                "SELECT seen_count FROM assets WHERE id = ?",
                (asset_id,),
            ).fetchone()
        if not row:
            return None
        return classify_rarity(max(1, int(row["seen_count"])))

    def start_guess_round(
        self,
        *,
        chat_id: str,
        external_only: bool = False,
    ) -> GuessRound | None:
        """开一局盲盒猜图：在奶龙/奶蛙/其他三类间等概率选一类，再从该类里随机抽一张当题目。

        先按类别均衡再抽图，避免库存多的「其他」把题目几乎占满；某类没有图就自动跳过。
        没有任何可用图时返回 None。
        """
        chat_hash = self.identity_hash(chat_id)
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        extra = f" AND {self._EXTERNAL_SAFE_SQL}" if external_only else ""
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                WITH latest_predictions AS (
                    SELECT
                        observations.asset_id,
                        observations.predicted_label,
                        observations.accepted
                    FROM observations
                    JOIN (
                        SELECT asset_id, MAX(id) AS latest_id
                        FROM observations
                        GROUP BY asset_id
                    ) AS latest
                      ON latest.latest_id = observations.id
                ),
                catalog_candidates AS (
                    SELECT
                        assets.*,
                        CASE
                            WHEN assets.corrected = 1 THEN assets.label
                            WHEN latest_predictions.accepted = 1
                                THEN latest_predictions.predicted_label
                            ELSE 'other'
                        END AS catalog_label
                    FROM assets
                    LEFT JOIN latest_predictions
                      ON latest_predictions.asset_id = assets.id
                    WHERE assets.origin = 'collected'{extra}
                )
                SELECT * FROM catalog_candidates
                WHERE catalog_label IN ('nailong', 'naiwa', 'other')
                """,
            ).fetchall()
            if not rows:
                return None
            # 先按类别分组，等概率选一类，再在该类里随机抽一张，让三类出现频率接近。
            by_label: dict[str, list] = {}
            for candidate in rows:
                by_label.setdefault(candidate["catalog_label"], []).append(candidate)
            label = secrets.choice(sorted(by_label))
            asset = self._asset_from_row(
                secrets.choice(by_label[label]),
                label_column="catalog_label",
            )
            cursor = connection.execute(
                """
                INSERT INTO guess_rounds (
                    chat_hash, asset_id, answer, started_at
                )
                VALUES (?, ?, ?, ?)
                """,
                (chat_hash, asset.id, asset.label, now),
            )
            round_id = int(cursor.lastrowid)
        return GuessRound(
            id=round_id,
            asset=asset,
            answer=asset.label,
            started_at=now,
        )

    def open_guess_round(self, *, chat_id: str) -> GuessRound | None:
        """返回该群当前未结算的最新一局；没有则返回 None。"""
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT guess_rounds.id AS round_id, guess_rounds.answer,
                       guess_rounds.started_at, assets.*
                FROM guess_rounds
                JOIN assets ON assets.id = guess_rounds.asset_id
                WHERE guess_rounds.chat_hash = ?
                  AND guess_rounds.settled_at IS NULL
                ORDER BY guess_rounds.id DESC
                LIMIT 1
                """,
                (chat_hash,),
            ).fetchone()
            if not row:
                return None
        return GuessRound(
            id=row["round_id"],
            asset=self._asset_from_row(row),
            answer=row["answer"],
            started_at=row["started_at"],
        )

    def close_guess_round(self, *, round_id: int) -> bool:
        """公布答案时关掉一局但不给任何人加分。返回是否确实关掉了一局未结算的局。"""
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            updated = connection.execute(
                """
                UPDATE guess_rounds
                SET settled_at = ?
                WHERE id = ? AND settled_at IS NULL
                """,
                (now, round_id),
            )
        return updated.rowcount == 1

    def settle_guess_round(
        self,
        *,
        chat_id: str,
        guess: str,
        sender_id: str,
        display_name: str,
    ) -> GuessResult | None:
        """对该群未结算的最新一局判定一次抢答。

        第一个答对的人拿分并结算本局；之后再答对只回复“已被抢答”。
        没有进行中的局时返回 None。并发时靠 UPDATE ... WHERE settled_at IS NULL 保证只有一人结算。
        """
        self._validate_label(guess)
        chat_hash = self.identity_hash(chat_id)
        sender_hash = self.identity_hash(sender_id)
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            current = connection.execute(
                """
                SELECT id, answer, winner_hash
                FROM guess_rounds
                WHERE chat_hash = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (chat_hash,),
            ).fetchone()
            if not current:
                return None
            if current["winner_hash"] is not None:
                return GuessResult(
                    round_id=current["id"],
                    answer=current["answer"],
                    correct=guess == current["answer"],
                    first_correct=False,
                    already_settled=True,
                    winner_hash=current["winner_hash"],
                )

            answer = current["answer"]
            if guess != answer:
                return GuessResult(
                    round_id=current["id"],
                    answer=answer,
                    correct=False,
                    first_correct=False,
                    already_settled=False,
                    winner_hash=None,
                )

            updated = connection.execute(
                """
                UPDATE guess_rounds
                SET settled_at = ?, winner_hash = ?, winner_name = ?
                WHERE id = ? AND settled_at IS NULL
                """,
                (now, sender_hash, display_name, current["id"]),
            )
            if updated.rowcount != 1:
                # 竞态：别人已经先结算了这一局，这次不再加分。
                winner = connection.execute(
                    "SELECT winner_hash FROM guess_rounds WHERE id = ?",
                    (current["id"],),
                ).fetchone()
                return GuessResult(
                    round_id=current["id"],
                    answer=answer,
                    correct=True,
                    first_correct=False,
                    already_settled=True,
                    winner_hash=winner["winner_hash"] if winner else None,
                )
            connection.execute(
                """
                INSERT INTO guess_scores (
                    chat_hash, sender_hash, display_name, wins, score, updated_at
                )
                VALUES (?, ?, ?, 1, 1, ?)
                ON CONFLICT(chat_hash, sender_hash) DO UPDATE SET
                    display_name = excluded.display_name,
                    wins = guess_scores.wins + 1,
                    score = guess_scores.score + 1,
                    updated_at = excluded.updated_at
                """,
                (chat_hash, sender_hash, display_name, now),
            )
        return GuessResult(
            round_id=current["id"],
            answer=answer,
            correct=True,
            first_correct=True,
            already_settled=False,
            winner_hash=sender_hash,
        )

    def guess_ranking(self, *, chat_id: str, limit: int = 10) -> list[GuessRanking]:
        """该群的猜图积分榜，按积分降序。"""
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT sender_hash, display_name, wins, score
                FROM guess_scores
                WHERE chat_hash = ?
                ORDER BY score DESC, wins DESC, updated_at ASC
                LIMIT ?
                """,
                (chat_hash, limit),
            ).fetchall()
        return [
            GuessRanking(
                sender_hash=row["sender_hash"],
                display_name=row["display_name"],
                wins=row["wins"],
                score=row["score"],
            )
            for row in rows
        ]

    def hunter_rankings(self, *, limit: int = 10) -> list[HunterRanking]:
        """奶龙猎人榜：按「首发入典的收藏奶图数」排名。

        只统计有首发人署名、且仍算作收藏奶图（奶龙/奶蛙）的图；老库无署名的图不计入。
        同一人用 discoverer_hash 聚合，名字取最近一次记录到的昵称。
        """
        with self._connect() as connection:
            rows = connection.execute(
                """
                WITH latest_predictions AS (
                    SELECT
                        observations.asset_id,
                        observations.predicted_label,
                        observations.accepted
                    FROM observations
                    JOIN (
                        SELECT asset_id, MAX(id) AS latest_id
                        FROM observations
                        GROUP BY asset_id
                    ) AS latest
                      ON latest.latest_id = observations.id
                ),
                catalog_candidates AS (
                    SELECT
                        assets.discoverer_hash,
                        assets.discoverer_name,
                        assets.last_seen_at,
                        CASE
                            WHEN assets.corrected = 1 THEN assets.label
                            WHEN latest_predictions.accepted = 1
                                THEN latest_predictions.predicted_label
                            ELSE 'other'
                        END AS catalog_label
                    FROM assets
                    LEFT JOIN latest_predictions
                      ON latest_predictions.asset_id = assets.id
                    WHERE assets.origin = 'collected'
                      AND assets.discoverer_hash IS NOT NULL
                      AND assets.discoverer_name IS NOT NULL
                )
                SELECT
                    discoverer_hash,
                    COUNT(*) AS discovered,
                    (
                        SELECT inner_c.discoverer_name
                        FROM catalog_candidates AS inner_c
                        WHERE inner_c.discoverer_hash = catalog_candidates.discoverer_hash
                        ORDER BY inner_c.last_seen_at DESC
                        LIMIT 1
                    ) AS display_name
                FROM catalog_candidates
                WHERE catalog_label IN ('nailong', 'naiwa')
                GROUP BY discoverer_hash
                ORDER BY discovered DESC, display_name ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            HunterRanking(
                display_name=row["display_name"],
                discovered=row["discovered"],
            )
            for row in rows
        ]

    def mark_catalog_document_baseline(
        self,
        *,
        document_id: str,
        asset_ids: list[int],
    ) -> int:
        if not asset_ids:
            return 0
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        inserted = 0
        with self._connect() as connection:
            for asset_id in dict.fromkeys(asset_ids):
                cursor = connection.execute(
                    """
                    INSERT INTO catalog_document_sync (
                        document_id, asset_id, status, updated_at, synced_at
                    )
                    SELECT ?, assets.id, 'baseline', ?, ?
                    FROM assets
                    WHERE assets.id = ?
                    ON CONFLICT(document_id, asset_id) DO NOTHING
                    """,
                    (document_id, now, now, asset_id),
                )
                inserted += cursor.rowcount
        return inserted

    def pending_catalog_document_sync(
        self,
        *,
        document_id: str,
        limit: int = 25,
    ) -> list[CatalogDocumentSyncRecord]:
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            rows = connection.execute(
                """
                WITH latest_predictions AS (
                    SELECT
                        observations.asset_id,
                        observations.predicted_label,
                        observations.accepted
                    FROM observations
                    JOIN (
                        SELECT asset_id, MAX(id) AS latest_id
                        FROM observations
                        GROUP BY asset_id
                    ) AS latest
                      ON latest.latest_id = observations.id
                ),
                catalog_candidates AS (
                    SELECT
                        assets.*,
                        CASE
                            WHEN assets.corrected = 1 THEN assets.label
                            WHEN latest_predictions.accepted = 1
                                THEN latest_predictions.predicted_label
                            ELSE 'other'
                        END AS catalog_label
                    FROM assets
                    LEFT JOIN latest_predictions
                      ON latest_predictions.asset_id = assets.id
                    WHERE assets.origin = 'collected'
                )
                SELECT
                    catalog_candidates.*,
                    catalog_document_sync.status AS sync_status,
                    catalog_document_sync.parent_block_id,
                    catalog_document_sync.image_block_id,
                    catalog_document_sync.file_token,
                    catalog_document_sync.attempt_count
                FROM catalog_candidates
                LEFT JOIN catalog_document_sync
                  ON catalog_document_sync.asset_id = catalog_candidates.id
                 AND catalog_document_sync.document_id = ?
                WHERE catalog_candidates.catalog_label IN ('nailong', 'naiwa')
                  AND (
                      catalog_document_sync.status IS NULL
                      OR (
                          catalog_document_sync.status NOT IN (
                              'baseline', 'synced', 'duplicate', 'paused'
                          )
                          AND (
                              catalog_document_sync.next_retry_at IS NULL
                              OR catalog_document_sync.next_retry_at <= ?
                          )
                      )
                  )
                ORDER BY catalog_candidates.first_seen_at, catalog_candidates.id
                LIMIT ?
                """,
                (document_id, now, limit),
            ).fetchall()
        return [
            CatalogDocumentSyncRecord(
                asset=self._asset_from_row(row, label_column="catalog_label"),
                status=row["sync_status"] or "pending",
                parent_block_id=row["parent_block_id"],
                image_block_id=row["image_block_id"],
                file_token=row["file_token"],
                attempt_count=row["attempt_count"] or 0,
            )
            for row in rows
        ]

    def mark_catalog_document_target_assigned(
        self,
        *,
        document_id: str,
        asset_id: int,
        parent_block_id: str,
    ) -> None:
        self._upsert_catalog_document_sync(
            document_id=document_id,
            asset_id=asset_id,
            status="target_assigned",
            parent_block_id=parent_block_id,
        )

    def mark_catalog_document_block_created(
        self,
        *,
        document_id: str,
        asset_id: int,
        image_block_id: str,
    ) -> None:
        self._upsert_catalog_document_sync(
            document_id=document_id,
            asset_id=asset_id,
            status="block_created",
            image_block_id=image_block_id,
        )

    def mark_catalog_document_media_uploaded(
        self,
        *,
        document_id: str,
        asset_id: int,
        image_block_id: str,
        file_token: str,
    ) -> None:
        self._upsert_catalog_document_sync(
            document_id=document_id,
            asset_id=asset_id,
            status="media_uploaded",
            image_block_id=image_block_id,
            file_token=file_token,
        )

    def mark_catalog_document_synced(
        self,
        *,
        document_id: str,
        asset_id: int,
        image_block_id: str,
        file_token: str,
    ) -> None:
        self._upsert_catalog_document_sync(
            document_id=document_id,
            asset_id=asset_id,
            status="synced",
            image_block_id=image_block_id,
            file_token=file_token,
            synced=True,
        )

    def mark_catalog_document_duplicate(
        self,
        *,
        document_id: str,
        asset_id: int,
        duplicate_of: str,
    ) -> None:
        # 文档里已有内容相同的图（只是尺寸或编码不同），这张不再追加；
        # duplicate_of 记下文档里对应的素材 token，方便排查。
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO catalog_document_sync (
                    document_id, asset_id, status, duplicate_of, updated_at
                )
                VALUES (?, ?, 'duplicate', ?, ?)
                ON CONFLICT(document_id, asset_id) DO UPDATE SET
                    status = 'duplicate',
                    duplicate_of = excluded.duplicate_of,
                    last_error = NULL,
                    updated_at = excluded.updated_at
                """,
                (document_id, asset_id, duplicate_of, now),
            )

    def catalog_document_image_hashes(
        self,
        *,
        document_id: str,
    ) -> dict[str, str | None]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT file_token, content_hash
                FROM catalog_document_images
                WHERE document_id = ?
                """,
                (document_id,),
            ).fetchall()
        return {row["file_token"]: row["content_hash"] for row in rows}

    def record_catalog_document_image_hash(
        self,
        *,
        document_id: str,
        file_token: str,
        content_hash: str | None,
    ) -> None:
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO catalog_document_images (
                    document_id, file_token, content_hash, recorded_at
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(document_id, file_token) DO UPDATE SET
                    content_hash = excluded.content_hash,
                    recorded_at = excluded.recorded_at
                """,
                (document_id, file_token, content_hash, now),
            )

    def mark_catalog_document_sync_failed(
        self,
        *,
        document_id: str,
        asset_id: int,
        error: str,
        retry_delay_seconds: int,
        pause: bool = False,
    ) -> None:
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        next_retry_at = (
            None
            if pause
            else (
                datetime.now(LOCAL_TIMEZONE) + timedelta(seconds=retry_delay_seconds)
            ).isoformat()
        )
        status = "paused" if pause else "failed"
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO catalog_document_sync (
                    document_id, asset_id, status, attempt_count,
                    last_error, next_retry_at, updated_at
                )
                VALUES (?, ?, ?, 1, ?, ?, ?)
                ON CONFLICT(document_id, asset_id) DO UPDATE SET
                    status = excluded.status,
                    attempt_count = catalog_document_sync.attempt_count + 1,
                    last_error = excluded.last_error,
                    next_retry_at = excluded.next_retry_at,
                    updated_at = excluded.updated_at
                """,
                (
                    document_id,
                    asset_id,
                    status,
                    error[:2000],
                    next_retry_at,
                    now,
                ),
            )

    def catalog_document_sync_counts(self, *, document_id: str) -> dict[str, int]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT status, COUNT(*) AS count
                FROM catalog_document_sync
                WHERE document_id = ?
                GROUP BY status
                """,
                (document_id,),
            ).fetchall()
        return {row["status"]: row["count"] for row in rows}

    def _upsert_catalog_document_sync(
        self,
        *,
        document_id: str,
        asset_id: int,
        status: str,
        parent_block_id: str | None = None,
        image_block_id: str | None = None,
        file_token: str | None = None,
        synced: bool = False,
    ) -> None:
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        synced_at = now if synced else None
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO catalog_document_sync (
                    document_id, asset_id, status, parent_block_id, image_block_id,
                    file_token, updated_at, synced_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(document_id, asset_id) DO UPDATE SET
                    status = excluded.status,
                    parent_block_id = COALESCE(
                        excluded.parent_block_id,
                        catalog_document_sync.parent_block_id
                    ),
                    image_block_id = COALESCE(
                        excluded.image_block_id,
                        catalog_document_sync.image_block_id
                    ),
                    file_token = COALESCE(
                        excluded.file_token,
                        catalog_document_sync.file_token
                    ),
                    last_error = NULL,
                    next_retry_at = NULL,
                    updated_at = excluded.updated_at,
                    synced_at = COALESCE(
                        excluded.synced_at,
                        catalog_document_sync.synced_at
                    )
                """,
                (
                    document_id,
                    asset_id,
                    status,
                    parent_block_id,
                    image_block_id,
                    file_token,
                    now,
                    synced_at,
                ),
            )

    def _asset_from_row(
        self,
        row: sqlite3.Row,
        *,
        label_column: str = "label",
    ) -> AssetRecord:
        return AssetRecord(
            id=row["id"],
            sha256=row["sha256"],
            label=row[label_column],
            confidence=float(row["confidence"]),
            path=self.assets_dir / row["file_name"],
            first_seen_at=row["first_seen_at"],
            seen_count=row["seen_count"],
            corrected=bool(row["corrected"]),
            origin=row["origin"],
            discoverer_name=self._row_value(row, "discoverer_name"),
            description=self._row_value(row, "description"),
            description_source=self._row_value(row, "description_source"),
            asset_kind=self._row_value(row, "asset_kind"),
            description_status=self._row_value(row, "description_status") or "pending",
            description_error=self._row_value(row, "description_error"),
        )

    @staticmethod
    def _quote_from_row(row: sqlite3.Row) -> QuoteRecord:
        return QuoteRecord(
            id=int(row["id"]),
            source=row["source"],
            source_id=row["source_id"],
            speaker=row["speaker"],
            text=row["text"],
            tags=tuple(json.loads(row["tags"] or "[]")),
            context=row["context"],
            source_url=row["source_url"],
        )

    @staticmethod
    def _meme_from_row(row: sqlite3.Row) -> MemeRecord:
        return MemeRecord(
            id=int(row["id"]),
            source=row["source"],
            source_id=row["source_id"],
            title=row["title"],
            aliases=tuple(json.loads(row["aliases"] or "[]")),
            summary=row["summary"],
            usage_scenario=row["usage_scenario"],
            source_url=row["source_url"],
        )

    @staticmethod
    def _row_value(row: sqlite3.Row, key: str) -> str | None:
        """安全读取某列，列不在本次查询结果里时返回 None（部分查询没 SELECT 该列）。"""
        return row[key] if key in set(row.keys()) else None

    @staticmethod
    def _validate_label(label: str) -> None:
        if label not in LABELS:
            raise ValueError(f"Unsupported label: {label}")

    def add_contest_entry(
        self,
        *,
        track_key: str,
        title: str,
        author_name: str,
        author_id: str,
        summary: str = "",
        link_url: str | None = None,
        asset_id: int | None = None,
    ) -> ContestEntryRecord:
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        author_hash = self.identity_hash(author_id)
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO contest_entries (
                    track_key, title, author_name, author_hash,
                    summary, link_url, asset_id, created_at, active
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    track_key,
                    title.strip()[:80],
                    author_name.strip()[:40] or "神秘奶友",
                    author_hash,
                    summary.strip()[:240],
                    link_url.strip()[:500] if link_url else None,
                    asset_id,
                    now,
                ),
            )
            entry_id = int(cursor.lastrowid)
        record = self.get_contest_entry(entry_id)
        assert record is not None
        return record

    def _contest_entry_from_row(self, row: sqlite3.Row) -> ContestEntryRecord:
        return ContestEntryRecord(
            id=int(row["id"]),
            track_key=str(row["track_key"]),
            title=str(row["title"]),
            author_name=str(row["author_name"]),
            summary=str(row["summary"] or ""),
            link_url=row["link_url"],
            asset_id=int(row["asset_id"]) if row["asset_id"] is not None else None,
            cheer_count=int(row["cheer_count"] or 0),
            created_at=str(row["created_at"]),
            featured=bool(row["featured"]),
            author_hash=row["author_hash"],
        )

    def get_contest_entry(self, entry_id: int) -> ContestEntryRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT e.id, e.track_key, e.title, e.author_name, e.summary,
                       e.link_url, e.asset_id, e.created_at, e.featured, e.author_hash,
                       (SELECT COUNT(*) FROM contest_cheers c WHERE c.entry_id = e.id) AS cheer_count
                FROM contest_entries e
                WHERE e.id = ? AND e.active = 1
                """,
                (entry_id,),
            ).fetchone()
        return self._contest_entry_from_row(row) if row is not None else None

    def set_contest_entry_featured(self, entry_id: int, featured: bool = True) -> ContestEntryRecord | None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE contest_entries SET featured = ? WHERE id = ? AND active = 1",
                (int(featured), entry_id),
            )
        return self.get_contest_entry(entry_id)

    def list_contest_entries(
        self,
        *,
        track_key: str | None = None,
        featured_only: bool = False,
        limit: int = 30,
    ) -> list[ContestEntryRecord]:
        clauses = ["e.active = 1"]
        params: list[Any] = []
        if track_key:
            clauses.append("e.track_key = ?")
            params.append(track_key)
        if featured_only:
            clauses.append("e.featured = 1")
        params.append(limit)
        where_sql = " AND ".join(clauses)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT e.id, e.track_key, e.title, e.author_name, e.summary,
                       e.link_url, e.asset_id, e.created_at, e.featured, e.author_hash,
                       (SELECT COUNT(*) FROM contest_cheers c WHERE c.entry_id = e.id) AS cheer_count
                FROM contest_entries e
                WHERE {where_sql}
                ORDER BY e.featured DESC, cheer_count DESC, e.id DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [self._contest_entry_from_row(row) for row in rows]

    def random_contest_entry(
        self,
        *,
        track_key: str | None = None,
        prefer_featured: bool = True,
    ) -> ContestEntryRecord | None:
        if prefer_featured:
            featured_entries = self.list_contest_entries(
                track_key=track_key,
                featured_only=True,
                limit=200,
            )
            if featured_entries:
                return secrets.choice(featured_entries)
        entries = self.list_contest_entries(track_key=track_key, limit=200)
        if not entries:
            return None
        return secrets.choice(entries)

    def contest_track_counts(self) -> dict[str, int]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT track_key, COUNT(*) AS cnt
                FROM contest_entries
                WHERE active = 1
                GROUP BY track_key
                """
            ).fetchall()
        return {str(row["track_key"]): int(row["cnt"]) for row in rows}

    def cheer_contest_entry(
        self,
        entry_id: int,
        sender_id: str,
        day_key: str,
    ) -> tuple[bool, int]:
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        sender_hash = self.identity_hash(sender_id)
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO contest_cheers (entry_id, sender_hash, cheer_day, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (entry_id, sender_hash, day_key, now),
            )
            added = cursor.rowcount > 0
            row = connection.execute(
                "SELECT COUNT(*) AS cnt FROM contest_cheers WHERE entry_id = ?",
                (entry_id,),
            ).fetchone()
        return added, int(row["cnt"]) if row is not None else 0

    def pending_contest_broadcast_targets(self, broadcast_key: str) -> list[str]:
        """返回启用主动互动、且尚未收到指定 broadcast_key 的活跃群聊。"""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT t.chat_id
                FROM chat_targets t
                LEFT JOIN chat_bot_settings s ON s.chat_hash = t.chat_hash
                LEFT JOIN contest_broadcasts b
                    ON b.chat_hash = t.chat_hash AND b.broadcast_key = ?
                WHERE t.active = 1
                  AND t.chat_type IN ('group', 'topic')
                  AND (s.proactive_enabled IS NULL OR s.proactive_enabled = 1)
                  AND b.broadcast_key IS NULL
                ORDER BY t.last_seen_at DESC
                """,
                (broadcast_key,),
            ).fetchall()
        return [str(row["chat_id"]) for row in rows]

    def mark_contest_broadcast_sent(self, chat_id: str, broadcast_key: str) -> None:
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO contest_broadcasts (chat_hash, broadcast_key, sent_at)
                VALUES (?, ?, ?)
                """,
                (self.identity_hash(chat_id), broadcast_key, now),
            )

    def get_asset(self, asset_id: int) -> AssetRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM assets WHERE id = ?",
                (asset_id,),
            ).fetchone()
        return self._asset_from_row(row) if row is not None else None

    def personal_annual_report(
        self,
        *,
        year: int,
        sender_id: str,
        chat_id: str | None = None,
        fallback_name: str | None = None,
    ) -> PersonalAnnualReport:
        user_hash = self.identity_hash(sender_id)
        chat_hash = self.identity_hash(chat_id) if chat_id else None
        with self._connect() as connection:
            return build_personal_annual_report(
                connection,
                year=year,
                user_hash=user_hash,
                chat_hash=chat_hash,
                fallback_name=fallback_name,
            )

    def group_annual_report(
        self,
        *,
        year: int,
        chat_id: str,
    ) -> GroupAnnualReport:
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            return build_group_annual_report(
                connection,
                year=year,
                chat_hash=chat_hash,
            )

    def draw_daily_milk_family_blind_box(
        self,
        *,
        chat_id: str,
        user_id: str,
        character: str,
        day: str,
        display_name: str = "",
    ) -> MilkFamilyUnlockRecord:
        """每人每群每天限抽 1 次奶家族盲盒；当日重复抽取返回今天已抽到的角色且不重复入库。"""
        chat_hash = self.identity_hash(chat_id)
        user_hash = self.identity_hash(user_id)
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        clean_name = display_name.strip()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing_draw = connection.execute(
                "SELECT character, is_first_time, is_group_first "
                "FROM milk_family_blind_box_draws "
                "WHERE chat_hash = ? AND user_hash = ? AND draw_day = ?",
                (chat_hash, user_hash, day),
            ).fetchone()
            if existing_draw is not None:
                drawn_char = str(existing_draw["character"])
                col_row = connection.execute(
                    "SELECT draw_count FROM milk_family_collection "
                    "WHERE chat_hash = ? AND user_hash = ? AND character = ?",
                    (chat_hash, user_hash, drawn_char),
                ).fetchone()
                draw_count = int(col_row["draw_count"]) if col_row is not None else 1
                unlocked_total = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM milk_family_collection "
                        "WHERE chat_hash = ? AND user_hash = ? AND draw_count > 0",
                        (chat_hash, user_hash),
                    ).fetchone()[0]
                )
                return MilkFamilyUnlockRecord(
                    character=drawn_char,
                    is_first_time=bool(existing_draw["is_first_time"]),
                    is_group_first=bool(existing_draw["is_group_first"]),
                    draw_count=draw_count,
                    unlocked_total=unlocked_total,
                    total_characters=len(FAMILY_CHARACTERS),
                    already_drawn_today=True,
                )

            group_existing = connection.execute(
                "SELECT 1 FROM milk_family_collection WHERE chat_hash = ? AND character = ? LIMIT 1",
                (chat_hash, character),
            ).fetchone()
            is_group_first = group_existing is None
            existing = connection.execute(
                "SELECT draw_count FROM milk_family_collection "
                "WHERE chat_hash = ? AND user_hash = ? AND character = ?",
                (chat_hash, user_hash, character),
            ).fetchone()
            if existing is None:
                is_first_time = True
                draw_count = 1
                connection.execute(
                    "INSERT INTO milk_family_collection "
                    "(chat_hash, user_hash, display_name, character, draw_count, "
                    "first_obtained_at, last_obtained_at, first_source) "
                    "VALUES (?, ?, ?, ?, 1, ?, ?, 'blind_box')",
                    (chat_hash, user_hash, clean_name, character, now, now),
                )
            else:
                is_first_time = False
                draw_count = int(existing["draw_count"]) + 1
                connection.execute(
                    "UPDATE milk_family_collection "
                    "SET draw_count = ?, last_obtained_at = ?, "
                    "display_name = CASE WHEN ? != '' THEN ? ELSE display_name END "
                    "WHERE chat_hash = ? AND user_hash = ? AND character = ?",
                    (draw_count, now, clean_name, clean_name, chat_hash, user_hash, character),
                )
            connection.execute(
                "INSERT INTO milk_family_blind_box_draws "
                "(chat_hash, user_hash, draw_day, character, is_first_time, is_group_first, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (chat_hash, user_hash, day, character, int(is_first_time), int(is_group_first), now),
            )
            unlocked_total = int(
                connection.execute(
                    "SELECT COUNT(*) FROM milk_family_collection "
                    "WHERE chat_hash = ? AND user_hash = ? AND draw_count > 0",
                    (chat_hash, user_hash),
                ).fetchone()[0]
            )
        return MilkFamilyUnlockRecord(
            character=character,
            is_first_time=is_first_time,
            is_group_first=is_group_first,
            draw_count=draw_count,
            unlocked_total=unlocked_total,
            total_characters=len(FAMILY_CHARACTERS),
            already_drawn_today=False,
        )

    def record_milk_family_unlock(
        self,
        *,
        chat_id: str,
        user_id: str,
        character: str,
        display_name: str = "",
        source: str = "blind_box",
    ) -> MilkFamilyUnlockRecord:
        chat_hash = self.identity_hash(chat_id)
        user_hash = self.identity_hash(user_id)
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        clean_name = display_name.strip()
        with self._connect() as connection:
            group_existing = connection.execute(
                "SELECT 1 FROM milk_family_collection WHERE chat_hash = ? AND character = ? LIMIT 1",
                (chat_hash, character),
            ).fetchone()
            is_group_first = group_existing is None
            existing = connection.execute(
                "SELECT draw_count FROM milk_family_collection "
                "WHERE chat_hash = ? AND user_hash = ? AND character = ?",
                (chat_hash, user_hash, character),
            ).fetchone()
            if existing is None:
                is_first_time = True
                draw_count = 1
                connection.execute(
                    "INSERT INTO milk_family_collection "
                    "(chat_hash, user_hash, display_name, character, draw_count, "
                    "first_obtained_at, last_obtained_at, first_source) "
                    "VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                    (chat_hash, user_hash, clean_name, character, now, now, source),
                )
            else:
                is_first_time = False
                draw_count = int(existing["draw_count"]) + 1
                connection.execute(
                    "UPDATE milk_family_collection "
                    "SET draw_count = ?, last_obtained_at = ?, "
                    "display_name = CASE WHEN ? != '' THEN ? ELSE display_name END "
                    "WHERE chat_hash = ? AND user_hash = ? AND character = ?",
                    (draw_count, now, clean_name, clean_name, chat_hash, user_hash, character),
                )
            unlocked_total = int(
                connection.execute(
                    "SELECT COUNT(*) FROM milk_family_collection "
                    "WHERE chat_hash = ? AND user_hash = ? AND draw_count > 0",
                    (chat_hash, user_hash),
                ).fetchone()[0]
            )
        return MilkFamilyUnlockRecord(
            character=character,
            is_first_time=is_first_time,
            is_group_first=is_group_first,
            draw_count=draw_count,
            unlocked_total=unlocked_total,
            total_characters=len(FAMILY_CHARACTERS),
        )

    def milk_family_album(self, *, chat_id: str, user_id: str) -> dict[str, int]:
        chat_hash = self.identity_hash(chat_id)
        user_hash = self.identity_hash(user_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT character, draw_count FROM milk_family_collection "
                "WHERE chat_hash = ? AND user_hash = ? AND draw_count > 0",
                (chat_hash, user_hash),
            ).fetchall()
        return {str(row["character"]): int(row["draw_count"]) for row in rows}

    def milk_family_album_leaderboard(
        self, *, chat_id: str, limit: int = 10,
    ) -> list[tuple[str, int, int]]:
        """返回 [(display_name, unlocked_unique_count, total_draws), ...]。"""
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT MAX(display_name) AS name, COUNT(*) AS uniq, SUM(draw_count) AS total "
                "FROM milk_family_collection "
                "WHERE chat_hash = ? AND draw_count > 0 "
                "GROUP BY user_hash ORDER BY uniq DESC, total DESC LIMIT ?",
                (chat_hash, limit),
            ).fetchall()
        return [(str(r["name"] or "神秘奶友"), int(r["uniq"]), int(r["total"])) for r in rows]

    def gift_milk_family_character(
        self,
        *,
        chat_id: str,
        sender_id: str,
        receiver_id: str,
        receiver_name: str,
        character: str,
    ) -> tuple[bool, str, MilkFamilyUnlockRecord | None]:
        """赠送自己多余（持有 >= 2）的奶家族重复款给群友。"""
        chat_hash = self.identity_hash(chat_id)
        sender_hash = self.identity_hash(sender_id)
        if sender_id == receiver_id:
            return False, "不能把盲盒送给自己呀。", None
        with self._connect() as connection:
            row = connection.execute(
                "SELECT draw_count FROM milk_family_collection "
                "WHERE chat_hash = ? AND user_hash = ? AND character = ?",
                (chat_hash, sender_hash, character),
            ).fetchone()
            if row is None or int(row["draw_count"]) < 2:
                owned = int(row["draw_count"]) if row is not None else 0
                return (
                    False,
                    f"你当前只持有 {owned} 只「{character}」，至少有 2 只重复款才能赠送给群友。",
                    None,
                )
            connection.execute(
                "UPDATE milk_family_collection SET draw_count = draw_count - 1 "
                "WHERE chat_hash = ? AND user_hash = ? AND character = ?",
                (chat_hash, sender_hash, character),
            )
        unlock = self.record_milk_family_unlock(
            chat_id=chat_id,
            user_id=receiver_id,
            character=character,
            display_name=receiver_name,
            source="gift",
        )
        return True, "", unlock

    @staticmethod
    def _parse_silhouette_attempts(raw: str | None) -> tuple[str, ...]:
        if not raw:
            return ()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return ()
        if not isinstance(parsed, list):
            return ()
        return tuple(str(item) for item in parsed if isinstance(item, str) and item)

    def _silhouette_round_from_row(self, row: sqlite3.Row) -> MilkSilhouetteRound:
        keys = row.keys()
        return MilkSilhouetteRound(
            id=int(row["id"]),
            character=str(row["character"]),
            status=str(row["status"]),
            winner_name=row["winner_name"],
            card_message_id=row["card_message_id"],
            puzzle_image_key=str(row["puzzle_image_key"] or ""),
            attempts=self._parse_silhouette_attempts(row["attempts_json"]),
            created_at=str(row["created_at"] or "") if "created_at" in keys else "",
        )

    def try_start_silhouette_round(
        self,
        *,
        chat_id: str,
        character: str | None = None,
        stale_minutes: int = 10,
    ) -> tuple[MilkSilhouetteRound | None, MilkSilhouetteRound | None]:
        """原子加锁开题：同群同一时刻最多允许 1 道未结束的剪影题（超时自动解锁）。"""
        chat_hash = self.identity_hash(chat_id)
        chosen = character if character in FAMILY_CHARACTERS else secrets.choice(FAMILY_CHARACTERS)
        now_dt = datetime.now(LOCAL_TIMEZONE)
        now = now_dt.isoformat()
        stale_cutoff = (now_dt - timedelta(minutes=max(1, stale_minutes))).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE milk_silhouette_rounds SET status = 'closed', settled_at = ? "
                "WHERE chat_hash = ? AND status = 'open' AND created_at < ?",
                (now, chat_hash, stale_cutoff),
            )
            existing = connection.execute(
                "SELECT id, character, status, winner_name, card_message_id, "
                "puzzle_image_key, attempts_json, created_at FROM milk_silhouette_rounds "
                "WHERE chat_hash = ? AND status = 'open' ORDER BY id DESC LIMIT 1",
                (chat_hash,),
            ).fetchone()
            if existing is not None:
                return None, self._silhouette_round_from_row(existing)
            cursor = connection.execute(
                "INSERT INTO milk_silhouette_rounds (chat_hash, character, status, created_at) "
                "VALUES (?, ?, 'open', ?)",
                (chat_hash, chosen, now),
            )
            round_id = int(cursor.lastrowid)
        return (
            MilkSilhouetteRound(id=round_id, character=chosen, status="open", created_at=now),
            None,
        )

    def open_silhouette_round(self, *, chat_id: str) -> MilkSilhouetteRound | None:
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, character, status, winner_name, card_message_id, "
                "puzzle_image_key, attempts_json FROM milk_silhouette_rounds "
                "WHERE chat_hash = ? AND status = 'open' ORDER BY id DESC LIMIT 1",
                (chat_hash,),
            ).fetchone()
        return self._silhouette_round_from_row(row) if row is not None else None

    def has_open_silhouette_round(self, *, chat_id: str) -> bool:
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM milk_silhouette_rounds "
                "WHERE chat_hash = ? AND status = 'open' LIMIT 1",
                (chat_hash,),
            ).fetchone()
        return row is not None

    def silhouette_round_by_id(self, *, round_id: int) -> MilkSilhouetteRound | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, character, status, winner_name, card_message_id, "
                "puzzle_image_key, attempts_json FROM milk_silhouette_rounds WHERE id = ?",
                (round_id,),
            ).fetchone()
        return self._silhouette_round_from_row(row) if row is not None else None

    def silhouette_round_by_card(self, *, card_message_id: str) -> MilkSilhouetteRound | None:
        if not card_message_id:
            return None
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, character, status, winner_name, card_message_id, "
                "puzzle_image_key, attempts_json FROM milk_silhouette_rounds "
                "WHERE card_message_id = ? ORDER BY id DESC LIMIT 1",
                (card_message_id,),
            ).fetchone()
        return self._silhouette_round_from_row(row) if row is not None else None

    def bind_silhouette_card(
        self,
        *,
        round_id: int,
        card_message_id: str,
        puzzle_image_key: str = "",
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE milk_silhouette_rounds "
                "SET card_message_id = ?, puzzle_image_key = ? WHERE id = ?",
                (card_message_id, puzzle_image_key, round_id),
            )

    def record_silhouette_attempt(
        self,
        *,
        round_id: int,
        entry: str,
        max_items: int = 6,
    ) -> tuple[str, ...]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT attempts_json FROM milk_silhouette_rounds WHERE id = ?",
                (round_id,),
            ).fetchone()
            if row is None:
                return ()
            attempts = list(self._parse_silhouette_attempts(row["attempts_json"]))
            attempts.append(entry)
            attempts = attempts[-max_items:]
            connection.execute(
                "UPDATE milk_silhouette_rounds SET attempts_json = ? WHERE id = ?",
                (json.dumps(attempts, ensure_ascii=False), round_id),
            )
        return tuple(attempts)

    def start_silhouette_round(
        self,
        *,
        chat_id: str,
        character: str | None = None,
        close_previous: bool = False,
        max_open_per_chat: int = 15,
    ) -> MilkSilhouetteRound:
        chat_hash = self.identity_hash(chat_id)
        chosen = character if character in FAMILY_CHARACTERS else secrets.choice(FAMILY_CHARACTERS)
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            if close_previous:
                connection.execute(
                    "UPDATE milk_silhouette_rounds SET status = 'closed', settled_at = ? "
                    "WHERE chat_hash = ? AND status = 'open'",
                    (now, chat_hash),
                )
            cursor = connection.execute(
                "INSERT INTO milk_silhouette_rounds (chat_hash, character, status, created_at) "
                "VALUES (?, ?, 'open', ?)",
                (chat_hash, chosen, now),
            )
            round_id = int(cursor.lastrowid)
            if not close_previous and max_open_per_chat > 0:
                connection.execute(
                    """
                    UPDATE milk_silhouette_rounds
                    SET status = 'closed', settled_at = ?
                    WHERE chat_hash = ? AND status = 'open'
                      AND id NOT IN (
                          SELECT id FROM milk_silhouette_rounds
                          WHERE chat_hash = ? AND status = 'open'
                          ORDER BY id DESC LIMIT ?
                      )
                    """,
                    (now, chat_hash, chat_hash, max_open_per_chat),
                )
        return MilkSilhouetteRound(id=round_id, character=chosen, status="open")

    def close_silhouette_round(self, *, round_id: int) -> None:
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            connection.execute(
                "UPDATE milk_silhouette_rounds SET status = 'closed', settled_at = ? "
                "WHERE id = ? AND status = 'open'",
                (now, round_id),
            )

    def settle_silhouette_round(
        self,
        *,
        chat_id: str,
        guess: str,
        sender_id: str,
        display_name: str,
        round_id: int | None = None,
        card_message_id: str | None = None,
        raw_guess: str | None = None,
    ) -> MilkSilhouetteSettleResult | None:
        chat_hash = self.identity_hash(chat_id)
        user_hash = self.identity_hash(sender_id)
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            row: sqlite3.Row | None = None
            if card_message_id:
                row = connection.execute(
                    "SELECT id, character, status, winner_name, card_message_id, "
                    "puzzle_image_key, attempts_json FROM milk_silhouette_rounds "
                    "WHERE card_message_id = ? ORDER BY id DESC LIMIT 1",
                    (card_message_id,),
                ).fetchone()
            elif round_id is not None:
                row = connection.execute(
                    "SELECT id, character, status, winner_name, card_message_id, "
                    "puzzle_image_key, attempts_json FROM milk_silhouette_rounds WHERE id = ?",
                    (round_id,),
                ).fetchone()
            else:
                open_rows = connection.execute(
                    "SELECT id, character, status, winner_name, card_message_id, "
                    "puzzle_image_key, attempts_json FROM milk_silhouette_rounds "
                    "WHERE chat_hash = ? AND status = 'open' ORDER BY id DESC LIMIT 15",
                    (chat_hash,),
                ).fetchall()
                if not open_rows:
                    return None
                # 群里同时开着多道剪影题时，优先命中答案一致的那一题；都没命中则按最新题记录错误。
                row = next(
                    (candidate for candidate in open_rows if str(candidate["character"]) == guess),
                    open_rows[0],
                )
            if row is None:
                return None
            target_id = int(row["id"])
            answer = str(row["character"])
            card_id = row["card_message_id"]
            puzzle_key = str(row["puzzle_image_key"] or "")
            attempts = list(self._parse_silhouette_attempts(row["attempts_json"]))
            if str(row["status"]) != "open":
                return MilkSilhouetteSettleResult(
                    round_id=target_id,
                    character=answer,
                    correct=(guess == answer),
                    first_correct=False,
                    already_settled=True,
                    score=0,
                    winner_name=row["winner_name"],
                    card_message_id=card_id,
                    puzzle_image_key=puzzle_key,
                    attempts=tuple(attempts),
                )
            shown_guess = (raw_guess or guess).strip() or guess
            if guess != answer:
                attempts.append(f"{display_name} 猜「{shown_guess}」— 不对哦")
                attempts = attempts[-6:]
                connection.execute(
                    "UPDATE milk_silhouette_rounds SET attempts_json = ? WHERE id = ?",
                    (json.dumps(attempts, ensure_ascii=False), target_id),
                )
                return MilkSilhouetteSettleResult(
                    round_id=target_id,
                    character=answer,
                    correct=False,
                    first_correct=False,
                    already_settled=False,
                    score=0,
                    card_message_id=card_id,
                    puzzle_image_key=puzzle_key,
                    attempts=tuple(attempts),
                )
            attempts.append(f"{display_name} 猜「{shown_guess}」— 命中！")
            attempts = attempts[-6:]
            updated = connection.execute(
                "UPDATE milk_silhouette_rounds "
                "SET status = 'settled', winner_hash = ?, winner_name = ?, "
                "attempts_json = ?, settled_at = ? "
                "WHERE id = ? AND status = 'open'",
                (user_hash, display_name, json.dumps(attempts, ensure_ascii=False), now, target_id),
            ).rowcount
            if updated != 1:
                current = connection.execute(
                    "SELECT winner_name FROM milk_silhouette_rounds WHERE id = ?",
                    (target_id,),
                ).fetchone()
                return MilkSilhouetteSettleResult(
                    round_id=target_id,
                    character=answer,
                    correct=True,
                    first_correct=False,
                    already_settled=True,
                    score=0,
                    winner_name=current["winner_name"] if current else None,
                    card_message_id=card_id,
                    puzzle_image_key=puzzle_key,
                    attempts=tuple(attempts),
                )
            connection.execute(
                "INSERT INTO milk_silhouette_scores (chat_hash, user_hash, display_name, score, updated_at) "
                "VALUES (?, ?, ?, 1, ?) "
                "ON CONFLICT(chat_hash, user_hash) DO UPDATE SET "
                "score = score + 1, display_name = excluded.display_name, updated_at = excluded.updated_at",
                (chat_hash, user_hash, display_name, now),
            )
            score = int(
                connection.execute(
                    "SELECT score FROM milk_silhouette_scores WHERE chat_hash = ? AND user_hash = ?",
                    (chat_hash, user_hash),
                ).fetchone()[0]
            )
        unlock = self.record_milk_family_unlock(
            chat_id=chat_id,
            user_id=sender_id,
            character=answer,
            display_name=display_name,
            source="silhouette_guess",
        )
        return MilkSilhouetteSettleResult(
            round_id=target_id,
            character=answer,
            correct=True,
            first_correct=True,
            already_settled=False,
            score=score,
            unlock=unlock,
            winner_name=display_name,
            card_message_id=card_id,
            puzzle_image_key=puzzle_key,
            attempts=tuple(attempts),
        )

    def silhouette_ranking(self, *, chat_id: str, limit: int = 10) -> list[tuple[str, int]]:
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT display_name, score FROM milk_silhouette_scores "
                "WHERE chat_hash = ? ORDER BY score DESC, updated_at ASC LIMIT ?",
                (chat_hash, limit),
            ).fetchall()
        return [(str(r["display_name"] or "神秘奶友"), int(r["score"])) for r in rows]

    def random_group_opponent(
        self, *, chat_id: str, exclude_user_id: str,
    ) -> tuple[str, str] | None:
        """从本群成员中随机挑选一位对手，返回 (唯一标识, 展示奶名/昵称)。"""
        chat_hash = self.identity_hash(chat_id)
        exclude_hash = self.identity_hash(exclude_user_id)
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT g.user_hash, m.display_name, n.milk_name
                FROM milk_group_members g
                JOIN milk_family_members m ON m.user_hash = g.user_hash
                LEFT JOIN milk_names n ON n.user_hash = g.user_hash
                WHERE g.chat_hash = ? AND g.user_hash != ?
                """,
                (chat_hash, exclude_hash),
            ).fetchall()
        if not rows:
            return None
        row = secrets.choice(rows)
        label = str(row["milk_name"] or row["display_name"] or "神秘奶友")
        return f"member:{row['user_hash']}", label

    def record_milk_brawl(
        self,
        *,
        chat_id: str,
        winner_id: str,
        winner_name: str,
        loser_id: str,
        loser_name: str,
        reward: int = 2,
    ) -> tuple[MilkBrawlPlayerRecord, MilkBrawlPlayerRecord]:
        chat_hash = self.identity_hash(chat_id)
        win_hash = self.identity_hash(winner_id)
        lose_hash = self.identity_hash(loser_id)
        now = datetime.now(LOCAL_TIMEZONE).isoformat()
        with self._connect() as connection:
            for u_hash, name in ((win_hash, winner_name), (lose_hash, loser_name)):
                connection.execute(
                    "INSERT OR IGNORE INTO milk_brawl_stats "
                    "(chat_hash, user_hash, display_name, wins, losses, drumsticks, "
                    "win_streak, best_streak, updated_at) "
                    "VALUES (?, ?, ?, 0, 0, 5, 0, 0, ?)",
                    (chat_hash, u_hash, name, now),
                )
            w_row = connection.execute(
                "SELECT * FROM milk_brawl_stats WHERE chat_hash = ? AND user_hash = ?",
                (chat_hash, win_hash),
            ).fetchone()
            l_row = connection.execute(
                "SELECT * FROM milk_brawl_stats WHERE chat_hash = ? AND user_hash = ?",
                (chat_hash, lose_hash),
            ).fetchone()
            new_streak = int(w_row["win_streak"]) + 1
            best_streak = max(int(w_row["best_streak"]), new_streak)
            w_drumsticks = int(w_row["drumsticks"]) + reward
            l_drumsticks = max(0, int(l_row["drumsticks"]) - 1)
            connection.execute(
                "UPDATE milk_brawl_stats SET display_name = ?, wins = wins + 1, "
                "drumsticks = ?, win_streak = ?, best_streak = ?, updated_at = ? "
                "WHERE chat_hash = ? AND user_hash = ?",
                (winner_name, w_drumsticks, new_streak, best_streak, now, chat_hash, win_hash),
            )
            connection.execute(
                "UPDATE milk_brawl_stats SET display_name = ?, losses = losses + 1, "
                "drumsticks = ?, win_streak = 0, updated_at = ? "
                "WHERE chat_hash = ? AND user_hash = ?",
                (loser_name, l_drumsticks, now, chat_hash, lose_hash),
            )
            w_after = connection.execute(
                "SELECT * FROM milk_brawl_stats WHERE chat_hash = ? AND user_hash = ?",
                (chat_hash, win_hash),
            ).fetchone()
            l_after = connection.execute(
                "SELECT * FROM milk_brawl_stats WHERE chat_hash = ? AND user_hash = ?",
                (chat_hash, lose_hash),
            ).fetchone()
        return (
            MilkBrawlPlayerRecord(
                display_name=str(w_after["display_name"]),
                wins=int(w_after["wins"]),
                losses=int(w_after["losses"]),
                drumsticks=int(w_after["drumsticks"]),
                win_streak=int(w_after["win_streak"]),
                best_streak=int(w_after["best_streak"]),
            ),
            MilkBrawlPlayerRecord(
                display_name=str(l_after["display_name"]),
                wins=int(l_after["wins"]),
                losses=int(l_after["losses"]),
                drumsticks=int(l_after["drumsticks"]),
                win_streak=int(l_after["win_streak"]),
                best_streak=int(l_after["best_streak"]),
            ),
        )

    def milk_brawl_leaderboard(
        self, *, chat_id: str, limit: int = 10,
    ) -> list[MilkBrawlPlayerRecord]:
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM milk_brawl_stats WHERE chat_hash = ? "
                "ORDER BY drumsticks DESC, wins DESC, best_streak DESC LIMIT ?",
                (chat_hash, limit),
            ).fetchall()
        return [
            MilkBrawlPlayerRecord(
                display_name=str(r["display_name"] or "神秘奶友"),
                wins=int(r["wins"]),
                losses=int(r["losses"]),
                drumsticks=int(r["drumsticks"]),
                win_streak=int(r["win_streak"]),
                best_streak=int(r["best_streak"]),
            )
            for r in rows
        ]

    def add_hall_of_fame_quote(
        self,
        *,
        chat_id: str,
        source_message_id: str | None,
        author_id: str,
        author_name: str,
        author_milk_name: str,
        quote_text: str,
        roast_text: str,
        nominator_id: str,
        day: str | None = None,
    ) -> tuple[HallOfFameRecord, bool]:
        """收录一条群聊名场面；若同一消息或同一人同原话已收录则返回原记录。"""
        chat_hash = self.identity_hash(chat_id)
        author_hash = self.identity_hash(author_id or author_name or "unknown")
        nominator_hash = self.identity_hash(nominator_id)
        cleaned_quote = quote_text.strip()
        now_dt = datetime.now(LOCAL_TIMEZONE)
        now = now_dt.isoformat()
        created_day = day or now_dt.date().isoformat()
        with self._connect() as connection:
            existing = None
            if source_message_id:
                existing = connection.execute(
                    "SELECT * FROM hall_of_fame_quotes "
                    "WHERE chat_hash = ? AND source_message_id = ? LIMIT 1",
                    (chat_hash, source_message_id),
                ).fetchone()
            if existing is None:
                existing = connection.execute(
                    "SELECT * FROM hall_of_fame_quotes "
                    "WHERE chat_hash = ? AND author_hash = ? AND quote_text = ? LIMIT 1",
                    (chat_hash, author_hash, cleaned_quote),
                ).fetchone()
            if existing is not None:
                return (
                    HallOfFameRecord(
                        id=int(existing["id"]),
                        entry_no=int(existing["entry_no"]),
                        author_id=str(existing["author_id"] or ""),
                        author_name=str(existing["author_name"]),
                        author_milk_name=str(existing["author_milk_name"] or ""),
                        quote_text=str(existing["quote_text"]),
                        roast_text=str(existing["roast_text"]),
                        created_day=str(existing["created_day"]),
                    ),
                    False,
                )
            next_no = int(
                connection.execute(
                    "SELECT COALESCE(MAX(entry_no), 0) + 1 FROM hall_of_fame_quotes "
                    "WHERE chat_hash = ?",
                    (chat_hash,),
                ).fetchone()[0]
            )
            cursor = connection.execute(
                "INSERT INTO hall_of_fame_quotes "
                "(chat_hash, entry_no, source_message_id, author_id, author_hash, "
                "author_name, author_milk_name, quote_text, roast_text, nominator_hash, "
                "created_at, created_day) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    chat_hash,
                    next_no,
                    source_message_id,
                    author_id,
                    author_hash,
                    author_name,
                    author_milk_name,
                    cleaned_quote,
                    roast_text,
                    nominator_hash,
                    now,
                    created_day,
                ),
            )
            record_id = int(cursor.lastrowid)
        return (
            HallOfFameRecord(
                id=record_id,
                entry_no=next_no,
                author_id=author_id,
                author_name=author_name,
                author_milk_name=author_milk_name,
                quote_text=cleaned_quote,
                roast_text=roast_text,
                created_day=created_day,
            ),
            True,
        )

    def random_hall_of_fame_quote(self, *, chat_id: str) -> HallOfFameRecord | None:
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM hall_of_fame_quotes WHERE chat_hash = ?",
                (chat_hash,),
            ).fetchall()
        if not rows:
            return None
        row = secrets.choice(rows)
        return HallOfFameRecord(
            id=int(row["id"]),
            entry_no=int(row["entry_no"]),
            author_id=str(row["author_id"] or ""),
            author_name=str(row["author_name"]),
            author_milk_name=str(row["author_milk_name"] or ""),
            quote_text=str(row["quote_text"]),
            roast_text=str(row["roast_text"]),
            created_day=str(row["created_day"]),
        )

    def hall_of_fame_summary(
        self, *, chat_id: str, limit: int = 8,
    ) -> tuple[int, list[HallOfFameRecord], list[tuple[str, int]]]:
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            total = int(
                connection.execute(
                    "SELECT COUNT(*) FROM hall_of_fame_quotes WHERE chat_hash = ?",
                    (chat_hash,),
                ).fetchone()[0]
            )
            recent_rows = connection.execute(
                "SELECT * FROM hall_of_fame_quotes WHERE chat_hash = ? "
                "ORDER BY entry_no DESC LIMIT ?",
                (chat_hash, limit),
            ).fetchall()
            top_rows = connection.execute(
                "SELECT COALESCE(NULLIF(MAX(author_milk_name), ''), MAX(author_name)) AS label, "
                "COUNT(*) AS cnt FROM hall_of_fame_quotes WHERE chat_hash = ? "
                "GROUP BY author_hash ORDER BY cnt DESC LIMIT 5",
                (chat_hash,),
            ).fetchall()
        recent = [
            HallOfFameRecord(
                id=int(row["id"]),
                entry_no=int(row["entry_no"]),
                author_id=str(row["author_id"] or ""),
                author_name=str(row["author_name"]),
                author_milk_name=str(row["author_milk_name"] or ""),
                quote_text=str(row["quote_text"]),
                roast_text=str(row["roast_text"]),
                created_day=str(row["created_day"]),
            )
            for row in recent_rows
        ]
        top_authors = [(str(r["label"] or "神秘奶友"), int(r["cnt"])) for r in top_rows]
        return total, recent, top_authors

    # ------------------------------------------------------------------
    # 1v1 双向自由结亲 & 24 小时产奶蛋 & 私聊敲蛋孵娃
    # ------------------------------------------------------------------

    MILK_EGG_INTERVAL_HOURS = 24
    FREE_KINSHIP_PROPOSAL_TTL_HOURS = 24

    @staticmethod
    def _row_to_free_kinship(row: sqlite3.Row) -> FreeKinshipBond:
        return FreeKinshipBond(
            id=int(row["id"]),
            chat_hash=str(row["chat_hash"]),
            chat_id=str(row["chat_id"] or ""),
            user_a_hash=str(row["user_a_hash"]),
            user_b_hash=str(row["user_b_hash"]),
            user_a_open_id=str(row["user_a_open_id"] or ""),
            user_b_open_id=str(row["user_b_open_id"] or ""),
            user_a_name=str(row["user_a_name"] or ""),
            user_b_name=str(row["user_b_name"] or ""),
            proposer_hash=str(row["proposer_hash"]),
            status=str(row["status"]),
            card_message_id=str(row["card_message_id"]) if row["card_message_id"] else None,
            created_at=str(row["created_at"]),
            accepted_at=str(row["accepted_at"]) if row["accepted_at"] else None,
            dissolved_at=str(row["dissolved_at"]) if row["dissolved_at"] else None,
            next_egg_at=str(row["next_egg_at"]) if row["next_egg_at"] else None,
        )

    @staticmethod
    def _row_to_milk_egg(row: sqlite3.Row) -> MilkEggRecord:
        return MilkEggRecord(
            id=int(row["id"]),
            bond_id=int(row["bond_id"]),
            chat_hash=str(row["chat_hash"]),
            chat_id=str(row["chat_id"] or ""),
            parent_a_hash=str(row["parent_a_hash"]),
            parent_b_hash=str(row["parent_b_hash"]),
            parent_a_open_id=str(row["parent_a_open_id"] or ""),
            parent_b_open_id=str(row["parent_b_open_id"] or ""),
            parent_a_name=str(row["parent_a_name"] or ""),
            parent_b_name=str(row["parent_b_name"] or ""),
            egg_flavor=str(row["egg_flavor"] or ""),
            status=str(row["status"]),
            dm_notified_at=str(row["dm_notified_at"]) if row["dm_notified_at"] else None,
            hatched_by_hash=str(row["hatched_by_hash"]) if row["hatched_by_hash"] else None,
            hatched_character=str(row["hatched_character"]) if row["hatched_character"] else None,
            created_at=str(row["created_at"]),
            hatched_at=str(row["hatched_at"]) if row["hatched_at"] else None,
        )

    def _unlock_milk_family_in_tx(
        self,
        connection: sqlite3.Connection,
        *,
        chat_hash: str,
        user_hash: str,
        character: str,
        display_name: str,
        source: str,
        now_iso: str,
    ) -> MilkFamilyUnlockRecord:
        clean_name = display_name.strip()
        group_existing = connection.execute(
            "SELECT 1 FROM milk_family_collection WHERE chat_hash = ? AND character = ? LIMIT 1",
            (chat_hash, character),
        ).fetchone()
        is_group_first = group_existing is None
        existing = connection.execute(
            "SELECT draw_count FROM milk_family_collection "
            "WHERE chat_hash = ? AND user_hash = ? AND character = ?",
            (chat_hash, user_hash, character),
        ).fetchone()
        if existing is None:
            is_first_time = True
            draw_count = 1
            connection.execute(
                "INSERT INTO milk_family_collection "
                "(chat_hash, user_hash, display_name, character, draw_count, "
                "first_obtained_at, last_obtained_at, first_source) "
                "VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                (chat_hash, user_hash, clean_name, character, now_iso, now_iso, source),
            )
        else:
            is_first_time = False
            draw_count = int(existing["draw_count"]) + 1
            connection.execute(
                "UPDATE milk_family_collection "
                "SET draw_count = ?, last_obtained_at = ?, "
                "display_name = CASE WHEN ? != '' THEN ? ELSE display_name END "
                "WHERE chat_hash = ? AND user_hash = ? AND character = ?",
                (draw_count, now_iso, clean_name, clean_name, chat_hash, user_hash, character),
            )
        unlocked_total = int(
            connection.execute(
                "SELECT COUNT(*) FROM milk_family_collection "
                "WHERE chat_hash = ? AND user_hash = ? AND draw_count > 0",
                (chat_hash, user_hash),
            ).fetchone()[0]
        )
        return MilkFamilyUnlockRecord(
            character=character,
            is_first_time=is_first_time,
            is_group_first=is_group_first,
            draw_count=draw_count,
            unlocked_total=unlocked_total,
            total_characters=len(FAMILY_CHARACTERS),
        )

    def propose_free_kinship(
        self,
        *,
        chat_id: str,
        proposer_id: str,
        proposer_open_id: str,
        proposer_name: str,
        target_id: str,
        target_open_id: str,
        target_name: str,
        now: datetime | None = None,
    ) -> tuple[FreeKinshipBond | None, str]:
        """发起 1v1 双向自由结奶亲邀请。"""
        chat_hash = self.identity_hash(chat_id)
        proposer_hash = self.identity_hash(proposer_id)
        target_hash = self.identity_hash(target_id)
        if proposer_hash == target_hash:
            return None, "self"
        current = now or datetime.now(LOCAL_TIMEZONE)
        now_iso = current.isoformat()
        expire_before = (current - timedelta(hours=self.FREE_KINSHIP_PROPOSAL_TTL_HOURS)).isoformat()

        with self._connect() as connection:
            connection.execute(
                "UPDATE milk_free_kinships SET status = 'expired' "
                "WHERE chat_hash = ? AND status = 'pending' AND created_at < ?",
                (chat_hash, expire_before),
            )
            proposer_active = connection.execute(
                "SELECT * FROM milk_free_kinships "
                "WHERE chat_hash = ? AND status = 'active' "
                "AND (user_a_hash = ? OR user_b_hash = ?) LIMIT 1",
                (chat_hash, proposer_hash, proposer_hash),
            ).fetchone()
            if proposer_active is not None:
                return self._row_to_free_kinship(proposer_active), "proposer_busy"

            target_active = connection.execute(
                "SELECT * FROM milk_free_kinships "
                "WHERE chat_hash = ? AND status = 'active' "
                "AND (user_a_hash = ? OR user_b_hash = ?) LIMIT 1",
                (chat_hash, target_hash, target_hash),
            ).fetchone()
            if target_active is not None:
                return self._row_to_free_kinship(target_active), "target_busy"

            existing_pending = connection.execute(
                "SELECT * FROM milk_free_kinships "
                "WHERE chat_hash = ? AND status = 'pending' "
                "AND ((user_a_hash = ? AND user_b_hash = ?) OR (user_a_hash = ? AND user_b_hash = ?)) "
                "ORDER BY id DESC LIMIT 1",
                (chat_hash, proposer_hash, target_hash, target_hash, proposer_hash),
            ).fetchone()
            if existing_pending is not None:
                return self._row_to_free_kinship(existing_pending), "already_pending"

            cursor = connection.execute(
                "INSERT INTO milk_free_kinships "
                "(chat_hash, chat_id, user_a_hash, user_b_hash, user_a_open_id, user_b_open_id, "
                "user_a_name, user_b_name, proposer_hash, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
                (
                    chat_hash,
                    chat_id,
                    proposer_hash,
                    target_hash,
                    proposer_open_id,
                    target_open_id,
                    proposer_name.strip() or "神秘奶友",
                    target_name.strip() or "神秘奶友",
                    proposer_hash,
                    now_iso,
                ),
            )
            row = connection.execute(
                "SELECT * FROM milk_free_kinships WHERE id = ?",
                (int(cursor.lastrowid),),
            ).fetchone()
        return self._row_to_free_kinship(row), "ok"

    def set_free_kinship_card_message(self, bond_id: int, message_id: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE milk_free_kinships SET card_message_id = ? WHERE id = ?",
                (message_id, bond_id),
            )

    def free_kinship_by_id(self, bond_id: int) -> FreeKinshipBond | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM milk_free_kinships WHERE id = ?",
                (bond_id,),
            ).fetchone()
        return self._row_to_free_kinship(row) if row is not None else None

    def respond_free_kinship(
        self,
        *,
        bond_id: int,
        responder_id: str,
        accept: bool,
        allow_any_responder: bool = False,
        now: datetime | None = None,
    ) -> tuple[FreeKinshipBond | None, str]:
        """点击同意或婉拒 1v1 结奶亲。"""
        responder_hash = self.identity_hash(responder_id)
        current = now or datetime.now(LOCAL_TIMEZONE)
        now_iso = current.isoformat()
        next_egg_iso = (current + timedelta(hours=self.MILK_EGG_INTERVAL_HOURS)).isoformat()

        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM milk_free_kinships WHERE id = ?",
                (bond_id,),
            ).fetchone()
            if row is None:
                return None, "not_found"
            bond = self._row_to_free_kinship(row)
            if bond.status != "pending":
                return bond, f"already_{bond.status}"
            if not allow_any_responder and responder_hash != bond.user_b_hash:
                return bond, "not_target"
            created_dt = datetime.fromisoformat(bond.created_at)
            if current - created_dt > timedelta(hours=self.FREE_KINSHIP_PROPOSAL_TTL_HOURS):
                connection.execute(
                    "UPDATE milk_free_kinships SET status = 'expired' WHERE id = ?",
                    (bond_id,),
                )
                row = connection.execute(
                    "SELECT * FROM milk_free_kinships WHERE id = ?", (bond_id,),
                ).fetchone()
                return self._row_to_free_kinship(row), "expired"

            if not accept:
                connection.execute(
                    "UPDATE milk_free_kinships SET status = 'rejected' WHERE id = ?",
                    (bond_id,),
                )
                row = connection.execute(
                    "SELECT * FROM milk_free_kinships WHERE id = ?", (bond_id,),
                ).fetchone()
                return self._row_to_free_kinship(row), "rejected"

            # 再次检查双方是否已被别人抢先绑定
            busy = connection.execute(
                "SELECT 1 FROM milk_free_kinships "
                "WHERE chat_hash = ? AND status = 'active' "
                "AND (user_a_hash IN (?, ?) OR user_b_hash IN (?, ?)) LIMIT 1",
                (
                    bond.chat_hash,
                    bond.user_a_hash,
                    bond.user_b_hash,
                    bond.user_a_hash,
                    bond.user_b_hash,
                ),
            ).fetchone()
            if busy is not None:
                connection.execute(
                    "UPDATE milk_free_kinships SET status = 'expired' WHERE id = ?",
                    (bond_id,),
                )
                row = connection.execute(
                    "SELECT * FROM milk_free_kinships WHERE id = ?", (bond_id,),
                ).fetchone()
                return self._row_to_free_kinship(row), "already_busy"

            connection.execute(
                "UPDATE milk_free_kinships "
                "SET status = 'active', accepted_at = ?, next_egg_at = ? "
                "WHERE id = ?",
                (now_iso, next_egg_iso, bond_id),
            )
            # 清理双方在该群里其余待处理的求亲单
            connection.execute(
                "UPDATE milk_free_kinships SET status = 'expired' "
                "WHERE chat_hash = ? AND status = 'pending' AND id != ? "
                "AND (user_a_hash IN (?, ?) OR user_b_hash IN (?, ?))",
                (
                    bond.chat_hash,
                    bond_id,
                    bond.user_a_hash,
                    bond.user_b_hash,
                    bond.user_a_hash,
                    bond.user_b_hash,
                ),
            )
            row = connection.execute(
                "SELECT * FROM milk_free_kinships WHERE id = ?", (bond_id,),
            ).fetchone()
        return self._row_to_free_kinship(row), "accepted"

    def cancel_free_kinship(
        self,
        *,
        bond_id: int,
        proposer_id: str,
        now: datetime | None = None,
    ) -> tuple[FreeKinshipBond | None, str]:
        """发起人撤回尚未响应的 1v1 自由结奶亲邀请。"""
        proposer_hash = self.identity_hash(proposer_id)
        now_iso = (now or datetime.now(LOCAL_TIMEZONE)).isoformat()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM milk_free_kinships WHERE id = ?",
                (bond_id,),
            ).fetchone()
            if row is None:
                return None, "not_found"
            bond = self._row_to_free_kinship(row)
            if bond.status != "pending":
                return bond, f"already_{bond.status}"
            if proposer_hash != bond.proposer_hash:
                return bond, "not_proposer"
            connection.execute(
                "UPDATE milk_free_kinships SET status = 'cancelled', dissolved_at = ? WHERE id = ?",
                (now_iso, bond_id),
            )
            updated = connection.execute(
                "SELECT * FROM milk_free_kinships WHERE id = ?", (bond_id,),
            ).fetchone()
        return self._row_to_free_kinship(updated), "cancelled"

    def dissolve_free_kinship(
        self,
        *,
        user_id: str,
        chat_id: str | None = None,
        now: datetime | None = None,
    ) -> tuple[FreeKinshipBond | None, str]:
        """解除当前 1v1 自由奶亲（未孵化的奶蛋随之一并过期）。"""
        user_hash = self.identity_hash(user_id)
        now_iso = (now or datetime.now(LOCAL_TIMEZONE)).isoformat()
        with self._connect() as connection:
            if chat_id:
                chat_hash = self.identity_hash(chat_id)
                row = connection.execute(
                    "SELECT * FROM milk_free_kinships "
                    "WHERE chat_hash = ? AND status = 'active' "
                    "AND (user_a_hash = ? OR user_b_hash = ?) LIMIT 1",
                    (chat_hash, user_hash, user_hash),
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT * FROM milk_free_kinships "
                    "WHERE status = 'active' AND (user_a_hash = ? OR user_b_hash = ?) "
                    "ORDER BY accepted_at DESC LIMIT 1",
                    (user_hash, user_hash),
                ).fetchone()
            if row is None:
                return None, "none"
            bond_id = int(row["id"])
            connection.execute(
                "UPDATE milk_free_kinships SET status = 'dissolved', dissolved_at = ? WHERE id = ?",
                (now_iso, bond_id),
            )
            connection.execute(
                "UPDATE milk_eggs SET status = 'expired' WHERE bond_id = ? AND status = 'ready'",
                (bond_id,),
            )
            updated = connection.execute(
                "SELECT * FROM milk_free_kinships WHERE id = ?", (bond_id,),
            ).fetchone()
        return self._row_to_free_kinship(updated), "dissolved"

    def active_free_kinship_for_user(
        self, *, user_id: str, chat_id: str | None = None,
    ) -> FreeKinshipBond | None:
        user_hash = self.identity_hash(user_id)
        with self._connect() as connection:
            if chat_id:
                chat_hash = self.identity_hash(chat_id)
                row = connection.execute(
                    "SELECT * FROM milk_free_kinships "
                    "WHERE chat_hash = ? AND status = 'active' "
                    "AND (user_a_hash = ? OR user_b_hash = ?) LIMIT 1",
                    (chat_hash, user_hash, user_hash),
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT * FROM milk_free_kinships "
                    "WHERE status = 'active' AND (user_a_hash = ? OR user_b_hash = ?) "
                    "ORDER BY accepted_at DESC LIMIT 1",
                    (user_hash, user_hash),
                ).fetchone()
        return self._row_to_free_kinship(row) if row is not None else None

    def active_free_kinships_for_user(self, *, user_id: str) -> list[FreeKinshipBond]:
        user_hash = self.identity_hash(user_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM milk_free_kinships "
                "WHERE status = 'active' AND (user_a_hash = ? OR user_b_hash = ?) "
                "ORDER BY accepted_at DESC",
                (user_hash, user_hash),
            ).fetchall()
        return [self._row_to_free_kinship(row) for row in rows]

    def spawn_due_milk_eggs(self, *, now: datetime | None = None) -> list[MilkEggRecord]:
        """扫描满 24 小时且当前无待孵奶蛋的 1v1 奶亲，生成新奶蛋。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        now_iso = current.isoformat()
        spawned: list[MilkEggRecord] = []
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM milk_free_kinships "
                "WHERE status = 'active' AND next_egg_at IS NOT NULL AND next_egg_at <= ?",
                (now_iso,),
            ).fetchall()
            for row in rows:
                bond = self._row_to_free_kinship(row)
                existing_ready = connection.execute(
                    "SELECT 1 FROM milk_eggs WHERE bond_id = ? AND status = 'ready' LIMIT 1",
                    (bond.id,),
                ).fetchone()
                if existing_ready is not None:
                    continue
                flavor = pick_milk_egg_flavor(bond.id, now_iso)
                cursor = connection.execute(
                    "INSERT INTO milk_eggs "
                    "(bond_id, chat_hash, chat_id, parent_a_hash, parent_b_hash, "
                    "parent_a_open_id, parent_b_open_id, parent_a_name, parent_b_name, "
                    "egg_flavor, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ready', ?)",
                    (
                        bond.id,
                        bond.chat_hash,
                        bond.chat_id,
                        bond.user_a_hash,
                        bond.user_b_hash,
                        bond.user_a_open_id,
                        bond.user_b_open_id,
                        bond.user_a_name,
                        bond.user_b_name,
                        flavor,
                        now_iso,
                    ),
                )
                egg_row = connection.execute(
                    "SELECT * FROM milk_eggs WHERE id = ?",
                    (int(cursor.lastrowid),),
                ).fetchone()
                if egg_row is not None:
                    spawned.append(self._row_to_milk_egg(egg_row))
        return spawned

    def pending_dm_milk_eggs(self) -> list[MilkEggRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM milk_eggs WHERE status = 'ready' AND dm_notified_at IS NULL "
                "ORDER BY id ASC",
            ).fetchall()
        return [self._row_to_milk_egg(row) for row in rows]

    def mark_milk_egg_dm_notified(
        self, egg_id: int, *, now: datetime | None = None,
    ) -> None:
        now_iso = (now or datetime.now(LOCAL_TIMEZONE)).isoformat()
        with self._connect() as connection:
            connection.execute(
                "UPDATE milk_eggs SET dm_notified_at = ? WHERE id = ?",
                (now_iso, egg_id),
            )

    def milk_egg_by_id(self, egg_id: int) -> MilkEggRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM milk_eggs WHERE id = ?", (egg_id,),
            ).fetchone()
        return self._row_to_milk_egg(row) if row is not None else None

    def ready_milk_eggs_for_user(
        self, *, user_id: str, chat_id: str | None = None,
    ) -> list[MilkEggRecord]:
        user_hash = self.identity_hash(user_id)
        with self._connect() as connection:
            if chat_id:
                chat_hash = self.identity_hash(chat_id)
                rows = connection.execute(
                    "SELECT * FROM milk_eggs "
                    "WHERE chat_hash = ? AND status = 'ready' "
                    "AND (parent_a_hash = ? OR parent_b_hash = ?) "
                    "ORDER BY id ASC",
                    (chat_hash, user_hash, user_hash),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM milk_eggs "
                    "WHERE status = 'ready' AND (parent_a_hash = ? OR parent_b_hash = ?) "
                    "ORDER BY id ASC",
                    (user_hash, user_hash),
                ).fetchall()
        return [self._row_to_milk_egg(row) for row in rows]

    def hatched_eggs_for_bond(self, bond_id: int, *, limit: int = 12) -> list[MilkEggRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM milk_eggs WHERE bond_id = ? AND status = 'hatched' "
                "ORDER BY id DESC LIMIT ?",
                (bond_id, limit),
            ).fetchall()
        return [self._row_to_milk_egg(row) for row in rows]

    def hatch_milk_egg(
        self,
        *,
        egg_id: int,
        hatcher_id: str,
        now: datetime | None = None,
    ) -> tuple[MilkEggHatchResult | None, str]:
        """敲开奶蛋孵化 108 位奶家族成员之一，并同步解锁给双亲。"""
        hatcher_hash = self.identity_hash(hatcher_id)
        current = now or datetime.now(LOCAL_TIMEZONE)
        now_iso = current.isoformat()
        next_egg_iso = (current + timedelta(hours=self.MILK_EGG_INTERVAL_HOURS)).isoformat()

        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM milk_eggs WHERE id = ?", (egg_id,),
            ).fetchone()
            if row is None:
                return None, "not_found"
            egg = self._row_to_milk_egg(row)
            if hatcher_hash not in {egg.parent_a_hash, egg.parent_b_hash}:
                return None, "not_parent"
            if egg.status != "ready":
                return None, f"already_{egg.status}"

            # 统计双亲已解锁的角色，给双方都未解锁的角色 3 倍权重，大幅提升孵出新成员的爽感
            unlocked_a = {
                str(r["character"])
                for r in connection.execute(
                    "SELECT character FROM milk_family_collection "
                    "WHERE chat_hash = ? AND user_hash = ? AND draw_count > 0",
                    (egg.chat_hash, egg.parent_a_hash),
                ).fetchall()
            }
            unlocked_b = {
                str(r["character"])
                for r in connection.execute(
                    "SELECT character FROM milk_family_collection "
                    "WHERE chat_hash = ? AND user_hash = ? AND draw_count > 0",
                    (egg.chat_hash, egg.parent_b_hash),
                ).fetchall()
            }
            pool = [c for c in FAMILY_CHARACTERS if c not in FAMILY_EASTER_EGG_CHARACTERS]
            weighted_pool: list[str] = []
            for character in pool:
                a_has = character in unlocked_a
                b_has = character in unlocked_b
                if not a_has and not b_has:
                    weight = 3
                elif not a_has or not b_has:
                    weight = 2
                else:
                    weight = 1
                weighted_pool.extend([character] * weight)
            character = secrets.choice(weighted_pool)

            unlock_a = self._unlock_milk_family_in_tx(
                connection,
                chat_hash=egg.chat_hash,
                user_hash=egg.parent_a_hash,
                character=character,
                display_name=egg.parent_a_name,
                source="milk_egg",
                now_iso=now_iso,
            )
            unlock_b = self._unlock_milk_family_in_tx(
                connection,
                chat_hash=egg.chat_hash,
                user_hash=egg.parent_b_hash,
                character=character,
                display_name=egg.parent_b_name,
                source="milk_egg",
                now_iso=now_iso,
            )

            connection.execute(
                "UPDATE milk_eggs "
                "SET status = 'hatched', hatched_by_hash = ?, hatched_character = ?, hatched_at = ? "
                "WHERE id = ?",
                (hatcher_hash, character, now_iso, egg_id),
            )
            connection.execute(
                "UPDATE milk_free_kinships SET next_egg_at = ? WHERE id = ? AND status = 'active'",
                (next_egg_iso, egg.bond_id),
            )
            updated_row = connection.execute(
                "SELECT * FROM milk_eggs WHERE id = ?", (egg_id,),
            ).fetchone()

        return (
            MilkEggHatchResult(
                egg=self._row_to_milk_egg(updated_row),
                character=character,
                parent_a_unlock=unlock_a,
                parent_b_unlock=unlock_b,
            ),
            "hatched",
        )

    # ------------------------------------------------------------------
    # 奶力 Plan 钱包与活跃度结算账本
    # ------------------------------------------------------------------

    _MILK_PLAN_BASE_FLOOR_CENTS = 5_000  # 每月保底 $50.00 奶币
    _MILK_PLAN_IMAGE_REWARD_CENTS = 200  # 本月每张奶图 +$2.00（上限 $200）
    _MILK_PLAN_IMAGE_CAP_CENTS = 20_000
    _MILK_PLAN_FORTUNE_REWARD_CENTS = 300  # 本月每次抽奶签 +$3.00（上限 $90）
    _MILK_PLAN_FORTUNE_CAP_CENTS = 9_000
    _MILK_PLAN_GUESS_REWARD_CENTS = 200  # 累计猜图/剪影每胜场 +$2.00（上限 $100）
    _MILK_PLAN_GUESS_CAP_CENTS = 10_000
    _MILK_PLAN_BRAWL_REWARD_CENTS = 300  # 大乱斗每胜场 +$3.00（上限 $90）
    _MILK_PLAN_BRAWL_CAP_CENTS = 9_000
    _MILK_PLAN_COLLECTION_REWARD_CENTS = 150  # 奶家族图鉴每解锁 1 个 +$1.50（上限 $150）
    _MILK_PLAN_COLLECTION_CAP_CENTS = 15_000

    def _compute_milk_plan_activity(
        self,
        connection: sqlite3.Connection,
        user_hash: str,
        month_key: str,
    ) -> tuple[int, int, int, int, int, int]:
        """根据真实活跃度实时结算月度基础奶力（单位：分）。"""
        month_prefix = f"{month_key}-%"
        img_row = connection.execute(
            "SELECT COUNT(*) AS cnt FROM observations "
            "WHERE sender_hash = ? AND accepted = 1 AND observed_day LIKE ?",
            (user_hash, month_prefix),
        ).fetchone()
        monthly_images = int(img_row["cnt"]) if img_row else 0

        fortune_row = connection.execute(
            "SELECT COUNT(*) AS cnt FROM milk_fortunes "
            "WHERE sender_hash = ? AND fortune_day LIKE ?",
            (user_hash, month_prefix),
        ).fetchone()
        monthly_fortunes = int(fortune_row["cnt"]) if fortune_row else 0

        guess_row = connection.execute(
            "SELECT COALESCE(SUM(wins), 0) AS total FROM guess_scores WHERE sender_hash = ?",
            (user_hash,),
        ).fetchone()
        sil_row = connection.execute(
            "SELECT COALESCE(SUM(score), 0) AS total FROM milk_silhouette_scores "
            "WHERE user_hash = ?",
            (user_hash,),
        ).fetchone()
        guess_wins = (int(guess_row["total"]) if guess_row else 0) + (
            int(sil_row["total"]) if sil_row else 0
        )

        brawl_row = connection.execute(
            "SELECT COALESCE(SUM(wins), 0) AS total FROM milk_brawl_stats WHERE user_hash = ?",
            (user_hash,),
        ).fetchone()
        brawl_wins = int(brawl_row["total"]) if brawl_row else 0

        col_row = connection.execute(
            "SELECT COUNT(DISTINCT character) AS cnt FROM milk_family_collection "
            "WHERE user_hash = ?",
            (user_hash,),
        ).fetchone()
        collection_count = int(col_row["cnt"]) if col_row else 0

        base_quota_cents = (
            self._MILK_PLAN_BASE_FLOOR_CENTS
            + min(monthly_images * self._MILK_PLAN_IMAGE_REWARD_CENTS, self._MILK_PLAN_IMAGE_CAP_CENTS)
            + min(monthly_fortunes * self._MILK_PLAN_FORTUNE_REWARD_CENTS, self._MILK_PLAN_FORTUNE_CAP_CENTS)
            + min(guess_wins * self._MILK_PLAN_GUESS_REWARD_CENTS, self._MILK_PLAN_GUESS_CAP_CENTS)
            + min(brawl_wins * self._MILK_PLAN_BRAWL_REWARD_CENTS, self._MILK_PLAN_BRAWL_CAP_CENTS)
            + min(
                collection_count * self._MILK_PLAN_COLLECTION_REWARD_CENTS,
                self._MILK_PLAN_COLLECTION_CAP_CENTS,
            )
        )
        return (
            base_quota_cents,
            monthly_images,
            monthly_fortunes,
            guess_wins,
            brawl_wins,
            collection_count,
        )

    def _load_milk_plan_wallet_in_tx(
        self,
        connection: sqlite3.Connection,
        user_hash: str,
        month_key: str,
        *,
        display_name: str = "",
        now_iso: str,
    ) -> MilkPlanWalletSnapshot:
        (
            base_quota_cents,
            monthly_images,
            monthly_fortunes,
            guess_wins,
            brawl_wins,
            collection_count,
        ) = self._compute_milk_plan_activity(connection, user_hash, month_key)

        row = connection.execute(
            "SELECT * FROM milk_plan_wallets WHERE user_hash = ? AND month_key = ?",
            (user_hash, month_key),
        ).fetchone()
        clean_name = display_name.strip()
        if row is None:
            connection.execute(
                "INSERT INTO milk_plan_wallets "
                "(user_hash, month_key, display_name, base_quota_cents, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_hash, month_key, clean_name, base_quota_cents, now_iso),
            )
            base_spent = 0
            booster_total = 0
            booster_spent = 0
            booster_count = 0
            resolved_name = clean_name
        else:
            resolved_name = clean_name or str(row["display_name"] or "")
            base_spent = int(row["base_spent_cents"])
            booster_total = int(row["booster_total_cents"])
            booster_spent = int(row["booster_spent_cents"])
            booster_count = int(row["booster_count"])
            if int(row["base_quota_cents"]) != base_quota_cents or (
                clean_name and clean_name != str(row["display_name"] or "")
            ):
                connection.execute(
                    "UPDATE milk_plan_wallets "
                    "SET base_quota_cents = ?, display_name = ?, updated_at = ? "
                    "WHERE user_hash = ? AND month_key = ?",
                    (base_quota_cents, resolved_name, now_iso, user_hash, month_key),
                )

        return MilkPlanWalletSnapshot(
            user_hash=user_hash,
            month_key=month_key,
            display_name=resolved_name or "奶家人",
            base_quota_cents=base_quota_cents,
            base_spent_cents=base_spent,
            booster_total_cents=booster_total,
            booster_spent_cents=booster_spent,
            booster_count=booster_count,
            monthly_milk_images=monthly_images,
            monthly_fortunes=monthly_fortunes,
            guess_wins=guess_wins,
            brawl_wins=brawl_wins,
            collection_count=collection_count,
        )

    def get_milk_plan_wallet(
        self,
        user_id: str,
        *,
        display_name: str = "",
        now: datetime | None = None,
    ) -> MilkPlanWalletSnapshot:
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        user_hash = self.identity_hash(user_id)
        with self._connect() as connection:
            return self._load_milk_plan_wallet_in_tx(
                connection,
                user_hash,
                month_key,
                display_name=display_name,
                now_iso=now_iso,
            )

    def transfer_milk_plan(
        self,
        *,
        order_id: str,
        chat_id: str,
        from_user_id: str,
        from_name: str,
        to_user_id: str,
        to_name: str,
        amount_cents: int,
        subsidy_cny_cents: int = 0,
        reason: str = "",
        now: datetime | None = None,
    ) -> tuple[MilkPlanTransferResult | None, str]:
        """原子扣减付款方奶力并记入收款方鸡腿加量包。"""
        if amount_cents <= 0:
            return None, "invalid_amount"
        from_hash = self.identity_hash(from_user_id)
        to_hash = self.identity_hash(to_user_id)
        if from_hash == to_hash:
            return None, "self_transfer"

        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        chat_hash = self.identity_hash(chat_id)
        clean_order = order_id.strip() or None

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if clean_order:
                existing = connection.execute(
                    "SELECT 1 FROM milk_plan_ledger WHERE order_id = ?",
                    (clean_order,),
                ).fetchone()
                if existing is not None:
                    return None, "duplicate"

            payer = self._load_milk_plan_wallet_in_tx(
                connection,
                from_hash,
                month_key,
                display_name=from_name,
                now_iso=now_iso,
            )
            if payer.total_available_cents < amount_cents:
                return None, "insufficient_balance"

            # 优先扣月度基础奶力，不够再扣自己的加量包。
            from_base = min(payer.base_remaining_cents, amount_cents)
            from_booster = amount_cents - from_base
            connection.execute(
                "UPDATE milk_plan_wallets "
                "SET base_spent_cents = base_spent_cents + ?, "
                "    booster_spent_cents = booster_spent_cents + ?, "
                "    updated_at = ? "
                "WHERE user_hash = ? AND month_key = ?",
                (from_base, from_booster, now_iso, from_hash, month_key),
            )

            self._load_milk_plan_wallet_in_tx(
                connection,
                to_hash,
                month_key,
                display_name=to_name,
                now_iso=now_iso,
            )
            connection.execute(
                "UPDATE milk_plan_wallets "
                "SET booster_total_cents = booster_total_cents + ?, "
                "    booster_count = booster_count + 1, "
                "    updated_at = ? "
                "WHERE user_hash = ? AND month_key = ?",
                (amount_cents, now_iso, to_hash, month_key),
            )
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, 'transfer', ?, ?, ?, ?, ?, ?)",
                (
                    clean_order,
                    month_key,
                    chat_hash,
                    from_hash,
                    to_hash,
                    amount_cents,
                    subsidy_cny_cents,
                    reason.strip(),
                    now_iso,
                ),
            )
            updated_payer = self._load_milk_plan_wallet_in_tx(
                connection,
                from_hash,
                month_key,
                display_name=from_name,
                now_iso=now_iso,
            )
            updated_recipient = self._load_milk_plan_wallet_in_tx(
                connection,
                to_hash,
                month_key,
                display_name=to_name,
                now_iso=now_iso,
            )

        return (
            MilkPlanTransferResult(
                order_id=clean_order or "",
                amount_cents=amount_cents,
                payer_wallet=updated_payer,
                recipient_wallet=updated_recipient,
            ),
            "ok",
        )

    def milk_plan_leaderboard(
        self,
        chat_id: str,
        *,
        limit: int = 10,
        now: datetime | None = None,
    ) -> tuple[list[MilkPlanLeaderboardEntry], int, int]:
        """按群成员当月真实总可用奶力排行，并汇总本群本月投喂流水。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        chat_hash = self.identity_hash(chat_id)

        with self._connect() as connection:
            member_rows = connection.execute(
                "SELECT m.user_hash, "
                "       COALESCE(n.milk_name, f.display_name, w.display_name, '奶家人') AS label "
                "FROM milk_group_members m "
                "LEFT JOIN milk_names n ON n.user_hash = m.user_hash "
                "LEFT JOIN milk_family_members f ON f.user_hash = m.user_hash "
                "LEFT JOIN milk_plan_wallets w "
                "  ON w.user_hash = m.user_hash AND w.month_key = ? "
                "WHERE m.chat_hash = ?",
                (month_key, chat_hash),
            ).fetchall()

            entries: list[MilkPlanLeaderboardEntry] = []
            for row in member_rows:
                wallet = self._load_milk_plan_wallet_in_tx(
                    connection,
                    str(row["user_hash"]),
                    month_key,
                    display_name=str(row["label"] or ""),
                    now_iso=now_iso,
                )
                entries.append(
                    MilkPlanLeaderboardEntry(
                        user_hash=wallet.user_hash,
                        display_name=wallet.display_name,
                        total_available_cents=wallet.total_available_cents,
                        base_quota_cents=wallet.base_quota_cents,
                        booster_total_cents=wallet.booster_total_cents,
                        booster_count=wallet.booster_count,
                    )
                )

            ledger_row = connection.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) AS vol, COUNT(*) AS cnt "
                "FROM milk_plan_ledger WHERE month_key = ? AND chat_hash = ?",
                (month_key, chat_hash),
            ).fetchone()
            monthly_volume = int(ledger_row["vol"]) if ledger_row else 0
            monthly_tx_count = int(ledger_row["cnt"]) if ledger_row else 0

        entries.sort(
            key=lambda item: (
                item.total_available_cents,
                item.booster_total_cents,
                item.base_quota_cents,
            ),
            reverse=True,
        )
        return entries[: max(1, limit)], monthly_volume, monthly_tx_count

    def _load_red_packet_in_tx(
        self,
        connection: sqlite3.Connection,
        packet_id: str,
    ) -> MilkRedPacketSnapshot | None:
        row = connection.execute(
            "SELECT * FROM milk_red_packets WHERE packet_id = ?",
            (packet_id,),
        ).fetchone()
        if row is None:
            return None
        claim_rows = connection.execute(
            "SELECT claimer_hash, claimer_name, amount_cents, claimed_at "
            "FROM milk_red_packet_claims WHERE packet_id = ? ORDER BY rowid ASC",
            (packet_id,),
        ).fetchall()
        claims = tuple(
            MilkRedPacketClaim(
                claimer_hash=str(c["claimer_hash"]),
                claimer_name=str(c["claimer_name"]),
                amount_cents=int(c["amount_cents"]),
                claimed_at=str(c["claimed_at"]),
            )
            for c in claim_rows
        )
        return MilkRedPacketSnapshot(
            packet_id=str(row["packet_id"]),
            sender_hash=str(row["sender_hash"]),
            sender_name=str(row["sender_name"]),
            total_cents=int(row["total_cents"]),
            remaining_cents=int(row["remaining_cents"]),
            total_count=int(row["total_count"]),
            claimed_count=int(row["claimed_count"]),
            blessing=str(row["blessing"] or ""),
            status=str(row["status"]),
            claims=claims,
        )

    def create_milk_red_packet(
        self,
        *,
        chat_id: str,
        sender_id: str,
        sender_name: str,
        total_cents: int,
        total_count: int,
        blessing: str = "",
        now: datetime | None = None,
    ) -> tuple[MilkRedPacketSnapshot | None, str]:
        """从发红包人账本真实扣款并创建拼手气奶币红包。"""
        if total_count < 1 or total_count > 20 or total_cents < total_count or total_cents > 1_000_000:
            return None, "invalid_params"
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        sender_hash = self.identity_hash(sender_id)
        chat_hash = self.identity_hash(chat_id)
        clean_name = sender_name.strip() or "神秘奶家人"
        clean_blessing = blessing.strip()[:40]
        packet_id = f"RP-{current.strftime('%m%d')}-{secrets.token_hex(3).upper()}"

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            sender_wallet = self._load_milk_plan_wallet_in_tx(
                connection,
                sender_hash,
                month_key,
                display_name=clean_name,
                now_iso=now_iso,
            )
            if sender_wallet.total_available_cents < total_cents:
                return None, "insufficient_balance"

            from_base = min(sender_wallet.base_remaining_cents, total_cents)
            from_booster = total_cents - from_base
            connection.execute(
                "UPDATE milk_plan_wallets "
                "SET base_spent_cents = base_spent_cents + ?, "
                "    booster_spent_cents = booster_spent_cents + ?, "
                "    updated_at = ? "
                "WHERE user_hash = ? AND month_key = ?",
                (from_base, from_booster, now_iso, sender_hash, month_key),
            )
            connection.execute(
                "INSERT INTO milk_red_packets "
                "(packet_id, month_key, chat_hash, sender_hash, sender_name, "
                " total_cents, remaining_cents, total_count, claimed_count, "
                " blessing, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 'open', ?)",
                (
                    packet_id,
                    month_key,
                    chat_hash,
                    sender_hash,
                    clean_name,
                    total_cents,
                    total_cents,
                    total_count,
                    clean_blessing,
                    now_iso,
                ),
            )
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, 'red_packet_send', ?, ?, ?, 0, ?, ?)",
                (
                    f"{packet_id}:send",
                    month_key,
                    chat_hash,
                    sender_hash,
                    "red_packet_pool",
                    total_cents,
                    clean_blessing or f"拼手气红包({total_count}个)",
                    now_iso,
                ),
            )
            snapshot = self._load_red_packet_in_tx(connection, packet_id)

        return snapshot, "ok"

    def claim_milk_red_packet(
        self,
        *,
        packet_id: str,
        chat_id: str,
        claimer_id: str,
        claimer_name: str,
        now: datetime | None = None,
    ) -> tuple[MilkRedPacketClaimResult | None, str]:
        """原子拼手气抢奶币红包，入账抢红包人鸡腿加量包。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        claimer_hash = self.identity_hash(claimer_id)
        chat_hash = self.identity_hash(chat_id)
        clean_name = claimer_name.strip() or "神秘奶家人"

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            packet = self._load_red_packet_in_tx(connection, packet_id)
            if packet is None:
                return None, "not_found"
            if any(c.claimer_hash == claimer_hash for c in packet.claims):
                return None, "already_claimed"
            if packet.status != "open" or packet.claimed_count >= packet.total_count or packet.remaining_cents <= 0:
                return None, "empty"

            left_count = packet.total_count - packet.claimed_count
            if left_count == 1:
                amount_cents = packet.remaining_cents
            else:
                # 二倍均值法：保证每人至少 $0.01，同时保留戏剧性的手气差距。
                max_share = max(
                    1,
                    min(
                        packet.remaining_cents - (left_count - 1),
                        (packet.remaining_cents * 2) // left_count,
                    ),
                )
                amount_cents = secrets.randbelow(max_share) + 1

            new_remaining = packet.remaining_cents - amount_cents
            new_claimed = packet.claimed_count + 1
            finished = new_claimed >= packet.total_count or new_remaining <= 0
            new_status = "finished" if finished else "open"

            connection.execute(
                "INSERT INTO milk_red_packet_claims "
                "(packet_id, claimer_hash, claimer_name, amount_cents, claimed_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (packet_id, claimer_hash, clean_name, amount_cents, now_iso),
            )
            connection.execute(
                "UPDATE milk_red_packets "
                "SET remaining_cents = ?, claimed_count = ?, status = ?, "
                "    finished_at = CASE WHEN ? = 'finished' THEN ? ELSE finished_at END "
                "WHERE packet_id = ?",
                (new_remaining, new_claimed, new_status, new_status, now_iso, packet_id),
            )
            self._load_milk_plan_wallet_in_tx(
                connection,
                claimer_hash,
                month_key,
                display_name=clean_name,
                now_iso=now_iso,
            )
            connection.execute(
                "UPDATE milk_plan_wallets "
                "SET booster_total_cents = booster_total_cents + ?, "
                "    booster_count = booster_count + 1, "
                "    updated_at = ? "
                "WHERE user_hash = ? AND month_key = ?",
                (amount_cents, now_iso, claimer_hash, month_key),
            )
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, 'red_packet_claim', 'red_packet_pool', ?, ?, 0, ?, ?)",
                (
                    f"{packet_id}:claim:{claimer_hash[:12]}",
                    month_key,
                    chat_hash,
                    claimer_hash,
                    amount_cents,
                    f"抢到{packet.sender_name}的红包",
                    now_iso,
                ),
            )
            updated = self._load_red_packet_in_tx(connection, packet_id)

        assert updated is not None
        best_claim: MilkRedPacketClaim | None = None
        worst_claim: MilkRedPacketClaim | None = None
        if updated.status == "finished" and len(updated.claims) >= 2:
            best_claim = max(updated.claims, key=lambda c: c.amount_cents)
            worst_claim = min(updated.claims, key=lambda c: c.amount_cents)

        return (
            MilkRedPacketClaimResult(
                packet=updated,
                claimer_name=clean_name,
                claimed_cents=amount_cents,
                best_claim=best_claim,
                worst_claim=worst_claim,
            ),
            "finished" if updated.status == "finished" else "claimed",
        )

    def pending_holiday_greeting_targets(self, holiday_key: str) -> list[str]:
        """返回启用主动互动、且尚未收到指定 holiday_key 的活跃群聊。"""
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT t.chat_id
                FROM chat_targets t
                LEFT JOIN chat_bot_settings s ON s.chat_hash = t.chat_hash
                LEFT JOIN holiday_greetings_sent g
                    ON g.chat_hash = t.chat_hash AND g.holiday_key = ?
                WHERE t.chat_type IN ('group', 'topic')
                  AND t.active = 1
                  AND COALESCE(s.proactive_enabled, 1) = 1
                  AND g.holiday_key IS NULL
                ORDER BY t.last_seen_at DESC
                """,
                (holiday_key,),
            ).fetchall()
        return [str(row["chat_id"]) for row in rows]

    def mark_holiday_greeting_sent(self, chat_id: str, holiday_key: str) -> None:
        chat_hash = self.identity_hash(chat_id)
        now_iso = datetime.now(LOCAL_TIMEZONE).isoformat(timespec="seconds")
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO holiday_greetings_sent (chat_hash, holiday_key, sent_at)
                VALUES (?, ?, ?)
                """,
                (chat_hash, holiday_key, now_iso),
            )

    # ------------------------------------------------------------------
    # 奶家小卖部：消费、盲盒加抽券、免冷却改名卡、鸡腿打劫
    # ------------------------------------------------------------------

    def _deduct_wallet_in_tx(
        self,
        connection: sqlite3.Connection,
        user_hash: str,
        month_key: str,
        *,
        display_name: str,
        amount_cents: int,
        now_iso: str,
    ) -> MilkPlanWalletSnapshot | None:
        wallet = self._load_milk_plan_wallet_in_tx(
            connection,
            user_hash,
            month_key,
            display_name=display_name,
            now_iso=now_iso,
        )
        if wallet.total_available_cents < amount_cents:
            return None
        from_base = min(wallet.base_remaining_cents, amount_cents)
        from_booster = amount_cents - from_base
        connection.execute(
            "UPDATE milk_plan_wallets "
            "SET base_spent_cents = base_spent_cents + ?, "
            "    booster_spent_cents = booster_spent_cents + ?, "
            "    updated_at = ? "
            "WHERE user_hash = ? AND month_key = ?",
            (from_base, from_booster, now_iso, user_hash, month_key),
        )
        return self._load_milk_plan_wallet_in_tx(
            connection,
            user_hash,
            month_key,
            display_name=display_name,
            now_iso=now_iso,
        )

    def spend_milk_plan(
        self,
        *,
        chat_id: str,
        user_id: str,
        user_name: str,
        amount_cents: int,
        reason: str,
        tx_type: str = "shop_buy",
        now: datetime | None = None,
    ) -> tuple[MilkPlanWalletSnapshot | None, str]:
        """原子扣减奶币用于小卖部消费。"""
        if amount_cents <= 0:
            return None, "invalid_amount"
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        user_hash = self.identity_hash(user_id)
        chat_hash = self.identity_hash(chat_id)
        order_id = f"SH-{current.strftime('%m%d')}-{secrets.token_hex(4).upper()}"

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            updated = self._deduct_wallet_in_tx(
                connection,
                user_hash,
                month_key,
                display_name=user_name,
                amount_cents=amount_cents,
                now_iso=now_iso,
            )
            if updated is None:
                return None, "insufficient_balance"
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'milk_shop', ?, 0, ?, ?)",
                (order_id, month_key, chat_hash, tx_type, user_hash, amount_cents, reason.strip(), now_iso),
            )
        return updated, "ok"

    def buy_blind_box_reset(
        self,
        *,
        chat_id: str,
        user_id: str,
        user_name: str,
        price_cents: int = 1_500,
        now: datetime | None = None,
    ) -> tuple[MilkPlanWalletSnapshot | None, str]:
        """购买盲盒加抽券：清除今日盲盒抽取记录，立刻获得一次额外抽盲盒机会。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        today_str = current.strftime("%Y-%m-%d")
        now_iso = current.isoformat(timespec="seconds")
        user_hash = self.identity_hash(user_id)
        chat_hash = self.identity_hash(chat_id)
        order_id = f"BB-{current.strftime('%m%d')}-{secrets.token_hex(4).upper()}"

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            drawn = connection.execute(
                "SELECT 1 FROM milk_family_blind_box_draws "
                "WHERE chat_hash = ? AND user_hash = ? AND draw_day = ?",
                (chat_hash, user_hash, today_str),
            ).fetchone()
            if drawn is None:
                return None, "not_needed"
            updated = self._deduct_wallet_in_tx(
                connection,
                user_hash,
                month_key,
                display_name=user_name,
                amount_cents=price_cents,
                now_iso=now_iso,
            )
            if updated is None:
                return None, "insufficient_balance"
            connection.execute(
                "DELETE FROM milk_family_blind_box_draws "
                "WHERE chat_hash = ? AND user_hash = ? AND draw_day = ?",
                (chat_hash, user_hash, today_str),
            )
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, 'shop_buy', ?, 'milk_shop', ?, 0, '盲盒加抽券', ?)",
                (order_id, month_key, chat_hash, user_hash, price_cents, now_iso),
            )
        return updated, "ok"

    def buy_rename_cooldown_reset(
        self,
        *,
        chat_id: str,
        user_id: str,
        user_name: str,
        price_cents: int = 2_000,
        now: datetime | None = None,
    ) -> tuple[MilkPlanWalletSnapshot | None, str]:
        """购买免冷却改名卡：清除自选奶名的 7 天冷却。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        user_hash = self.identity_hash(user_id)
        chat_hash = self.identity_hash(chat_id)
        order_id = f"RN-{current.strftime('%m%d')}-{secrets.token_hex(4).upper()}"

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cd_row = connection.execute(
                "SELECT changed_at FROM milk_name_custom_cooldowns WHERE user_hash = ?",
                (user_hash,),
            ).fetchone()
            if cd_row is None:
                return None, "not_needed"
            updated = self._deduct_wallet_in_tx(
                connection,
                user_hash,
                month_key,
                display_name=user_name,
                amount_cents=price_cents,
                now_iso=now_iso,
            )
            if updated is None:
                return None, "insufficient_balance"
            connection.execute(
                "DELETE FROM milk_name_custom_cooldowns WHERE user_hash = ?",
                (user_hash,),
            )
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, 'shop_buy', ?, 'milk_shop', ?, 0, '免冷却改名卡', ?)",
                (order_id, month_key, chat_hash, user_hash, price_cents, now_iso),
            )
        return updated, "ok"

    def run_milk_heist(
        self,
        *,
        chat_id: str,
        robber_id: str,
        robber_name: str,
        target_id: str,
        target_name: str,
        ticket_cents: int = 500,
        min_steal_cents: int = 500,
        max_steal_cents: int = 2_000,
        penalty_cents: int = 1_000,
        cooldown_seconds: int = 600,
        now: datetime | None = None,
        forced_success: bool | None = None,
    ) -> tuple[MilkHeistResult | None, str]:
        """鸡腿打劫卡：花 $5 入场，50% 顺走对方 $5-$20，50% 被奶蛙保安按住反赔 $10。"""
        robber_hash = self.identity_hash(robber_id)
        target_hash = self.identity_hash(target_id)
        if robber_hash == target_hash:
            return None, "self_target"

        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        chat_hash = self.identity_hash(chat_id)
        heist_id = f"HS-{current.strftime('%m%d')}-{secrets.token_hex(3).upper()}"

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if cooldown_seconds > 0:
                last_row = connection.execute(
                    "SELECT created_at FROM milk_plan_ledger "
                    "WHERE chat_hash = ? AND from_user_hash = ? "
                    "  AND tx_type IN ('heist_ticket') "
                    "ORDER BY id DESC LIMIT 1",
                    (chat_hash, robber_hash),
                ).fetchone()
                if last_row is not None:
                    try:
                        last_dt = datetime.fromisoformat(str(last_row["created_at"]))
                        if last_dt.tzinfo is None and current.tzinfo is not None:
                            last_dt = last_dt.replace(tzinfo=current.tzinfo)
                        elif last_dt.tzinfo is not None and current.tzinfo is None:
                            last_dt = last_dt.replace(tzinfo=None)
                        if (current - last_dt).total_seconds() < cooldown_seconds:
                            return None, "cooldown"
                    except ValueError:
                        pass

            robber_wallet = self._load_milk_plan_wallet_in_tx(
                connection,
                robber_hash,
                month_key,
                display_name=robber_name,
                now_iso=now_iso,
            )
            if robber_wallet.total_available_cents < ticket_cents:
                return None, "insufficient_balance"

            target_wallet = self._load_milk_plan_wallet_in_tx(
                connection,
                target_hash,
                month_key,
                display_name=target_name,
                now_iso=now_iso,
            )
            if target_wallet.total_available_cents < 100:
                return None, "target_broke"

            # 先扣 $5 打劫门票
            robber_after_ticket = self._deduct_wallet_in_tx(
                connection,
                robber_hash,
                month_key,
                display_name=robber_name,
                amount_cents=ticket_cents,
                now_iso=now_iso,
            )
            assert robber_after_ticket is not None
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, 'heist_ticket', ?, 'milk_shop', ?, 0, '鸡腿打劫卡', ?)",
                (f"{heist_id}:ticket", month_key, chat_hash, robber_hash, ticket_cents, now_iso),
            )

            # 检查目标是否装备了「奶蛙反伤甲」：生效则 100% 反弹并赔偿 $15
            reflected = False
            shield_row = connection.execute(
                "SELECT expires_at FROM milk_shop_shields WHERE chat_hash = ? AND user_hash = ?",
                (chat_hash, target_hash),
            ).fetchone()
            if shield_row is not None and str(shield_row["expires_at"]) > now_iso:
                connection.execute(
                    "DELETE FROM milk_shop_shields WHERE chat_hash = ? AND user_hash = ?",
                    (chat_hash, target_hash),
                )
                reflected = True

            succeeded = (
                False
                if reflected
                else (forced_success if forced_success is not None else bool(secrets.randbelow(2)))
            )
            effective_penalty = 1_500 if reflected else penalty_cents
            if succeeded:
                low_units = max(1, min_steal_cents // 100)
                high_units = max(low_units, max_steal_cents // 100)
                planned_cents = (low_units + secrets.randbelow(high_units - low_units + 1)) * 100
                transfer_cents = min(target_wallet.total_available_cents, planned_cents)
                self._deduct_wallet_in_tx(
                    connection,
                    target_hash,
                    month_key,
                    display_name=target_name,
                    amount_cents=transfer_cents,
                    now_iso=now_iso,
                )
                connection.execute(
                    "UPDATE milk_plan_wallets "
                    "SET booster_total_cents = booster_total_cents + ?, "
                    "    booster_count = booster_count + 1, "
                    "    updated_at = ? "
                    "WHERE user_hash = ? AND month_key = ?",
                    (transfer_cents, now_iso, robber_hash, month_key),
                )
                connection.execute(
                    "INSERT INTO milk_plan_ledger "
                    "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                    " amount_cents, subsidy_cny_cents, reason, created_at) "
                    "VALUES (?, ?, ?, 'heist_win', ?, ?, ?, 0, '鸡腿打劫得手', ?)",
                    (f"{heist_id}:win", month_key, chat_hash, target_hash, robber_hash, transfer_cents, now_iso),
                )
            else:
                transfer_cents = min(robber_after_ticket.total_available_cents, effective_penalty)
                if transfer_cents > 0:
                    self._deduct_wallet_in_tx(
                        connection,
                        robber_hash,
                        month_key,
                        display_name=robber_name,
                        amount_cents=transfer_cents,
                        now_iso=now_iso,
                    )
                    connection.execute(
                        "UPDATE milk_plan_wallets "
                        "SET booster_total_cents = booster_total_cents + ?, "
                        "    booster_count = booster_count + 1, "
                        "    updated_at = ? "
                        "WHERE user_hash = ? AND month_key = ?",
                        (transfer_cents, now_iso, target_hash, month_key),
                    )
                    connection.execute(
                        "INSERT INTO milk_plan_ledger "
                        "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                        " amount_cents, subsidy_cny_cents, reason, created_at) "
                        "VALUES (?, ?, ?, 'heist_caught', ?, ?, ?, 0, '奶蛙保安反赔', ?)",
                        (
                            f"{heist_id}:caught",
                            month_key,
                            chat_hash,
                            robber_hash,
                            target_hash,
                            transfer_cents,
                            now_iso,
                        ),
                    )

            final_robber = self._load_milk_plan_wallet_in_tx(
                connection, robber_hash, month_key, display_name=robber_name, now_iso=now_iso
            )
            final_target = self._load_milk_plan_wallet_in_tx(
                connection, target_hash, month_key, display_name=target_name, now_iso=now_iso
            )

        return (
            MilkHeistResult(
                succeeded=succeeded,
                robber_name=robber_name.strip() or "神秘奶家人",
                target_name=target_name.strip() or "神秘奶家人",
                ticket_cents=ticket_cents,
                transfer_cents=transfer_cents,
                robber_remaining_cents=final_robber.total_available_cents,
                target_remaining_cents=final_target.total_available_cents,
                heist_id=heist_id,
                reflected_by_shield=reflected,
            ),
            "ok",
        )

    def buy_milk_shield(
        self,
        *,
        chat_id: str,
        user_id: str,
        user_name: str,
        price_cents: int = 1_200,
        duration_hours: int = 24,
        now: datetime | None = None,
    ) -> tuple[MilkPlanWalletSnapshot | None, str]:
        """购买奶蛙反伤甲（24 小时内反弹一次打劫或黑称卡）。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        expires_iso = (current + timedelta(hours=duration_hours)).isoformat(timespec="seconds")
        user_hash = self.identity_hash(user_id)
        chat_hash = self.identity_hash(chat_id)
        order_id = f"SD-{current.strftime('%m%d')}-{secrets.token_hex(4).upper()}"

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT expires_at FROM milk_shop_shields WHERE chat_hash = ? AND user_hash = ?",
                (chat_hash, user_hash),
            ).fetchone()
            if existing is not None and str(existing["expires_at"]) > now_iso:
                return None, "already_active"
            updated = self._deduct_wallet_in_tx(
                connection,
                user_hash,
                month_key,
                display_name=user_name,
                amount_cents=price_cents,
                now_iso=now_iso,
            )
            if updated is None:
                return None, "insufficient_balance"
            connection.execute(
                "INSERT INTO milk_shop_shields (chat_hash, user_hash, expires_at, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(chat_hash, user_hash) DO UPDATE SET expires_at = excluded.expires_at, "
                "created_at = excluded.created_at",
                (chat_hash, user_hash, expires_iso, now_iso),
            )
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, 'shop_buy', ?, 'milk_shop', ?, 0, '奶蛙反伤甲', ?)",
                (order_id, month_key, chat_hash, user_hash, price_cents, now_iso),
            )
        return updated, "ok"

    def active_milk_nick_curse(
        self,
        chat_id: str,
        user_id: str,
        *,
        now: datetime | None = None,
    ) -> str | None:
        """返回用户在当前群内生效中的临时黑称（若无或已过期返回 None）。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        now_iso = current.isoformat(timespec="seconds")
        chat_hash = self.identity_hash(chat_id)
        user_hash = self.identity_hash(user_id)
        with self._connect() as connection:
            row = connection.execute(
                "SELECT nickname, expires_at FROM milk_nick_curses "
                "WHERE chat_hash = ? AND target_hash = ?",
                (chat_hash, user_hash),
            ).fetchone()
        if row is None or str(row["expires_at"]) <= now_iso:
            return None
        return str(row["nickname"])

    def cast_milk_nick_curse(
        self,
        *,
        chat_id: str,
        caster_id: str,
        caster_name: str,
        target_id: str,
        target_name: str,
        nickname: str,
        price_cents: int = 2_500,
        duration_hours: int = 2,
        now: datetime | None = None,
    ) -> tuple[MilkCurseResult | None, str]:
        """临时黑称卡：花 $25 给目标贴 2 小时搞笑黑称；目标有反伤甲时反弹到施法者自己！"""
        clean_nick = nickname.strip()[:16]
        if not clean_nick:
            return None, "empty_nickname"
        caster_hash = self.identity_hash(caster_id)
        target_hash = self.identity_hash(target_id)
        if caster_hash == target_hash:
            return None, "self_target"

        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        expires_dt = current + timedelta(hours=duration_hours)
        expires_iso = expires_dt.isoformat(timespec="seconds")
        chat_hash = self.identity_hash(chat_id)
        order_id = f"NC-{current.strftime('%m%d')}-{secrets.token_hex(4).upper()}"

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            updated = self._deduct_wallet_in_tx(
                connection,
                caster_hash,
                month_key,
                display_name=caster_name,
                amount_cents=price_cents,
                now_iso=now_iso,
            )
            if updated is None:
                return None, "insufficient_balance"

            reflected = False
            shield_row = connection.execute(
                "SELECT expires_at FROM milk_shop_shields WHERE chat_hash = ? AND user_hash = ?",
                (chat_hash, target_hash),
            ).fetchone()
            if shield_row is not None and str(shield_row["expires_at"]) > now_iso:
                connection.execute(
                    "DELETE FROM milk_shop_shields WHERE chat_hash = ? AND user_hash = ?",
                    (chat_hash, target_hash),
                )
                reflected = True

            actual_victim_hash = caster_hash if reflected else target_hash
            actual_victim_name = caster_name if reflected else target_name
            connection.execute(
                "INSERT INTO milk_nick_curses "
                "(chat_hash, target_hash, nickname, caster_name, expires_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(chat_hash, target_hash) DO UPDATE SET "
                "nickname = excluded.nickname, caster_name = excluded.caster_name, "
                "expires_at = excluded.expires_at, created_at = excluded.created_at",
                (chat_hash, actual_victim_hash, clean_nick, caster_name, expires_iso, now_iso),
            )
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, 'shop_buy', ?, 'milk_shop', ?, 0, ?, ?)",
                (order_id, month_key, chat_hash, caster_hash, price_cents, f"临时黑称:{clean_nick}", now_iso),
            )

        return (
            MilkCurseResult(
                reflected=reflected,
                caster_name=caster_name,
                victim_name=actual_victim_name,
                nickname=clean_nick,
                expires_clock=expires_dt.strftime("%H:%M"),
                cost_cents=price_cents,
                caster_remaining_cents=updated.total_available_cents,
            ),
            "ok",
        )

    def clear_milk_nick_curse(
        self,
        *,
        chat_id: str,
        user_id: str,
        user_name: str,
        price_cents: int = 1_500,
        now: datetime | None = None,
    ) -> tuple[MilkPlanWalletSnapshot | None, str]:
        """洗白卡：花 $15 提前撕掉身上的临时黑称。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        user_hash = self.identity_hash(user_id)
        chat_hash = self.identity_hash(chat_id)
        order_id = f"CL-{current.strftime('%m%d')}-{secrets.token_hex(4).upper()}"

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT expires_at FROM milk_nick_curses WHERE chat_hash = ? AND target_hash = ?",
                (chat_hash, user_hash),
            ).fetchone()
            if row is None or str(row["expires_at"]) <= now_iso:
                return None, "not_needed"
            updated = self._deduct_wallet_in_tx(
                connection,
                user_hash,
                month_key,
                display_name=user_name,
                amount_cents=price_cents,
                now_iso=now_iso,
            )
            if updated is None:
                return None, "insufficient_balance"
            connection.execute(
                "DELETE FROM milk_nick_curses WHERE chat_hash = ? AND target_hash = ?",
                (chat_hash, user_hash),
            )
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, 'shop_buy', ?, 'milk_shop', ?, 0, '黑称洗白卡', ?)",
                (order_id, month_key, chat_hash, user_hash, price_cents, now_iso),
            )
        return updated, "ok"

    def play_milk_scratch(
        self,
        *,
        chat_id: str,
        user_id: str,
        user_name: str,
        cost_cents: int = 1_000,
        now: datetime | None = None,
        forced_roll: int | None = None,
    ) -> tuple[MilkScratchResult | None, str]:
        """奶龙暴击刮刮乐（$10）：5% 头奖 $100 | 20% 翻倍 $20 | 15% 强制散财红包 | 35% 安慰 $3 | 25% 谢谢惠顾。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        user_hash = self.identity_hash(user_id)
        chat_hash = self.identity_hash(chat_id)
        scratch_id = f"SC-{current.strftime('%m%d')}-{secrets.token_hex(3).upper()}"

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            after_cost = self._deduct_wallet_in_tx(
                connection,
                user_hash,
                month_key,
                display_name=user_name,
                amount_cents=cost_cents,
                now_iso=now_iso,
            )
            if after_cost is None:
                return None, "insufficient_balance"
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, 'scratch_buy', ?, 'milk_shop', ?, 0, '奶龙暴击刮刮乐', ?)",
                (f"{scratch_id}:cost", month_key, chat_hash, user_hash, cost_cents, now_iso),
            )

            roll = forced_roll if forced_roll is not None else secrets.randbelow(100)
            reward_cents = 0
            red_packet: MilkRedPacketSnapshot | None = None
            if roll < 5:
                tier, reward_cents = "jackpot", 10_000
            elif roll < 25:
                tier, reward_cents = "double", 2_000
            elif roll < 40 and after_cost.total_available_cents >= 500:
                tier = "force_red_packet"
                rp_total = min(1_500, (after_cost.total_available_cents // 100) * 100)
                rp_count = 5 if rp_total >= 500 else max(1, rp_total // 100)
                self._deduct_wallet_in_tx(
                    connection,
                    user_hash,
                    month_key,
                    display_name=user_name,
                    amount_cents=rp_total,
                    now_iso=now_iso,
                )
                rp_id = f"RP-{current.strftime('%m%d')}-{secrets.token_hex(3).upper()}"
                connection.execute(
                    "INSERT INTO milk_red_packets "
                    "(packet_id, month_key, chat_hash, sender_hash, sender_name, "
                    " total_cents, remaining_cents, total_count, claimed_count, "
                    " blessing, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, '刮刮乐触发强制散财！', 'open', ?)",
                    (rp_id, month_key, chat_hash, user_hash, user_name, rp_total, rp_total, rp_count, now_iso),
                )
                connection.execute(
                    "INSERT INTO milk_plan_ledger "
                    "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                    " amount_cents, subsidy_cny_cents, reason, created_at) "
                    "VALUES (?, ?, ?, 'red_packet_send', ?, 'red_packet_pool', ?, 0, '刮刮乐强制散财', ?)",
                    (f"{rp_id}:send", month_key, chat_hash, user_hash, rp_total, now_iso),
                )
                red_packet = self._load_red_packet_in_tx(connection, rp_id)
            elif roll < 75:
                tier, reward_cents = "small", 300
            else:
                tier, reward_cents = "miss", 0

            if reward_cents > 0:
                connection.execute(
                    "UPDATE milk_plan_wallets "
                    "SET booster_total_cents = booster_total_cents + ?, "
                    "    booster_count = booster_count + 1, "
                    "    updated_at = ? "
                    "WHERE user_hash = ? AND month_key = ?",
                    (reward_cents, now_iso, user_hash, month_key),
                )
                connection.execute(
                    "INSERT INTO milk_plan_ledger "
                    "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                    " amount_cents, subsidy_cny_cents, reason, created_at) "
                    "VALUES (?, ?, ?, 'scratch_win', 'milk_shop', ?, ?, 0, ?, ?)",
                    (f"{scratch_id}:win", month_key, chat_hash, user_hash, reward_cents, f"刮刮乐:{tier}", now_iso),
                )

            final_w = self._load_milk_plan_wallet_in_tx(
                connection, user_hash, month_key, display_name=user_name, now_iso=now_iso
            )

        return (
            MilkScratchResult(
                scratch_id=scratch_id,
                player_name=user_name.strip() or "神秘奶家人",
                tier=tier,
                cost_cents=cost_cents,
                reward_cents=reward_cents,
                remaining_cents=final_w.total_available_cents,
                red_packet=red_packet,
            ),
            "ok",
        )

    def create_milk_bomb(
        self,
        *,
        chat_id: str,
        starter_id: str,
        starter_name: str,
        cost_cents: int = 1_500,
        now: datetime | None = None,
        forced_fuse: int | None = None,
    ) -> tuple[str | None, str]:
        """创建鸡腿传球炸弹（$15），随机 3–7 次传球后引爆。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        starter_hash = self.identity_hash(starter_id)
        chat_hash = self.identity_hash(chat_id)
        bomb_id = f"BM-{current.strftime('%m%d')}-{secrets.token_hex(3).upper()}"
        fuse = forced_fuse if forced_fuse is not None else (3 + secrets.randbelow(5))

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            updated = self._deduct_wallet_in_tx(
                connection,
                starter_hash,
                month_key,
                display_name=starter_name,
                amount_cents=cost_cents,
                now_iso=now_iso,
            )
            if updated is None:
                return None, "insufficient_balance"
            connection.execute(
                "INSERT INTO milk_bombs "
                "(bomb_id, chat_hash, starter_hash, starter_name, fuse_limit, pass_count, "
                " last_holder_hash, status, history_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, 0, ?, 'active', '[]', ?)",
                (bomb_id, chat_hash, starter_hash, starter_name, fuse, starter_hash, now_iso),
            )
            connection.execute(
                "INSERT INTO milk_plan_ledger "
                "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                " amount_cents, subsidy_cny_cents, reason, created_at) "
                "VALUES (?, ?, ?, 'bomb_create', ?, 'milk_shop', ?, 0, '鸡腿传球炸弹', ?)",
                (f"{bomb_id}:create", month_key, chat_hash, starter_hash, cost_cents, now_iso),
            )
        return bomb_id, "ok"

    def pass_milk_bomb(
        self,
        *,
        bomb_id: str,
        chat_id: str,
        passer_id: str,
        passer_name: str,
        safe_reward_cents: int = 200,
        explode_penalty_cents: int = 2_000,
        now: datetime | None = None,
    ) -> tuple[MilkBombPassResult | None, str]:
        """点击传球：安全则白嫖 +$2；触发引爆则倒霉蛋扣 $20 均分给安全传球的人！"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        month_key = current.strftime("%Y-%m")
        now_iso = current.isoformat(timespec="seconds")
        passer_hash = self.identity_hash(passer_id)
        chat_hash = self.identity_hash(chat_id)
        clean_name = passer_name.strip() or "神秘奶家人"

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM milk_bombs WHERE bomb_id = ?",
                (bomb_id,),
            ).fetchone()
            if row is None:
                return None, "not_found"
            if str(row["status"]) != "active":
                return None, "finished"
            if str(row["last_holder_hash"]) == passer_hash:
                return None, "consecutive_pass"

            history_raw: list[list[Any]] = json.loads(str(row["history_json"] or "[]"))
            new_count = int(row["pass_count"]) + 1
            fuse_limit = int(row["fuse_limit"])
            exploded = new_count >= fuse_limit
            starter_hash = str(row["starter_hash"])
            starter_name = str(row["starter_name"])

            if not exploded:
                self._load_milk_plan_wallet_in_tx(
                    connection, passer_hash, month_key, display_name=clean_name, now_iso=now_iso
                )
                connection.execute(
                    "UPDATE milk_plan_wallets "
                    "SET booster_total_cents = booster_total_cents + ?, "
                    "    booster_count = booster_count + 1, "
                    "    updated_at = ? "
                    "WHERE user_hash = ? AND month_key = ?",
                    (safe_reward_cents, now_iso, passer_hash, month_key),
                )
                connection.execute(
                    "INSERT INTO milk_plan_ledger "
                    "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                    " amount_cents, subsidy_cny_cents, reason, created_at) "
                    "VALUES (?, ?, ?, 'bomb_pass', 'milk_shop', ?, ?, 0, '传球安全白嫖', ?)",
                    (f"{bomb_id}:p{new_count}", month_key, chat_hash, passer_hash, safe_reward_cents, now_iso),
                )
                history_raw.append([passer_hash, clean_name, safe_reward_cents])
                connection.execute(
                    "UPDATE milk_bombs "
                    "SET pass_count = ?, last_holder_hash = ?, history_json = ? "
                    "WHERE bomb_id = ?",
                    (new_count, passer_hash, json.dumps(history_raw, ensure_ascii=False), bomb_id),
                )
                return (
                    MilkBombPassResult(
                        bomb_id=bomb_id,
                        starter_name=starter_name,
                        passer_name=clean_name,
                        pass_count=new_count,
                        exploded=False,
                        reward_cents=safe_reward_cents,
                        penalty_cents=0,
                        history=tuple((str(h[0]), str(h[1]), int(h[2])) for h in history_raw),
                    ),
                    "passed",
                )

            # BOOM! 倒霉蛋扣 $20（不超过可用余额），平分给所有安全传球者（或发起人）
            loser_w = self._load_milk_plan_wallet_in_tx(
                connection, passer_hash, month_key, display_name=clean_name, now_iso=now_iso
            )
            penalty = min(loser_w.total_available_cents, explode_penalty_cents)
            if penalty > 0:
                self._deduct_wallet_in_tx(
                    connection,
                    passer_hash,
                    month_key,
                    display_name=clean_name,
                    amount_cents=penalty,
                    now_iso=now_iso,
                )
            beneficiaries = list({str(h[0]) for h in history_raw if str(h[0]) != passer_hash})
            if not beneficiaries and starter_hash != passer_hash:
                beneficiaries = [starter_hash]
            if penalty > 0 and beneficiaries:
                share = penalty // len(beneficiaries)
                rem = penalty - share * len(beneficiaries)
                for idx, b_hash in enumerate(beneficiaries):
                    amt = share + (rem if idx == 0 else 0)
                    if amt <= 0:
                        continue
                    self._load_milk_plan_wallet_in_tx(
                        connection, b_hash, month_key, display_name="", now_iso=now_iso
                    )
                    connection.execute(
                        "UPDATE milk_plan_wallets "
                        "SET booster_total_cents = booster_total_cents + ?, "
                        "    booster_count = booster_count + 1, "
                        "    updated_at = ? "
                        "WHERE user_hash = ? AND month_key = ?",
                        (amt, now_iso, b_hash, month_key),
                    )
                    connection.execute(
                        "INSERT INTO milk_plan_ledger "
                        "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
                        " amount_cents, subsidy_cny_cents, reason, created_at) "
                        "VALUES (?, ?, ?, 'bomb_boom', ?, ?, ?, 0, '炸弹引爆分红', ?)",
                        (f"{bomb_id}:boom:{idx}", month_key, chat_hash, passer_hash, b_hash, amt, now_iso),
                    )

            history_raw.append([passer_hash, clean_name, -penalty])
            connection.execute(
                "UPDATE milk_bombs "
                "SET pass_count = ?, last_holder_hash = ?, status = 'exploded', history_json = ? "
                "WHERE bomb_id = ?",
                (new_count, passer_hash, json.dumps(history_raw, ensure_ascii=False), bomb_id),
            )
            return (
                MilkBombPassResult(
                    bomb_id=bomb_id,
                    starter_name=starter_name,
                    passer_name=clean_name,
                    pass_count=new_count,
                    exploded=True,
                    reward_cents=0,
                    penalty_cents=penalty,
                    history=tuple((str(h[0]), str(h[1]), int(h[2])) for h in history_raw),
                ),
                "exploded",
            )

    # ── 奶家圣诞特别篇：赛博平安果 & 挂圣诞袜 ─────────────────────────────

    def _credit_christmas_reward_in_tx(
        self,
        connection: sqlite3.Connection,
        *,
        chat_hash: str,
        user_hash: str,
        display_name: str,
        amount_cents: int,
        order_id: str,
        tx_type: str,
        reason: str,
        now: datetime,
    ) -> None:
        if amount_cents <= 0:
            return
        month_key = now.strftime("%Y-%m")
        now_iso = now.isoformat(timespec="seconds")
        self._load_milk_plan_wallet_in_tx(
            connection,
            user_hash,
            month_key,
            display_name=display_name,
            now_iso=now_iso,
        )
        connection.execute(
            "UPDATE milk_plan_wallets "
            "SET booster_total_cents = booster_total_cents + ?, "
            "    booster_count = booster_count + 1, "
            "    updated_at = ? "
            "WHERE user_hash = ? AND month_key = ?",
            (amount_cents, now_iso, user_hash, month_key),
        )
        connection.execute(
            "INSERT INTO milk_plan_ledger "
            "(order_id, month_key, chat_hash, tx_type, from_user_hash, to_user_hash, "
            " amount_cents, subsidy_cny_cents, reason, created_at) "
            "VALUES (?, ?, ?, ?, 'christmas_santa', ?, ?, 0, ?, ?)",
            (order_id, month_key, chat_hash, tx_type, user_hash, amount_cents, reason, now_iso),
        )

    def _unlock_christmas_egg_in_tx(
        self,
        connection: sqlite3.Connection,
        *,
        chat_hash: str,
        user_hash: str,
        display_name: str,
        character: str,
        now_iso: str,
        source: str,
    ) -> bool:
        """若用户尚未解锁圣诞彩蛋角色则点亮图鉴并返回 True。"""
        existing = connection.execute(
            "SELECT draw_count FROM milk_family_collection "
            "WHERE chat_hash = ? AND user_hash = ? AND character = ?",
            (chat_hash, user_hash, character),
        ).fetchone()
        if existing is not None:
            return False
        connection.execute(
            "INSERT INTO milk_family_collection "
            "(chat_hash, user_hash, display_name, character, draw_count, "
            " first_obtained_at, last_obtained_at, first_source) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
            (chat_hash, user_hash, display_name, character, now_iso, now_iso, source),
        )
        return True

    @staticmethod
    def _row_to_cyber_apple(row: sqlite3.Row) -> CyberAppleRecord:
        return CyberAppleRecord(
            apple_id=str(row["apple_id"]),
            season_year=int(row["season_year"]),
            sender_hash=str(row["sender_hash"]),
            sender_name=str(row["sender_name"]),
            recipient_hash=str(row["recipient_hash"]),
            recipient_name=str(row["recipient_name"]),
            blessing=str(row["blessing"]),
            tier_code=str(row["tier_code"]),
            reward_cents=int(row["reward_cents"]),
            bite_quote=str(row["bite_quote"]),
            opened=bool(row["opened"]),
            egg_unlocked=bool(row["egg_unlocked"]),
            created_at=str(row["created_at"]),
            opened_at=str(row["opened_at"]) if row["opened_at"] else None,
        )

    def send_cyber_apple(
        self,
        *,
        chat_id: str,
        sender_id: str,
        sender_name: str,
        recipient_id: str,
        recipient_name: str,
        blessing: str,
        tier_code: str,
        daily_limit: int = 3,
        now: datetime | None = None,
    ) -> tuple[CyberAppleRecord | None, str, int]:
        """寄出一颗赛博平安果。返回 (record, status, today_sent_count)。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        chat_hash = self.identity_hash(chat_id)
        sender_hash = self.identity_hash(sender_id)
        recipient_hash = self.identity_hash(recipient_id)
        if sender_hash == recipient_hash:
            return None, "self_target", 0
        today_str = current.date().isoformat()
        now_iso = current.isoformat(timespec="seconds")
        season_year = current.year
        s_name = sender_name.strip() or "奶家人"
        r_name = recipient_name.strip() or "奶家人"

        with self._connect() as connection:
            sent_row = connection.execute(
                "SELECT COUNT(*) AS cnt FROM christmas_apples "
                "WHERE chat_hash = ? AND sender_hash = ? AND created_date = ?",
                (chat_hash, sender_hash, today_str),
            ).fetchone()
            sent_today = int(sent_row["cnt"]) if sent_row else 0
            if sent_today >= daily_limit:
                return None, "daily_limit", sent_today
            apple_id = f"xmas{secrets.token_hex(4)}"
            connection.execute(
                "INSERT INTO christmas_apples "
                "(apple_id, chat_hash, season_year, sender_hash, sender_name, "
                " recipient_hash, recipient_name, blessing, tier_code, "
                " reward_cents, bite_quote, opened, egg_unlocked, created_date, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', 0, 0, ?, ?)",
                (
                    apple_id,
                    chat_hash,
                    season_year,
                    sender_hash,
                    s_name,
                    recipient_hash,
                    r_name,
                    blessing,
                    tier_code,
                    today_str,
                    now_iso,
                ),
            )
            row = connection.execute(
                "SELECT * FROM christmas_apples WHERE apple_id = ?",
                (apple_id,),
            ).fetchone()
            assert row is not None
            return self._row_to_cyber_apple(row), "sent", sent_today + 1

    def bite_cyber_apple(
        self,
        *,
        chat_id: str,
        apple_id: str | None,
        claimer_id: str,
        claimer_name: str,
        reward_cents: int,
        bite_quote: str,
        unlock_egg_character: str | None = None,
        now: datetime | None = None,
    ) -> tuple[CyberAppleRecord | None, str]:
        """咬开指定（或最新未拆的）赛博平安果，发放奶币并按条件点亮圣诞彩蛋。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        now_iso = current.isoformat(timespec="seconds")
        chat_hash = self.identity_hash(chat_id)
        claimer_hash = self.identity_hash(claimer_id)
        clean_name = claimer_name.strip() or "奶家人"

        with self._connect() as connection:
            if apple_id:
                row = connection.execute(
                    "SELECT * FROM christmas_apples WHERE apple_id = ? AND chat_hash = ?",
                    (apple_id, chat_hash),
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT * FROM christmas_apples "
                    "WHERE chat_hash = ? AND recipient_hash = ? AND opened = 0 "
                    "ORDER BY created_at DESC LIMIT 1",
                    (chat_hash, claimer_hash),
                ).fetchone()
            if row is None:
                return None, "not_found"
            if str(row["recipient_hash"]) != claimer_hash:
                return self._row_to_cyber_apple(row), "not_recipient"
            if int(row["opened"]):
                return self._row_to_cyber_apple(row), "already_opened"

            target_id = str(row["apple_id"])
            self._credit_christmas_reward_in_tx(
                connection,
                chat_hash=chat_hash,
                user_hash=claimer_hash,
                display_name=clean_name,
                amount_cents=reward_cents,
                order_id=f"apple:{target_id}",
                tx_type="christmas_apple",
                reason="赛博平安果彩蛋奶币",
                now=current,
            )
            egg_unlocked = False
            if unlock_egg_character:
                egg_unlocked = self._unlock_christmas_egg_in_tx(
                    connection,
                    chat_hash=chat_hash,
                    user_hash=claimer_hash,
                    display_name=clean_name,
                    character=unlock_egg_character,
                    now_iso=now_iso,
                    source="christmas_apple",
                )
            connection.execute(
                "UPDATE christmas_apples "
                "SET opened = 1, reward_cents = ?, bite_quote = ?, "
                "    egg_unlocked = ?, recipient_name = ?, opened_at = ? "
                "WHERE apple_id = ?",
                (reward_cents, bite_quote, 1 if egg_unlocked else 0, clean_name, now_iso, target_id),
            )
            updated = connection.execute(
                "SELECT * FROM christmas_apples WHERE apple_id = ?",
                (target_id,),
            ).fetchone()
            assert updated is not None
            return self._row_to_cyber_apple(updated), "opened"

    def my_christmas_apples(
        self,
        *,
        chat_id: str,
        user_id: str,
        season_year: int,
        now: datetime | None = None,
    ) -> MyApplesSummary:
        current = now or datetime.now(LOCAL_TIMEZONE)
        today_str = current.date().isoformat()
        chat_hash = self.identity_hash(chat_id)
        user_hash = self.identity_hash(user_id)
        with self._connect() as connection:
            sent_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM christmas_apples "
                    "WHERE chat_hash = ? AND season_year = ? AND sender_hash = ?",
                    (chat_hash, season_year, user_hash),
                ).fetchone()[0]
            )
            today_sent = int(
                connection.execute(
                    "SELECT COUNT(*) FROM christmas_apples "
                    "WHERE chat_hash = ? AND sender_hash = ? AND created_date = ?",
                    (chat_hash, user_hash, today_str),
                ).fetchone()[0]
            )
            recv_rows = connection.execute(
                "SELECT * FROM christmas_apples "
                "WHERE chat_hash = ? AND season_year = ? AND recipient_hash = ? "
                "ORDER BY created_at DESC",
                (chat_hash, season_year, user_hash),
            ).fetchall()
            records = [self._row_to_cyber_apple(r) for r in recv_rows]
            unopened = tuple(r for r in records if not r.opened)
            opened_count = sum(1 for r in records if r.opened)
            golden_count = sum(1 for r in records if r.opened and r.tier_code == "golden_ssr")
            return MyApplesSummary(
                season_year=season_year,
                sent_count=sent_count,
                received_count=len(records),
                opened_count=opened_count,
                golden_count=golden_count,
                today_sent_count=today_sent,
                unopened=unopened,
            )

    def christmas_apple_leaderboard(
        self,
        *,
        chat_id: str,
        season_year: int,
    ) -> AppleLeaderboardSummary:
        chat_hash = self.identity_hash(chat_id)
        with self._connect() as connection:
            total = int(
                connection.execute(
                    "SELECT COUNT(*) FROM christmas_apples "
                    "WHERE chat_hash = ? AND season_year = ?",
                    (chat_hash, season_year),
                ).fetchone()[0]
            )
            recv_rows = connection.execute(
                "SELECT MAX(recipient_name) AS name, COUNT(*) AS cnt, "
                "       SUM(CASE WHEN tier_code = 'golden_ssr' AND opened = 1 THEN 1 ELSE 0 END) AS ssr "
                "FROM christmas_apples "
                "WHERE chat_hash = ? AND season_year = ? "
                "GROUP BY recipient_hash "
                "ORDER BY cnt DESC, ssr DESC LIMIT 10",
                (chat_hash, season_year),
            ).fetchall()
            send_rows = connection.execute(
                "SELECT MAX(sender_name) AS name, COUNT(*) AS cnt "
                "FROM christmas_apples "
                "WHERE chat_hash = ? AND season_year = ? "
                "GROUP BY sender_hash "
                "ORDER BY cnt DESC LIMIT 10",
                (chat_hash, season_year),
            ).fetchall()
            return AppleLeaderboardSummary(
                season_year=season_year,
                total_apples=total,
                top_receivers=tuple(
                    (str(r["name"] or "奶家人"), int(r["cnt"]), int(r["ssr"] or 0))
                    for r in recv_rows
                ),
                top_senders=tuple(
                    (str(r["name"] or "奶家人"), int(r["cnt"])) for r in send_rows
                ),
            )

    def hang_christmas_stocking(
        self,
        *,
        chat_id: str,
        user_id: str,
        user_name: str,
        wish: str,
        season_year: int,
        now: datetime | None = None,
    ) -> tuple[ChristmasStockingRecord, str]:
        """挂一只圣诞袜许愿；若未拆过再次许愿会更新心愿内容。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        now_iso = current.isoformat(timespec="seconds")
        chat_hash = self.identity_hash(chat_id)
        user_hash = self.identity_hash(user_id)
        clean_name = user_name.strip() or "奶家人"

        with self._connect() as connection:
            existing = connection.execute(
                "SELECT * FROM christmas_stockings "
                "WHERE chat_hash = ? AND season_year = ? AND user_hash = ?",
                (chat_hash, season_year, user_hash),
            ).fetchone()
            if existing is not None and int(existing["opened"]):
                total = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM christmas_stockings "
                        "WHERE chat_hash = ? AND season_year = ?",
                        (chat_hash, season_year),
                    ).fetchone()[0]
                )
                return (
                    ChristmasStockingRecord(
                        season_year=season_year,
                        user_hash=user_hash,
                        user_name=str(existing["user_name"]),
                        wish=str(existing["wish"]),
                        opened=True,
                        reward_cents=int(existing["reward_cents"]),
                        santa_reply=str(existing["santa_reply"]),
                        egg_unlocked=bool(existing["egg_unlocked"]),
                        created_at=str(existing["created_at"]),
                        opened_at=str(existing["opened_at"]) if existing["opened_at"] else None,
                        total_group_stockings=total,
                        updated=False,
                    ),
                    "already_opened",
                )
            updated = existing is not None
            if existing is None:
                connection.execute(
                    "INSERT INTO christmas_stockings "
                    "(chat_hash, season_year, user_hash, user_name, wish, opened, "
                    " reward_cents, santa_reply, egg_unlocked, created_at) "
                    "VALUES (?, ?, ?, ?, ?, 0, 0, '', 0, ?)",
                    (chat_hash, season_year, user_hash, clean_name, wish, now_iso),
                )
            else:
                connection.execute(
                    "UPDATE christmas_stockings "
                    "SET user_name = ?, wish = ? "
                    "WHERE chat_hash = ? AND season_year = ? AND user_hash = ?",
                    (clean_name, wish, chat_hash, season_year, user_hash),
                )
            total = int(
                connection.execute(
                    "SELECT COUNT(*) FROM christmas_stockings "
                    "WHERE chat_hash = ? AND season_year = ?",
                    (chat_hash, season_year),
                ).fetchone()[0]
            )
            row = connection.execute(
                "SELECT * FROM christmas_stockings "
                "WHERE chat_hash = ? AND season_year = ? AND user_hash = ?",
                (chat_hash, season_year, user_hash),
            ).fetchone()
            assert row is not None
            return (
                ChristmasStockingRecord(
                    season_year=season_year,
                    user_hash=user_hash,
                    user_name=str(row["user_name"]),
                    wish=str(row["wish"]),
                    opened=False,
                    reward_cents=0,
                    santa_reply="",
                    egg_unlocked=False,
                    created_at=str(row["created_at"]),
                    opened_at=None,
                    total_group_stockings=total,
                    updated=updated,
                ),
                "updated" if updated else "created",
            )

    def open_christmas_stocking(
        self,
        *,
        chat_id: str,
        user_id: str,
        user_name: str,
        season_year: int,
        reward_cents: int,
        santa_reply: str,
        unlock_egg_character: str | None = None,
        now: datetime | None = None,
    ) -> tuple[ChristmasStockingRecord | None, str]:
        """拆开自己的圣诞袜，发放圣诞奶币与彩蛋。"""
        current = now or datetime.now(LOCAL_TIMEZONE)
        now_iso = current.isoformat(timespec="seconds")
        chat_hash = self.identity_hash(chat_id)
        user_hash = self.identity_hash(user_id)
        clean_name = user_name.strip() or "奶家人"

        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM christmas_stockings "
                "WHERE chat_hash = ? AND season_year = ? AND user_hash = ?",
                (chat_hash, season_year, user_hash),
            ).fetchone()
            if row is None:
                return None, "not_found"
            total = int(
                connection.execute(
                    "SELECT COUNT(*) FROM christmas_stockings "
                    "WHERE chat_hash = ? AND season_year = ?",
                    (chat_hash, season_year),
                ).fetchone()[0]
            )
            if int(row["opened"]):
                return (
                    ChristmasStockingRecord(
                        season_year=season_year,
                        user_hash=user_hash,
                        user_name=str(row["user_name"]),
                        wish=str(row["wish"]),
                        opened=True,
                        reward_cents=int(row["reward_cents"]),
                        santa_reply=str(row["santa_reply"]),
                        egg_unlocked=bool(row["egg_unlocked"]),
                        created_at=str(row["created_at"]),
                        opened_at=str(row["opened_at"]) if row["opened_at"] else None,
                        total_group_stockings=total,
                    ),
                    "already_opened",
                )
            self._credit_christmas_reward_in_tx(
                connection,
                chat_hash=chat_hash,
                user_hash=user_hash,
                display_name=clean_name,
                amount_cents=reward_cents,
                order_id=f"stocking:{season_year}:{chat_hash[:8]}:{user_hash[:10]}",
                tx_type="christmas_stocking",
                reason="圣诞袜拆礼奶币",
                now=current,
            )
            egg_unlocked = False
            if unlock_egg_character:
                egg_unlocked = self._unlock_christmas_egg_in_tx(
                    connection,
                    chat_hash=chat_hash,
                    user_hash=user_hash,
                    display_name=clean_name,
                    character=unlock_egg_character,
                    now_iso=now_iso,
                    source="christmas_stocking",
                )
            connection.execute(
                "UPDATE christmas_stockings "
                "SET opened = 1, reward_cents = ?, santa_reply = ?, "
                "    egg_unlocked = ?, user_name = ?, opened_at = ? "
                "WHERE chat_hash = ? AND season_year = ? AND user_hash = ?",
                (
                    reward_cents,
                    santa_reply,
                    1 if egg_unlocked else 0,
                    clean_name,
                    now_iso,
                    chat_hash,
                    season_year,
                    user_hash,
                ),
            )
            return (
                ChristmasStockingRecord(
                    season_year=season_year,
                    user_hash=user_hash,
                    user_name=clean_name,
                    wish=str(row["wish"]),
                    opened=True,
                    reward_cents=reward_cents,
                    santa_reply=santa_reply,
                    egg_unlocked=egg_unlocked,
                    created_at=str(row["created_at"]),
                    opened_at=now_iso,
                    total_group_stockings=total,
                ),
                "opened",
            )

    def christmas_tree_snapshot(
        self,
        *,
        chat_id: str,
        viewer_id: str,
        season_year: int,
    ) -> ChristmasTreeSnapshot:
        chat_hash = self.identity_hash(chat_id)
        viewer_hash = self.identity_hash(viewer_id)
        with self._connect() as connection:
            total_apples = int(
                connection.execute(
                    "SELECT COUNT(*) FROM christmas_apples "
                    "WHERE chat_hash = ? AND season_year = ?",
                    (chat_hash, season_year),
                ).fetchone()[0]
            )
            rows = connection.execute(
                "SELECT user_hash, user_name, wish, opened FROM christmas_stockings "
                "WHERE chat_hash = ? AND season_year = ? "
                "ORDER BY created_at DESC",
                (chat_hash, season_year),
            ).fetchall()
            stockings = tuple(
                (str(r["user_name"] or "奶家人"), str(r["wish"]), bool(r["opened"]))
                for r in rows
            )
            viewer_has = False
            viewer_opened = False
            for r in rows:
                if str(r["user_hash"]) == viewer_hash:
                    viewer_has = True
                    viewer_opened = bool(r["opened"])
                    break
            return ChristmasTreeSnapshot(
                season_year=season_year,
                total_apples=total_apples,
                stockings=stockings,
                viewer_has_stocking=viewer_has,
                viewer_stocking_opened=viewer_opened,
            )
