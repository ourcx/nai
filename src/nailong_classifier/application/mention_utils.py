"""统一的 @提及 清理与目标用户提取工具。"""

from __future__ import annotations

import re
from collections.abc import Sequence

from .context import MentionRef, MessageContext, target_mentions

_MENTION_PLACEHOLDER = re.compile(r"[@＠]_user_\d+")
_AT_TAG = re.compile(r"<at\b[^>]*>.*?</at>", flags=re.IGNORECASE | re.DOTALL)
_INVISIBLE_CHARS = re.compile(r"[\u200b-\u200f\u2060\ufeff]")
_BOT_MENTION_PATTERN = re.compile(
    r"[@＠]?我是奶龙(?:\s+naiva)?",
    flags=re.IGNORECASE,
)
_DANGLING_NAIVA_PREFIX = re.compile(r"^naiva\b[\s，,：:]*", flags=re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")


def _looks_like_bot_name(name: str | None) -> bool:
    if not name:
        return False
    stripped = name.strip().lower()
    return stripped.startswith("我是奶龙") or stripped == "naiva"


def strip_all_mentions(
    text: str,
    mentions: Sequence[MentionRef] = (),
    *,
    mentioned_bot: bool = False,
) -> str:
    """清理文本中的所有 @提及、占位符、不可见字符与飞书群昵称残留。"""
    cleaned = _INVISIBLE_CHARS.sub("", text)
    cleaned = _AT_TAG.sub(" ", cleaned)
    cleaned = _MENTION_PLACEHOLDER.sub(" ", cleaned)
    if mentioned_bot:
        cleaned = _BOT_MENTION_PATTERN.sub(" ", cleaned)

    names = sorted(
        (m.name.strip() for m in mentions if m.name and m.name.strip()),
        key=len,
        reverse=True,
    )
    for name in names:
        cleaned = cleaned.replace(f"@{name}", " ").replace(f"＠{name}", " ")
    for mention in mentions:
        if mention.is_bot and mention.name and mention.name.strip():
            cleaned = cleaned.replace(mention.name.strip(), " ")

    cleaned = _WHITESPACE.sub(" ", cleaned).strip()
    if mentioned_bot:
        cleaned = _DANGLING_NAIVA_PREFIX.sub("", cleaned).strip()
    return cleaned


def extract_target_mentions(context: MessageContext) -> tuple[MentionRef, ...]:
    """提取被 @ 的真实群友，排除机器人（即使飞书未标记 is_bot=True）。"""
    # 先过滤掉明确标记 is_bot 或名字以机器人名称开头的 mention
    non_bot = [
        item
        for item in context.mentions
        if not item.is_bot and not _looks_like_bot_name(item.name)
    ]
    if context.mentioned_bot and len(non_bot) == len(context.mentions):
        # 机器人名字可能是自定义群昵称且 is_bot=False：回退到标准数量差启发式
        return tuple(
            item
            for item in target_mentions(context)
            if not _looks_like_bot_name(item.name)
        )
    return tuple(non_bot)
