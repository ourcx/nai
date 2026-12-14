from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from ...imaging.gaussian_splat import GaussianStyle
from ..context import MessageContext
from ..response import ResponsePlan
from .base import Workload

GaussianLabelOverride = Literal["nailong", "naiwa"] | None


@dataclass(frozen=True)
class GaussianSplatRequest:
    style: GaussianStyle = "full-sticker"
    label_override: GaussianLabelOverride = None


HandleRequest = Callable[[MessageContext, GaussianSplatRequest], Awaitable[ResponsePlan]]

_LABEL_MAP: dict[str, Literal["nailong", "naiwa"]] = {
    "奶龙": "nailong",
    "奶蛙": "naiwa",
    "奶娃": "naiwa",
}

_GAUSSIAN_CMD_RE = re.compile(
    r"^(?:(?:把这张图|把这图|这张图|这图|表情包|表情|奶图)?(?:转成|转为|转|做成|生成)?)?"
    r"(?:"
    r"(?P<cloud>高斯点云|点云\s*3d|点云化|高斯泼溅\s*点云|伪\s*3d\s*点云|3d\s*点云)"
    r"|(?P<full>高斯泼溅|高斯\s*3d|高斯化|伪\s*3d(?:表情包|表情|奶图|效果|化)?|3d化|3d(?:表情包|表情|奶图))"
    r"|(?P<role_cloud>点云)(?P<role1>奶龙|奶蛙|奶娃)"
    r"|(?P<role_full>高斯泼溅|高斯|伪\s*3d|3d)(?P<role2>奶龙|奶蛙|奶娃)"
    r")"
    r"(?:\s+(?P<mode>点云|粒子|完整|原图))?$",
    flags=re.IGNORECASE,
)


def parse_gaussian_splat_request(text: str) -> GaussianSplatRequest | None:
    stripped = text.strip()
    if not stripped:
        return None
    match = _GAUSSIAN_CMD_RE.fullmatch(stripped)
    if not match:
        return None
    mode = match.group("mode")
    if mode in {"点云", "粒子"}:
        style: GaussianStyle = "point-cloud"
    elif mode in {"完整", "原图"}:
        style = "full-sticker"
    elif match.group("cloud") or match.group("role_cloud"):
        style = "point-cloud"
    else:
        style = "full-sticker"
    role_word = match.group("role1") or match.group("role2")
    return GaussianSplatRequest(
        style=style,
        label_override=_LABEL_MAP.get(role_word) if role_word else None,
    )


class GaussianSplatFeature:
    """将回复/附带的图片或随机奶图转换为伪 3D 高斯泼溅动图（飞书 GIF / QQ 静态 3D 预览）。"""

    name = "gaussian_splat"
    priority = 9_934
    workload = Workload.BACKGROUND

    def __init__(self, handle_request: HandleRequest) -> None:
        self.handle_request = handle_request

    def _request_for(self, context: MessageContext) -> GaussianSplatRequest | None:
        if context.platform not in {"feishu", "qq"}:
            return None
        if context.chat_type != "p2p" and not context.mentioned_bot:
            return None
        return parse_gaussian_splat_request(context.text)

    def matches(self, context: MessageContext) -> bool:
        return self._request_for(context) is not None

    async def handle(self, context: MessageContext) -> ResponsePlan:
        request = self._request_for(context)
        if request is None:
            return ResponsePlan()
        return await self.handle_request(context, request)
