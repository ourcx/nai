"""粗匹配意图识别：严格命令没命中时，按关键词打分兜底识别语音/配音/关系网意图。

只在已经被 @ 或私聊的前提下使用；文本过长或没有语音/目标线索时不触发，避免抢走正常聊天。
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Intent:
    name: str  # cold / praise / callout / dub / leaderboard / genealogy / affinity
    voice: str | None = None  # nailong / naiwa / nainiang
    reason: str = ""


_VOICE_WORDS = {"奶龙": "nailong", "奶蛙": "naiwa", "奶娃": "naiwa", "奶娘": "nainiang"}
_VOICE_CUE_RE = re.compile(r"语音|语言|语意|奶龙|奶蛙|奶娃|奶娘|用.{0,3}声音|读出来|念出来")
_FILLER_RE = re.compile(
    r"帮我|给我|替我|请|麻烦|能不能|可不可以|可以|一下|一个|一段|来个|来段|来点|"
    r"吧|啊|呀|嘛|呢|哦|哈|给他|给她|对他|对她|他|她|用|的"
)
_COLD_RE = re.compile(r"冷暴力|阴阳|怼|骂|嘲讽|损他|损她|emo|拉黑")
_PRAISE_RE = re.compile(r"夸|彩虹屁|赞美|表扬|吹")
_CALLOUT_RE = re.compile(r"喊|催|叫(?:他|她|人)?|call|召唤|找")
_DUB_RE = re.compile(r"配音|配个音|配一下音|配段音")
_BOARD_RE = re.compile(r"cp榜|CP榜|关系网|奶家人榜|配对榜|搭子榜")
_GENEALOGY_RE = re.compile(r"族谱|配对记录|搭子记录|我的搭子|历史搭子")
_AFFINITY_RE = re.compile(r"缘分|合不合|配不配|般配|有多配")

MAX_ROUGH_LENGTH = 24


def _voice_of(text: str) -> str | None:
    for word, voice in _VOICE_WORDS.items():
        if word in text:
            return voice
    return None


def _clean_reason(text: str, *patterns: re.Pattern[str]) -> str:
    cleaned = text
    for pattern in patterns:
        cleaned = pattern.sub("", cleaned)
    cleaned = _VOICE_CUE_RE.sub("", cleaned)
    cleaned = _FILLER_RE.sub("", cleaned)
    return re.sub(r"[\s@＠，,。.！!？?：:]+", " ", cleaned).strip()


def detect_intent(text: str, *, has_target: bool) -> Intent | None:
    """粗匹配：返回意图；text 应已去掉机器人的 @ 与目标用户的显示名。"""
    stripped = text.strip()
    if not stripped or len(stripped) > MAX_ROUGH_LENGTH:
        return None
    voice = _voice_of(stripped)
    voice_cue = bool(_VOICE_CUE_RE.search(stripped))

    if _DUB_RE.search(stripped):
        return Intent("dub", voice)
    if _BOARD_RE.search(stripped):
        return Intent("leaderboard")
    if _GENEALOGY_RE.search(stripped):
        return Intent("genealogy")
    if _AFFINITY_RE.search(stripped) and has_target:
        return Intent("affinity")
    if _COLD_RE.search(stripped) and (has_target or voice_cue):
        return Intent("cold", voice, _clean_reason(stripped, _COLD_RE))
    if _PRAISE_RE.search(stripped) and (has_target or voice_cue):
        return Intent("praise", voice, _clean_reason(stripped, _PRAISE_RE))
    if _CALLOUT_RE.search(stripped) and has_target:
        return Intent("callout", voice, _clean_reason(stripped, _CALLOUT_RE))
    return None
