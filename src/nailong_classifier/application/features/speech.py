from __future__ import annotations

import re
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from ..context import MessageContext, target_mentions
from .intent import detect_intent
from ..response import ResponsePlan
from .base import Workload


SpeechVoice = Literal["nailong", "naiwa", "nainiang"]
SpeechMode = Literal["say", "cold", "praise", "callout"]


@dataclass(frozen=True)
class SpeechRequest:
    text: str
    voice: SpeechVoice
    mode: SpeechMode = "say"
    target_user_id: str | None = None
    target_name: str | None = None
    reason: str | None = None


HandleRequest = Callable[[MessageContext, SpeechRequest], Awaitable[ResponsePlan]]

_VOICE_PREFIX_MAP: dict[str, SpeechVoice] = {
    "奶龙": "nailong",
    "奶蛙": "naiwa",
    "奶娃": "naiwa",
    "奶娘": "nainiang",
}


def _strip_bot_mentions(context: MessageContext) -> str:
    text = context.text.strip()
    for mention in context.mentions:
        if mention.is_bot and mention.name:
            text = text.replace(f"@{mention.name}", "").replace(mention.name, "")
    return text.strip()


def _extract_non_bot_target(
    context: MessageContext,
    remainder: str,
) -> tuple[str | None, str | None, str]:
    """从提及或后续文本中提取目标用户和剩余事由。"""
    cleaned = remainder.strip()
    for mention in target_mentions(context):
        name = (mention.name or "").strip()
        if name:
            cleaned = cleaned.replace(f"@{name}", "").replace(name, "").strip()
        return mention.user_id, (name or None), cleaned

    if not cleaned:
        return None, None, ""
    cleaned = cleaned.lstrip("@").strip()
    parts = re.split(r"[\s，,：:]+", cleaned, maxsplit=1)
    target = parts[0].strip() if parts else ""
    reason = parts[1].strip() if len(parts) > 1 else ""
    return None, (target or None), reason


def _pick_voice(prefix: str | None, *, default_pool: tuple[SpeechVoice, ...]) -> SpeechVoice:
    if prefix and prefix in _VOICE_PREFIX_MAP:
        return _VOICE_PREFIX_MAP[prefix]
    return secrets.choice(default_pool)


def _parse_request(context: MessageContext) -> SpeechRequest | None:
    stripped = _strip_bot_mentions(context)
    if stripped == "奶蛙大笑":
        return SpeechRequest(text="哈哈哈哈哈哈哈哈！", voice="naiwa")

    naiwa_match = re.fullmatch(r"奶蛙说(?:(?:[\s：:]+|(?=[@＠]))(.*))?", stripped, flags=re.DOTALL)
    if naiwa_match:
        return SpeechRequest(text=(naiwa_match.group(1) or "").strip(), voice="naiwa")

    nainiang_match = re.fullmatch(r"奶娘说(?:(?:[\s：:]+|(?=[@＠]))(.*))?", stripped, flags=re.DOTALL)
    if nainiang_match:
        return SpeechRequest(text=(nainiang_match.group(1) or "").strip(), voice="nainiang")

    nailong_match = re.fullmatch(r"奶龙说(?:(?:[\s：:]+|(?=[@＠]))(.*))?", stripped, flags=re.DOTALL)
    if nailong_match:
        return SpeechRequest(text=(nailong_match.group(1) or "").strip(), voice="nailong")

    # 1. 语音冷暴力 / 阴阳 / 骂人
    cold_match = re.fullmatch(
        r"(?:(奶龙|奶蛙|奶娃|奶娘))?(?:语音|语言)?(?:冷暴力|阴阳一下|阴阳|骂他|骂她|怼他|怼她)(?:(?:[\s：:]+|(?=[@＠]))(.*))?",
        stripped,
        flags=re.DOTALL,
    )
    if cold_match:
        voice = _pick_voice(cold_match.group(1), default_pool=("nailong", "naiwa"))
        target_id, target_name, reason = _extract_non_bot_target(
            context, cold_match.group(2) or "",
        )
        return SpeechRequest(
            text="",
            voice=voice,
            mode="cold",
            target_user_id=target_id,
            target_name=target_name,
            reason=reason or None,
        )

    # 2. 语音夸夸
    praise_match = re.fullmatch(
        r"(?:(奶龙|奶蛙|奶娃|奶娘))?(?:语音|语言)?(?:夸夸我|夸我|夸夸|夸一下|猛夸)(?:(?:[\s：:]+|(?=[@＠]))(.*))?",
        stripped,
        flags=re.DOTALL,
    )
    if praise_match:
        voice = _pick_voice(praise_match.group(1), default_pool=("nailong", "naiwa"))
        target_id, target_name, reason = _extract_non_bot_target(
            context, praise_match.group(2) or "",
        )
        return SpeechRequest(
            text="",
            voice=voice,
            mode="praise",
            target_user_id=target_id,
            target_name=target_name,
            reason=reason or None,
        )

    # 3. 语音喊人 / 催人
    callout_match = re.fullmatch(
        r"(?:(奶龙|奶蛙|奶娃|奶娘))?(?:(?:语音|语言)喊人|喊人|帮我喊|帮我催|催一下|(?:语音|语言)催|喊一下|喊)(?:(?:[\s：:]+|(?=[@＠]))(.*))?",
        stripped,
        flags=re.DOTALL,
    )
    if callout_match:
        prefix = callout_match.group(1)
        remainder = (callout_match.group(2) or "").strip()
        # 避免单个“喊”误触发无目标闲聊
        if stripped == "喊" and not remainder and not any(not m.is_bot for m in context.mentions):
            return None
        voice = _pick_voice(prefix, default_pool=("nailong", "naiwa"))
        target_id, target_name, reason = _extract_non_bot_target(context, remainder)
        return SpeechRequest(
            text="",
            voice=voice,
            mode="callout",
            target_user_id=target_id,
            target_name=target_name,
            reason=reason or None,
        )

    return _rough_request(context, stripped)


def _rough_request(context: MessageContext, stripped: str) -> SpeechRequest | None:
    """严格命令未命中时的粗匹配意图识别。"""
    mentions = target_mentions(context)
    text = stripped
    for mention in mentions:
        if mention.name:
            text = text.replace(f"@{mention.name}", "").replace(mention.name, "")
    intent = detect_intent(text, has_target=bool(mentions))
    if intent is None or intent.name not in {"cold", "praise", "callout"}:
        return None
    voice = intent.voice or secrets.choice(("nailong", "naiwa"))
    target = mentions[0] if mentions else None
    return SpeechRequest(
        text="",
        voice=voice,  # type: ignore[arg-type]
        mode=intent.name,  # type: ignore[arg-type]
        target_user_id=target.user_id if target else None,
        target_name=(target.name or None) if target else None,
        reason=intent.reason or None,
    )


class SpeechFeature:
    name = "speech"
    priority = 9_950
    workload = Workload.INLINE

    def __init__(self, handle_request: HandleRequest) -> None:
        self.handle_request = handle_request

    def _request_for(self, context: MessageContext) -> SpeechRequest | None:
        if context.platform not in {"feishu", "qq"}:
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return _parse_request(context)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self.handle_request(context, request)
