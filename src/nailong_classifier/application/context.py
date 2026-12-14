from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class ResourceRef:
    """平台适配层提取出的资源引用。"""

    type: str
    key: str


@dataclass(frozen=True)
class MentionRef:
    user_id: str
    name: str | None = None
    is_bot: bool = False


@dataclass(frozen=True)
class MessageContext:
    """功能层使用的标准消息，不包含任何平台 SDK 对象。"""

    platform: str
    message_id: str
    chat_id: str
    sender_id: str
    text: str = ""
    chat_type: str = ""
    content_type: str = "text"
    sender_name: str | None = None
    mentioned_bot: bool = False
    reply_to_message_id: str | None = None
    resources: tuple[ResourceRef, ...] = ()
    mentions: tuple[MentionRef, ...] = ()
    event_type: str = "message"
    metadata: Mapping[str, Any] = field(default_factory=dict)


def target_mentions(context: MessageContext) -> tuple[MentionRef, ...]:
    """返回被 @ 的普通用户，排除机器人。

    飞书个别事件不标 is_bot，且正文里的 @显示名可能是群昵称、与 mention.name 不一致，
    所以不比较名字：正文已去掉机器人自己的 @，mention 数量多于正文 @ 数量的部分
    就是机器人（用户总是先 @ 机器人），按顺序从前面剔除。
    """
    mentions = [item for item in context.mentions if not item.is_bot]
    if context.mentioned_bot and len(mentions) == len(context.mentions):
        extra = len(mentions) - (context.text.count("@") + context.text.count("＠"))
        if extra > 0:
            mentions = mentions[extra:]
    return tuple(mentions)
