from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from ..domain.sticker_search import normalize
from ..persistence.storage import AssetRecord, BotStore
from .context import MessageContext
from .features.stickers import StickerRequest
from .response import AsyncTask, MessageAction, ResponsePlan

DeliverImage = Callable[[MessageContext, AssetRecord, str], Awaitable[bool]]


@dataclass
class SearchSession:
    touched_at: float
    query: str = ""
    refinement: str = ""
    seen: set[int] = field(default_factory=set)
    last_asset_id: int | None = None
    last_result_key: str | None = None

    @property
    def query_key(self) -> str:
        return json.dumps([normalize(self.query), normalize(self.refinement)], ensure_ascii=False)


class StickerSearchService:
    """找图会话只记短期上下文；收藏与反馈经 BotStore 持久化。"""

    def __init__(
        self,
        store: BotStore,
        deliver_image: DeliverImage,
        *,
        clock: Callable[[], float] = time.monotonic,
        session_ttl: float = 900,
        max_sessions: int = 512,
    ) -> None:
        self.store = store
        self.deliver_image = deliver_image
        self.clock = clock
        self.session_ttl = session_ttl
        self.max_sessions = max_sessions
        self.sessions: OrderedDict[tuple[str, str], SearchSession] = OrderedDict()
        # 固定数量的锁防止群友并发点击换图时选中同一结果，也不随用户数无限增长。
        self.locks = [asyncio.Lock() for _ in range(64)]

    @staticmethod
    def _text(context: MessageContext, text: str) -> ResponsePlan:
        return ResponsePlan(
            messages=(
                MessageAction(
                    content={"text": text},
                    options={"reply_to": context.message_id},
                ),
            ),
            handled=True,
        )

    def plan(self, context: MessageContext, request: StickerRequest) -> ResponsePlan:
        fallback = self._text(context, "找图暂时忙或发送未完成，请稍后再试；没有自动重发。")
        return ResponsePlan(
            tasks=(
                AsyncTask(
                    name="sticker_search",
                    lane="sticker_search",
                    run=lambda: self.handle(context, request),
                    fallback_messages=fallback.messages,
                ),
            ),
            handled=True,
        )

    def _session(self, key: tuple[str, str]) -> SearchSession | None:
        now = self.clock()
        for old_key, session in list(self.sessions.items()):
            if now - session.touched_at >= self.session_ttl:
                del self.sessions[old_key]
        session = self.sessions.get(key)
        if session is not None:
            session.touched_at = now
            self.sessions.move_to_end(key)
        return session

    def _remember(self, key: tuple[str, str], session: SearchSession) -> None:
        session.touched_at = self.clock()
        self.sessions[key] = session
        self.sessions.move_to_end(key)
        while len(self.sessions) > self.max_sessions:
            self.sessions.popitem(last=False)

    async def handle(self, context: MessageContext, request: StickerRequest) -> ResponsePlan:
        if not context.sender_id or not context.chat_id:
            return self._text(context, "暂时拿不到你的身份，请重新发送命令。")
        key = (context.chat_id, context.sender_id)
        async with self.locks[hash(key) % len(self.locks)]:
            return await self._handle(context, request, key)

    async def _handle(
        self,
        context: MessageContext,
        request: StickerRequest,
        key: tuple[str, str],
    ) -> ResponsePlan:
        identity = {"chat_id": context.chat_id, "sender_id": context.sender_id}
        external_only = context.platform != "feishu"
        session = self._session(key)
        if request.action == "favorites":
            if request.text and (not request.text.isascii() or not request.text.isdigit()):
                return self._text(context, "用法：我的表情，或「我的表情 2」翻页。")
            if len(request.text) > 5 or not 1 <= int(request.text or "1") <= 10000:
                return self._text(context, "页码请填 1 到 10000。")
            page = int(request.text or "1")
            assets, total = await asyncio.to_thread(
                self.store.favorite_stickers,
                **identity,
                page=page,
                external_only=external_only,
            )
            if not total:
                return self._text(
                    context, "你在当前聊天还没有收藏表情。找到喜欢的图后发送「收藏这张」。"
                )
            pages = (total + 7) // 8
            if page > pages:
                return self._text(context, f"收藏共有 {pages} 页，请发送「我的表情 1」。")
            lines = [f"我的表情 · 第 {page}/{pages} 页 · 共 {total} 张"]
            lines.extend(
                f"#{asset.id:04d} {' '.join((asset.description or '未标注表情').split())[:80]}"
                for asset in assets
            )
            lines.append(
                "发送「发表情 编号」重发；「取消收藏 编号」移除。收藏仅属于你在当前聊天的记录。"
            )
            return self._text(context, "\n".join(lines))

        if request.action in {"favorite", "unfavorite", "favorite_send"}:
            asset = None
            if request.text or request.action == "favorite_send":
                raw_id = request.text.lstrip("#")
                if not raw_id.isascii() or not raw_id.isdigit() or len(raw_id) > 12:
                    return self._text(context, "请填写收藏里的图片编号，例如「发表情 12」。")
                asset = await asyncio.to_thread(
                    self.store.favorite_sticker,
                    **identity,
                    asset_id=int(raw_id),
                    external_only=external_only,
                )
            elif context.reply_to_message_id:
                # 明确引用了图片就只处理这张，引用失效时不能误收藏上一张搜索结果。
                asset = await asyncio.to_thread(
                    self.store.asset_for_reference,
                    context.reply_to_message_id,
                    external_only=external_only,
                )
            elif session and session.last_asset_id is not None:
                asset = await asyncio.to_thread(
                    self.store.sticker_asset,
                    session.last_asset_id,
                    external_only=external_only,
                )
            if asset is None:
                return self._text(
                    context, "没有找到可操作的表情。请先找图、回复已收录图片，或查看「我的表情」。"
                )
            if request.action == "favorite_send":
                caption = f"我的收藏 #{asset.id:04d}\n{asset.description or ''}"
                if not await self.deliver_image(context, asset, caption):
                    return self._text(context, "这张收藏暂时没发出去，请稍后再试。")
                session = session or SearchSession(self.clock())
                session.last_asset_id, session.last_result_key = asset.id, None
                self._remember(key, session)
                return ResponsePlan(handled=True)
            favorite = request.action == "favorite"
            changed = await asyncio.to_thread(
                self.store.set_sticker_favorite,
                **identity,
                asset_id=asset.id,
                favorite=favorite,
            )
            if favorite:
                text = "已收藏" if changed else "已经收藏过"
                return self._text(context, f"{text} #{asset.id:04d}。发送「我的表情」查看。")
            return self._text(context, "已取消收藏。" if changed else "这张图不在你的收藏中。")

        if request.action == "search":
            if not normalize(request.text):
                return self._text(
                    context,
                    "找图用法：找图 + 描述，例如：\n"
                    "· 找图 无语\n"
                    "· 找图 笑死\n"
                    "· 找图 不想上班",
                )
            if len(request.text) > 200:
                return self._text(context, "找图描述请控制在 200 字以内。")
            session = SearchSession(self.clock(), query=request.text)
            self._remember(key, session)
        elif not session or not session.query:
            return self._text(
                context, "没有最近的找图记录。先发「找图 不想上班的奶蛙」，15 分钟内可继续换图。"
            )

        assert session is not None
        feedback = request.action == "feedback"
        if request.action == "refine":
            if not normalize(request.text) or len(request.text) > 100:
                return self._text(context, "请用 1 到 100 字描述调整，例如「更阴阳怪气一点」。")
            session.refinement = request.text
        elif feedback:
            if session.last_asset_id is None or session.last_result_key is None:
                return self._text(context, "还没有可反馈的找图结果，请先找图。")
            await asyncio.to_thread(
                self.store.reject_sticker_result,
                **identity,
                query_key=session.last_result_key,
                asset_id=session.last_asset_id,
            )

        matches = await asyncio.to_thread(
            self.store.search_assets,
            session.query,
            refinement=session.refinement,
            limit=200,
            external_only=external_only,
        )
        rejected = await asyncio.to_thread(
            self.store.rejected_sticker_results,
            **identity,
            query_key=session.query_key,
        )
        candidates = [item for item in matches if item.id not in session.seen | rejected]
        if not candidates:
            prefix = "已记下这张不贴切。" if feedback else ""
            return self._text(
                context,
                prefix
                + (
                    "这一轮没有更多匹配的图了。换个描述重新找图，或说「更开心一点」调整。"
                    if matches
                    else "没有找到贴合描述的表情，请换个说法；也可以补全图库描述后再找。"
                ),
            )
        # 单张图片读取/上传失败时自动顺延尝试下一张，避免用户反复撞到同一张坏图。
        max_attempts = min(len(candidates), 5)
        for asset in candidates[:max_attempts]:
            if not asset.path.is_file() or asset.path.stat().st_size == 0:
                continue
            caption = (
                ("已记下不贴切，试试这张。\n" if feedback else "")
                + f"#{asset.id:04d} {asset.description or ''}\n"
                + "换一张 · 收藏这张 · 不贴切\n也可以说「更阴阳怪气一点」调整。"
            )
            if await self.deliver_image(context, asset, caption):
                # 发送成功后才推进游标，失败或被取消的发送不能消耗结果或成为收藏目标。
                session.seen.add(asset.id)
                session.last_asset_id, session.last_result_key = asset.id, session.query_key
                self._remember(key, session)
                return ResponsePlan(handled=True)
        return self._text(context, "找到了，但图片暂时没发出去。发送「换一张」可再试。")
