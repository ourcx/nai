"""Qwen (千问) AI 动态模组发现与安全调度器。

将自然语言群聊请求通过本地关键词预筛 + Qwen ``POST /dispatch`` 路由为标准指令，
并在 Qwen 离线/超时/503 时提供确定性本地规则兜底，严格校验白名单后再交给
``FeatureRouter`` / ``ModRegistry`` 执行。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal

import httpx

from .context import MessageContext

LOGGER = logging.getLogger(__name__)

_INTENT_PATTERN = re.compile(
    r"想玩|我想|我要|给我|帮我|来个|来一[个发局张次把]|打开|看看|查看|抽一?[个发次]?|"
    r"参加|开一局|开启|买|逛|领|查一下|试试|玩一下|玩一局|召唤|启动|点开|进入"
)
_NEGATION_PATTERN = re.compile(
    r"(?:不想|不要|别|不玩|算了|取消|不需要|不用|不是想)"
)


@dataclass(frozen=True)
class AIModDispatchResult:
    """AI 模组路由判定结果。"""

    action: Literal["invoke", "chat"]
    mod_id: str | None = None
    command: str | None = None
    reason: str = ""


@dataclass(frozen=True)
class CatalogTool:
    """归一化后的模组工具描述。"""

    mod_id: str
    name: str
    cues: tuple[str, ...]
    description: str
    example: str


def resolve_dispatch_url(qwen_url: str) -> str:
    """从 ``NAILONG_QWEN_URL``（如 ``.../reply`` 或基地址）推导 ``/dispatch`` 地址。"""
    cleaned = qwen_url.strip().rstrip("/")
    if not cleaned:
        return ""
    if cleaned.endswith("/dispatch"):
        return cleaned
    if cleaned.endswith("/reply"):
        return cleaned[: -len("/reply")] + "/dispatch"
    return cleaned + "/dispatch"


def _field(entry: Any, key: str, default: Any = "") -> Any:
    if isinstance(entry, Mapping):
        return entry.get(key, default)
    return getattr(entry, key, default)


def normalize_catalog(
    source: Any,
    *,
    now: datetime | None = None,
) -> tuple[CatalogTool, ...]:
    """兼容 ``ModRegistry``、回调或任意序列，归一化为 ``CatalogTool`` 元组。"""
    if source is None:
        return ()

    raw_items: Iterable[Any]
    if hasattr(source, "export_ai_catalog") and callable(source.export_ai_catalog):
        try:
            raw_items = source.export_ai_catalog(now=now)
        except TypeError:
            raw_items = source.export_ai_catalog()
    elif callable(source):
        raw_items = source()
    else:
        raw_items = source

    tools: list[CatalogTool] = []
    seen_ids: set[str] = set()
    for entry in raw_items or ():
        mod_id = str(_field(entry, "mod_id", "") or "").strip()
        example = str(_field(entry, "example", "") or "").strip()
        if not mod_id or not example or mod_id in seen_ids:
            continue
        name = str(_field(entry, "name", "") or mod_id).strip()
        description = str(_field(entry, "description", "") or name).strip()
        raw_cues = _field(entry, "cues", ()) or ()
        if isinstance(raw_cues, str):
            raw_cues = (raw_cues,)
        cues = tuple(str(cue).strip() for cue in raw_cues if str(cue).strip())
        seen_ids.add(mod_id)
        tools.append(
            CatalogTool(
                mod_id=mod_id,
                name=name,
                cues=cues,
                description=description,
                example=example,
            )
        )
    return tuple(tools)


def _cue_in_text(text: str, text_lower: str, cue: str) -> bool:
    if cue.isascii():
        return cue.lower() in text_lower
    return cue in text


def build_synthetic_context(
    context: MessageContext,
    command: str,
    *,
    mod_id: str | None = None,
) -> MessageContext:
    """基于原始消息构造合成 ``MessageContext``，以便重路由到 ``FeatureRouter``。"""
    clean_command = command.strip()
    if not clean_command:
        raise ValueError("command must be non-empty")
    metadata = dict(context.metadata)
    metadata["ai_dispatched"] = True
    metadata["ai_original_text"] = context.text
    if mod_id:
        metadata["ai_dispatched_mod_id"] = mod_id
    return replace(
        context,
        text=clean_command,
        metadata=metadata,
    )


class AIModDispatcher:
    """使用本地关键词预筛 + Qwen ``/dispatch`` 的安全模组调度器。"""

    def __init__(
        self,
        *,
        qwen_url: str | None,
        qwen_token: str | None,
        catalog_source: Any,
        timeout: float = 3.0,
        max_tools: int = 6,
        enable_local_fallback: bool = True,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.qwen_url = (qwen_url or "").strip()
        self.qwen_token = (qwen_token or "").strip()
        self.catalog_source = catalog_source
        self.timeout = timeout
        self.max_tools = max(1, min(int(max_tools), 9))
        self.enable_local_fallback = enable_local_fallback
        self._client_factory = client_factory

    @property
    def dispatch_url(self) -> str:
        return resolve_dispatch_url(self.qwen_url)

    def load_catalog(self, *, now: datetime | None = None) -> tuple[CatalogTool, ...]:
        return normalize_catalog(self.catalog_source, now=now)

    def prefilter_candidates(
        self,
        message: str,
        catalog: Sequence[CatalogTool],
    ) -> list[CatalogTool]:
        """基于模组 ``cues``（及名称/示例）做零延迟本地预筛，纯闲聊不请求千问。"""
        text = message.strip()
        if not text:
            return []
        text_lower = text.lower()
        scored: list[tuple[int, int, int, CatalogTool]] = []
        for idx, tool in enumerate(catalog):
            all_cues = dict.fromkeys((*tool.cues, tool.name, tool.example))
            hits = [cue for cue in all_cues if cue and _cue_in_text(text, text_lower, cue)]
            if not hits:
                continue
            max_len = max(len(cue) for cue in hits)
            scored.append((len(hits), max_len, -idx, tool))
        scored.sort(reverse=True)
        return [item[3] for item in scored[: self.max_tools]]

    def _local_fallback(
        self,
        message: str,
        candidates: Sequence[CatalogTool],
    ) -> AIModDispatchResult:
        if not self.enable_local_fallback or not candidates:
            return AIModDispatchResult(action="chat", reason="qwen_unavailable")

        text = message.strip()
        text_lower = text.lower()
        if _NEGATION_PATTERN.search(text):
            return AIModDispatchResult(action="chat", reason="fallback_negated")

        # 1) 明确提到示例指令或模组名称时直接命中
        for tool in candidates:
            if _cue_in_text(text, text_lower, tool.example) or _cue_in_text(
                text, text_lower, tool.name
            ):
                return AIModDispatchResult(
                    action="invoke",
                    mod_id=tool.mod_id,
                    command=tool.example,
                    reason="local_fallback_exact",
                )

        # 2) 带明确行动意图词 + 命中 cue 时选择最高分候选
        if _INTENT_PATTERN.search(text):
            top = candidates[0]
            return AIModDispatchResult(
                action="invoke",
                mod_id=top.mod_id,
                command=top.example,
                reason="local_fallback_intent",
            )

        return AIModDispatchResult(action="chat", reason="fallback_chat")

    def _validate_qwen_payload(
        self,
        payload: Any,
        whitelist: Mapping[str, CatalogTool],
    ) -> AIModDispatchResult:
        if not isinstance(payload, Mapping):
            return AIModDispatchResult(action="chat", reason="invalid_qwen_response")

        action = payload.get("action")
        if action == "chat":
            return AIModDispatchResult(action="chat", reason="qwen_chat")
        if action != "invoke":
            return AIModDispatchResult(action="chat", reason="invalid_qwen_action")

        raw_mod_id = payload.get("mod_id")
        raw_command = payload.get("command")
        if not isinstance(raw_mod_id, str) or raw_mod_id.strip() not in whitelist:
            LOGGER.warning("AIModDispatcher rejected unknown mod_id=%r", raw_mod_id)
            return AIModDispatchResult(action="chat", reason="rejected_unknown_mod")

        mod_id = raw_mod_id.strip()
        if not isinstance(raw_command, str):
            LOGGER.warning("AIModDispatcher rejected non-string command for mod_id=%s", mod_id)
            return AIModDispatchResult(action="chat", reason="rejected_empty_command")

        command = raw_command.strip()
        if not command or len(command) > 64 or "\n" in command or "\r" in command:
            LOGGER.warning(
                "AIModDispatcher rejected invalid command=%r for mod_id=%s",
                command,
                mod_id,
            )
            return AIModDispatchResult(action="chat", reason="rejected_empty_command")

        return AIModDispatchResult(
            action="invoke",
            mod_id=mod_id,
            command=command,
            reason="qwen_invoke",
        )

    async def decide(
        self,
        message: str,
        *,
        now: datetime | None = None,
    ) -> AIModDispatchResult:
        """判断是否将自然语言消息动态调度为某个已注册模组的指令。"""
        text = message.strip()
        if not text:
            return AIModDispatchResult(action="chat", reason="empty_message")

        catalog = self.load_catalog(now=now)
        if not catalog:
            return AIModDispatchResult(action="chat", reason="empty_catalog")

        candidates = self.prefilter_candidates(text, catalog)
        if not candidates:
            return AIModDispatchResult(action="chat", reason="no_cue_match")

        whitelist = {tool.mod_id: tool for tool in candidates}
        url = self.dispatch_url
        if not url or not self.qwen_token:
            return self._local_fallback(text, candidates)

        request_body = {
            "message": text[:160],
            "tools": [
                {
                    "mod_id": tool.mod_id,
                    "description": tool.description[:120],
                    "example": tool.example[:64],
                }
                for tool in candidates
            ],
        }
        try:
            client_cm = (
                self._client_factory()
                if self._client_factory is not None
                else httpx.AsyncClient(timeout=self.timeout, trust_env=False)
            )
            async with client_cm as client:
                response = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {self.qwen_token}"},
                    json=request_body,
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            LOGGER.info("AIModDispatcher fallback after Qwen error (%s)", type(error).__name__)
            return self._local_fallback(text, candidates)

        return self._validate_qwen_payload(payload, whitelist)

    @staticmethod
    def build_synthetic_context(
        context: MessageContext,
        command: str,
        *,
        mod_id: str | None = None,
    ) -> MessageContext:
        return build_synthetic_context(context, command, mod_id=mod_id)
