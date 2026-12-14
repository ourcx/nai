from __future__ import annotations

import asyncio
import logging
import re
import secrets
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from ...adapters.base import CardAction, ErrorCode, IdentityScope
from ...domain.drift_bottle import DRIFT_BOTTLE_NOTES
from ...persistence.storage import BotStore, DriftBottle
from ..context import MessageContext
from ..dispatch import DeliveryGateway
from ..response import MessageAction, ResponsePlan
from .base import Workload

LOGGER = logging.getLogger(__name__)
OPEN_BOTTLE_ACTION = "open_drift_bottle"
COMMENT_FIELD = "drift_bottle_comment"
MAX_BOTTLE_TEXT = 200
GROUP_COOLDOWN = timedelta(days=1)
PRIVATE_COOLDOWN = timedelta(days=7)
PRIVATE_POLL_SECONDS = 3600
RNG = secrets.SystemRandom()

FIND_COMMANDS = {"漂流瓶", "找漂流瓶", "捡漂流瓶"}
THROW_COMMAND = re.compile(r"扔漂流瓶(?:[ \t:：]+(.*))?", re.DOTALL)
PICK_COMMAND = re.compile(r"拾取漂流瓶[ \t]+#?([0-9]{1,12})")
COMMENT_COMMAND = re.compile(r"评论漂流瓶[ \t]+#?([0-9]{1,12})(?:[ \t:：]+(.*))?", re.DOTALL)
MY_BOTTLES_COMMAND = "我的漂流瓶"
SUBSCRIBE_COMMAND = "订阅漂流瓶"
UNSUBSCRIBE_COMMAND = "取消订阅漂流瓶"
COMMANDS = FIND_COMMANDS | {SUBSCRIBE_COMMAND, UNSUBSCRIBE_COMMAND, MY_BOTTLES_COMMAND}


def _text(content: str) -> dict[str, Any]:
    return {"tag": "div", "text": {"tag": "plain_text", "content": content}}


def build_drift_bottle_card(
    bottle: DriftBottle, *, opened: bool, comments: tuple[str, ...] = (),
) -> dict[str, Any]:
    heading = "捡到一封信" if opened else "有个漂流瓶漂过来了"
    elements: list[dict[str, Any]] = [
        {
            "tag": "markdown",
            "content": f"**{heading}**",
            "text_size": "heading-3",
            "margin": "4px 16px 0px 16px",
        },
    ]
    if opened:
        elements.append({
            "tag": "column_set",
            "margin": "0px 16px 0px 16px",
            "columns": [{
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "background_style": "blue-50",
                "padding": "10px 12px",
                "vertical_spacing": "4px",
                "elements": [
                    {
                        "tag": "markdown",
                        "content": f"漂流瓶 #{bottle.id:03d}",
                        "text_size": "notation",
                    },
                    _text(bottle.body),
                ],
            }],
        })
        if comments:
            elements.append({
                "tag": "markdown",
                "content": "**最近留言**",
                "text_size": "notation",
                "margin": "4px 16px 0px 16px",
            })
            elements.extend(
                dict(_text(item), margin="0px 16px 0px 20px") for item in comments
            )
        elements.append(build_comment_form())
    else:
        elements.append(
            {
                "tag": "button",
                "type": "primary",
                "margin": "0px 16px 14px 16px",
                "text": {"tag": "plain_text", "content": "拾取漂流瓶"},
                "behaviors": [
                    {
                        "type": "callback",
                        "value": {"action": OPEN_BOTTLE_ACTION, "token": bottle.token},
                    }
                ],
            }
        )
    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "enable_forward": False,
            "width_mode": "compact",
            "summary": {"content": f"漂流瓶 #{bottle.id:03d} · {heading}" if opened else heading},
        },
        "body": {"padding": "0px", "vertical_spacing": "8px", "elements": elements},
    }


def build_comment_form() -> dict[str, Any]:
    return {
        "tag": "form",
        "name": "drift_bottle_comment_form",
        "direction": "horizontal",
        "horizontal_spacing": "8px",
        "vertical_align": "center",
        "padding": "2px 16px 14px 16px",
        "elements": [
            {
                "tag": "input",
                "name": COMMENT_FIELD,
                "required": True,
                "max_length": MAX_BOTTLE_TEXT,
                "width": "fill",
                "placeholder": {"tag": "plain_text", "content": "留句话"},
            },
            {
                "tag": "button",
                "name": "drift_bottle_comment_submit",
                "form_action_type": "submit",
                "type": "primary",
                "text": {"tag": "plain_text", "content": "发表"},
            },
        ],
    }


