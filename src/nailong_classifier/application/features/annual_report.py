"""年度报告命令解析与 Feature 入口。"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from ..context import MessageContext
from ..response import ResponsePlan
from .base import Workload

AnnualScope = Literal["personal", "group"]


@dataclass(frozen=True)
class AnnualReportRequest:
    scope: AnnualScope
    year: int | None = None


HandleAnnualRequest = Callable[[MessageContext, AnnualReportRequest], Awaitable[ResponsePlan]]

_GROUP_ANNUAL_RE = re.compile(
    r"^(?:(?P<year>20\d{2})\s*年?\s*)?(?:本?群|群聊)\s*(?:(?P<year_mid>20\d{2})\s*年?\s*)?(?:奶家|奶龙|奶蛙)?年度(?:报告|总结|账单|记忆)(?:\s*(?P<year2>20\d{2})\s*年?)?$"
)
_PERSONAL_ANNUAL_RE = re.compile(
    r"^(?:(?P<year>20\d{2})\s*年?\s*)?(?:我的|个人)?\s*(?:(?P<year_mid>20\d{2})\s*年?\s*)?(?:奶家|奶龙|奶蛙)?年度(?:报告|总结|账单|记忆)(?:\s*(?P<year2>20\d{2})\s*年?)?$"
)


def _strip_mentions(context: MessageContext) -> str:
    text = context.text.strip()
    for mention in context.mentions:
        if mention.name:
            text = text.replace(f"@{mention.name}", "").replace(mention.name, "")
    text = re.sub(r"@\S+", "", text)
    return text.strip(" \t\r\n，,：:。!！?？")


def parse_annual_report_request(text: str) -> AnnualReportRequest | None:
    cleaned = text.strip(" \t\r\n，,：:。!！?？")
    if not cleaned:
        return None
    for pattern, scope in (
        (_GROUP_ANNUAL_RE, "group"),
        (_PERSONAL_ANNUAL_RE, "personal"),
    ):
        match = pattern.fullmatch(cleaned)
        if match:
            raw_year = match.group("year") or match.group("year_mid") or match.group("year2")
            year = int(raw_year) if raw_year and raw_year.isdigit() else None
            if year is not None and not (2020 <= year <= 2099):
                return None
            return AnnualReportRequest(scope=scope, year=year)
    return None


class AnnualReportFeature:
    name = "annual_report"
    priority = 8_950
    workload = Workload.BACKGROUND

    def __init__(self, handler: HandleAnnualRequest) -> None:
        self._handler = handler

    def matches(self, context: MessageContext) -> bool:
        if context.content_type not in {"text", "post"}:
            return False
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return False
        cleaned = _strip_mentions(context)
        return parse_annual_report_request(cleaned) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        cleaned = _strip_mentions(context)
        request = parse_annual_report_request(cleaned)
        if request is None:
            return ResponsePlan(handled=False)
        return await self._handler(context, request)