class DriftBottleFeature:
    name = "drift_bottle"
    priority = 9_845
    workload = Workload.INLINE

    def __init__(
        self,
        store: BotStore,
        delivery: DeliveryGateway,
        scope: IdentityScope,
        wrap_card: Callable[[dict[str, Any], int], dict[str, Any]],
    ) -> None:
        self.store = store
        self.delivery = delivery
        self.scope = scope
        self.wrap_card = wrap_card

    def matches(self, context: MessageContext) -> bool:
        text = context.text.strip()
        if context.platform == "qq" and (
            PICK_COMMAND.fullmatch(text) or COMMENT_COMMAND.fullmatch(text)
        ):
            return True
        commands = FIND_COMMANDS | {MY_BOTTLES_COMMAND} if context.platform == "qq" else COMMANDS
        return (
            context.platform in {"feishu", "qq"}
            and (context.chat_type == "p2p" or context.mentioned_bot)
            and (text in commands or THROW_COMMAND.fullmatch(text) is not None)
        )

    def _pool_key(self, context: MessageContext) -> str:
        if context.platform != "qq":
            return self.scope.prefix
        # QQ 群成员标识按群作用域归一化，池也按群分开，避免跨群无法判断是不是本人。
        suffix = (
            "private" if context.chat_type == "p2p" else self.store.identity_hash(context.chat_id)
        )
        return f"{self.scope.prefix}drift:{suffix}"

    async def handle(self, context: MessageContext) -> ResponsePlan:
        command = context.text.strip()
        private = context.chat_type == "p2p"
        if context.platform == "qq":
            pick = PICK_COMMAND.fullmatch(command)
            comment = COMMENT_COMMAND.fullmatch(command)
            if pick or comment:
                message = await self._qq_action(context, pick, comment)
                return ResponsePlan(messages=(MessageAction(content=message),), handled=True)
        throwing = THROW_COMMAND.fullmatch(command)
        if throwing:
            body = (throwing[1] or "").strip()
            if not body:
                reply = "在「扔漂流瓶」后面写一句话，例如「扔漂流瓶 今天的风会吹到谁那里？」"
            elif len(body) > MAX_BOTTLE_TEXT or len(body.splitlines()) != 1:
                reply = f"瓶子只能装一行，最多 {MAX_BOTTLE_TEXT} 个字。"
            elif not context.sender_id or not context.message_id:
                reply = "这次没扔出去，重新发一次试试。"
            else:
                await asyncio.to_thread(
                    self.store.throw_drift_bottle,
                    self._pool_key(context), context.sender_id, context.message_id, body,
                )
                where = "在本会话" if context.platform == "qq" else "私聊"
                reply = f"扔出去了，等别人捡到。{where}发「我的漂流瓶」可以看留言。"
            return ResponsePlan(messages=(MessageAction(content={"text": reply}),), handled=True)
        if command == MY_BOTTLES_COMMAND:
            return await self._my_bottles(context)
        if command in FIND_COMMANDS:
            if not private or context.sender_id:
                await self._send_bottle(
                    context.chat_id,
                    self.store.identity_hash(context.sender_id) if private else None,
                )
                return ResponsePlan(handled=True)
            reply = "暂时没认出你是谁，再发一次「找漂流瓶」试试。"
        elif not private:
            reply = "来私聊发「订阅漂流瓶」或「取消订阅漂流瓶」。"
        elif not context.sender_id:
            reply = "暂时没认出你是谁，再发一次指令试试。"
        else:
            subscribed = command == SUBSCRIBE_COMMAND
            await asyncio.to_thread(
                self.store.set_drift_bottle_subscription,
                context.chat_id,
                context.sender_id,
                subscribed,
            )
            reply = (
                "重新打开了，奶龙偶尔会往这里丢一个漂流瓶。"
                if subscribed
                else "以后不会主动发漂流瓶了。想捡时发「找漂流瓶」。"
            )
        return ResponsePlan(
            messages=(
                MessageAction(content={"text": reply}, options={"reply_to": context.message_id}),
            ),
            handled=True,
        )

    async def _my_bottles(self, context: MessageContext) -> ResponsePlan:
        message: dict[str, Any] = {"text": "私聊发「我的漂流瓶」，可以查看瓶子的状态和留言。"}
        if (context.chat_type == "p2p" or context.platform == "qq") and context.sender_id:
            bottles = await asyncio.to_thread(
                self.store.my_drift_bottles, self._pool_key(context), context.sender_id,
            )
            if bottles:
                entries = []
                is_qq = context.platform == "qq"
                if is_qq:
                    bottles = bottles[:3]
                for body, picked, comments in bottles:
                    status = "已被捡到" if picked else "漂流中"
                    latest = comments[-2:] if is_qq else comments
                    entries.append("\n".join([f"「{body}」", status, *(f"· {c}" for c in latest)]))
                if is_qq:
                    message = {"text": "\n\n".join(["我的漂流瓶", *entries])}
                else:
                    elements = [_text("我的漂流瓶")]
                    for entry in entries:
                        elements.extend(({"tag": "hr"}, _text(entry)))
                    message = {"card": {"schema": "2.0", "config": {"enable_forward": False},
                                        "body": {"elements": elements}}}
            else:
                message = {"text": "还没有扔过瓶子，发「扔漂流瓶」加一句话试试。"}
        return ResponsePlan(messages=(MessageAction(content=message),), handled=True)

    @staticmethod
    def _qq_bottle(bottle: DriftBottle, *, opened: bool, comments: tuple[str, ...] = ()) -> dict:
        if not opened:
            command = f"拾取漂流瓶 {bottle.id}"
            return {
                "text": (
                    f"漂流瓶 #{bottle.id:03d}\n"
                    "状态：有个漂流瓶漂过来了\n"
                    f"打开方式：发送「{command}」即可拆开"
                ),
                "visual_caption": f"发「{command}」拆开",
                "command_buttons": ((("拾取漂流瓶", command, True),),),
            }
        command = f"评论漂流瓶 {bottle.id} "
        text = [
            f"漂流瓶 #{bottle.id:03d} · 瓶中信",
            f"内容：{bottle.body}",
        ]
        if comments:
            text.append("最近留言")
            text.extend(f"· {item}" for item in comments)
        text.append(f"留句话：发送「{command}你的留言」")
        return {
            "text": "\n".join(text),
            "visual_caption": f"发「{command}你的留言」留言",
            "command_buttons": ((("给瓶子留言", command, False),),),
        }

    async def _qq_action(
        self, context: MessageContext, pick: re.Match[str] | None, comment: re.Match[str] | None,
    ) -> dict:
        if not context.sender_id:
            return {"text": "这次没认出你是谁，再试一次。"}
        if pick:
            token = await asyncio.to_thread(
                self.store.drift_bottle_token, context.chat_id, int(pick[1]),
            )
            if token:
                bottle = await asyncio.to_thread(
                    self.store.open_drift_bottle,
                    token, context.chat_id, None, context.sender_id,
                    pool_key=self._pool_key(context),
                )
                if bottle is not None:
                    comments = await asyncio.to_thread(self.store.drift_bottle_comments, bottle.id)
                    return self._qq_bottle(bottle, opened=True, comments=comments)
        elif comment:
            body = (comment[2] or "").strip()
            if not body or len(body) > MAX_BOTTLE_TEXT or len(body.splitlines()) != 1:
                return {"text": f"在评论指令后写一句话，最多 {MAX_BOTTLE_TEXT} 个字。"}
            result = await asyncio.to_thread(
                self.store.comment_on_drift_bottle,
                context.chat_id, None, context.sender_id, body, bottle_id=int(comment[1]),
            )
            if result is not None:
                return {"text": "留言放进瓶子了。"}
        return {"text": "这只瓶子现在打不开。发「找漂流瓶」再找一只吧。"}

    async def _send_bottle(
        self,
        chat_id: str,
        recipient_hash: str | None,
        *,
        cooldown: timedelta | None = None,
        private_proactive: bool = False,
    ) -> bool:
        bottle = await asyncio.to_thread(
            self.store.create_drift_bottle,
            chat_id,
            recipient_hash,
            DRIFT_BOTTLE_NOTES,
            cooldown=cooldown,
            private_proactive=private_proactive,
        )
        if bottle is None:
            return False
        result = await self.delivery.send(
            chat_id,
            self._qq_bottle(bottle, opened=False) if self.scope.platform == "qq"
            else self.wrap_card(build_drift_bottle_card(bottle, opened=False), bottle.id),
        )
        if result.success:
            if result.message_id:
                await asyncio.to_thread(
                    self.store.bind_drift_bottle_message,
                    bottle.token,
                    result.message_id,
                )
            return True
        if result.error and result.error.code == ErrorCode.SEND_TIMEOUT:
            # 飞书可能已经收到了卡片，保留令牌和冷却，等客户端点击时确认消息。
            return True
        if self.scope.platform == "qq" or cooldown is not None or (
            result.error and result.error.code == ErrorCode.TARGET_REVOKED
        ):
            await asyncio.to_thread(self.store.discard_unsent_drift_bottle, bottle.token)
            return False
        await self.delivery.send(
            chat_id,
            {"text": f"漂流瓶 #{bottle.id:03d}\n{bottle.body}"},
        )
        return True

    async def maybe_drop_in_group(self, context: MessageContext) -> bool:
        if (
            context.platform not in {"feishu", "qq"}
            or context.chat_type not in {"group", "topic"}
            or context.content_type != "text"
            or RNG.randrange(1000) >= 8
            or not await asyncio.to_thread(self.store.proactive_enabled, context.chat_id)
        ):
            return False
        return await self._send_bottle(context.chat_id, None, cooldown=GROUP_COOLDOWN)

    async def private_drop_loop(self, chat_locks: dict[str, asyncio.Lock]) -> None:
        while True:
            await asyncio.sleep(PRIVATE_POLL_SECONDS)
            try:
                if RNG.randrange(3) == 0:
                    await self.drop_private_bottle(chat_locks)
            except Exception:
                LOGGER.exception("Private drift bottle delivery failed")

    async def drop_private_bottle(self, chat_locks: dict[str, asyncio.Lock]) -> None:
        targets = await asyncio.to_thread(self.store.private_drift_bottle_targets, PRIVATE_COOLDOWN)
        eligible = [item for item in targets if self.scope.owns("chat", item[0])]
        if eligible:
            chat_id, recipient_hash = RNG.choice(eligible)
            # 和本会话的退订指令串行，发送前存储层还会检查订阅状态。
            async with chat_locks.setdefault(chat_id, asyncio.Lock()):
                await self._send_bottle(
                    chat_id, recipient_hash, cooldown=PRIVATE_COOLDOWN, private_proactive=True,
                )

    async def open_bottle(self, event: CardAction) -> None:
        token = event.value.get("token")
        if not isinstance(token, str) or not event.chat_id or not event.operator_id:
            return
        bottle = await asyncio.to_thread(
            self.store.open_drift_bottle,
            token,
            event.chat_id,
            event.message_id,
            event.operator_id,
            pool_key=self.scope.prefix,
        )
        if bottle is None:
            return
        comments = await asyncio.to_thread(self.store.drift_bottle_comments, bottle.id)
        await self._show_open_bottle(event.message_id, bottle, comments)

    async def comment_on_bottle(self, event: CardAction) -> None:
        body = event.form_value.get(COMMENT_FIELD)
        if not isinstance(body, str) or not event.chat_id or not event.operator_id:
            return
        body = body.strip()
        if not body or len(body) > MAX_BOTTLE_TEXT or len(body.splitlines()) != 1:
            return
        updated = await asyncio.to_thread(
            self.store.comment_on_drift_bottle,
            event.chat_id, event.message_id, event.operator_id, body,
        )
        if updated is not None:
            await self._show_open_bottle(event.message_id, *updated)

    async def _show_open_bottle(
        self, message_id: str, bottle: DriftBottle, comments: tuple[str, ...],
    ) -> None:
        card = self.wrap_card(
            build_drift_bottle_card(bottle, opened=True, comments=comments), bottle.id,
        )
        result = await self.delivery.update_card(message_id, card)
        if not result.success:
            LOGGER.warning("Drift bottle card update failed error=%s", result.error)
