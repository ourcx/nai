"""奶家族盲盒角色、配对相关度和群聊口头禅；概率集中放置，方便调整。"""

from __future__ import annotations

import re
import secrets
from collections.abc import Sequence
from difflib import SequenceMatcher
from typing import TypeVar

# 角色来自奶家族参考图。
FAMILY_CHARACTERS = (
    "奶蛙", "奶蛋", "小奶蛙", "奶鼠", "奶豆", "奶狗", "奶粉", "奶鸡",
    "奶猫", "奶屎", "豆奶", "奶兔", "奶鱼", "奶茶", "奶瓶", "西格玛奶蛙",
    "奶熊", "奶猪", "奶羊", "奶狐", "奶鹿", "奶象", "奶企鹅", "奶龟",
    "奶蛇", "奶章鱼", "奶蟹", "奶鸟", "奶蘑菇", "奶团子", "奶糖", "奶酪",
    "奶圣诞树",
)
REPEAT_PERCENT = 3
REPEAT_COOLDOWN_SECONDS = 120
COLD_PERCENT = 10
REPEAT_PHRASES = (
    "奶龙也这么觉得，鸡腿拿来！",
    "奶蛙听完笑得肚子疼",
    "我是奶龙，我再说一遍！",
    "奶蛙：呱，你小子说到我心坎里了",
)
COLD_REPLIES = (
    "奶龙忙着啃鸡腿，等会儿再说",
    "奶蛙：嗯嗯，呱",
    "知道了知道了，奶龙先躺一会儿",
    "奶蛙看了一眼，又缩回荷叶底下了",
    "已读不回，奶龙先吃口鸡腿",
    "奶蛙：哦",
    "奶龙假装没看见",
    "收到，但奶龙决定先摆一会儿",
)

_PAIR_THEMES: tuple[tuple[str, ...], ...] = (
    ("奶龙", "龙", "鸡腿", "小七", "暴暴龙", "饭碗", "大胃", "肚皮", "天线"),
    ("奶蛙", "奶娃", "蛙", "荷叶", "呱", "扣篮", "通透", "捧腹", "斜眼", "西格玛"),
    ("猫", "狗", "兔", "熊", "猪", "羊", "狐", "鹿", "象", "鼠", "龟", "蛇", "鱼", "鸟", "鸡", "鸭", "鹅", "蟹", "企鹅", "章鱼", "虎", "狮", "狼"),
    ("茶", "糖", "酪", "豆", "蛋", "粉", "饼", "糕", "包", "团", "酸", "甜", "椰", "冰", "热", "鲜", "纯", "炼", "厚", "瓶", "碗"),
    ("嘎", "呱", "汪", "喵", "咕", "叽", "嘻", "嘿", "哈", "嘤", "哼", "吨"),
    ("抽象", "零帧", "起手", "硬控", "红温", "破防", "发癫", "复读", "入典", "逆天", "魔性", "鬼畜", "摆烂", "躺平", "摸鱼", "打工"),
)
_CLEAN_RE = re.compile(r"[\s·•\.\-_—~～!！?？,，。:：;；/\\()（）\[\]【】<>《》'\"]+")
_CandidateT = TypeVar("_CandidateT")


def _clean_name(value: str | None) -> str:
    if not value:
        return ""
    return _CLEAN_RE.sub("", value.strip().casefold())


def _milk_core(value: str | None) -> str:
    cleaned = _clean_name(value)
    return cleaned.replace("奶", "") or cleaned


def _char_jaccard(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    a, b = set(left), set(right)
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _text_affinity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    jaccard = _char_jaccard(left, right)
    seq = SequenceMatcher(None, left, right, autojunk=False).ratio()
    contains = 0.25 if (len(left) >= 2 and left in right) or (len(right) >= 2 and right in left) else 0.0
    return min(1.0, 0.5 * jaccard + 0.5 * seq + contains)


def _theme_affinity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    left_themes = {
        idx for idx, keywords in enumerate(_PAIR_THEMES)
        if any(keyword in left for keyword in keywords)
    }
    right_themes = {
        idx for idx, keywords in enumerate(_PAIR_THEMES)
        if any(keyword in right for keyword in keywords)
    }
    if not left_themes or not right_themes:
        return 0.0
    return len(left_themes & right_themes) / len(left_themes | right_themes)


def milk_pair_relevance(
    user_display_name: str | None,
    user_milk_name: str | None,
    partner_display_name: str | None,
    partner_milk_name: str | None,
) -> float:
    """根据原名与奶名的字面、交叉和主题相关度计算 [0, 1] 配对分。"""
    u_name = _clean_name(user_display_name)
    p_name = _clean_name(partner_display_name)
    u_milk = _clean_name(user_milk_name)
    p_milk = _clean_name(partner_milk_name)
    u_core = _milk_core(user_milk_name)
    p_core = _milk_core(partner_milk_name)

    name_score = _text_affinity(u_name, p_name)
    if u_name and p_name and u_name[0] == p_name[0]:
        # 同姓或同首字加权。
        name_score = min(1.0, name_score + 0.2)

    milk_score = _text_affinity(u_core, p_core)
    theme_score = _theme_affinity(u_milk or u_name, p_milk or p_name)
    if theme_score > 0:
        milk_score = min(1.0, max(milk_score, 0.45 * theme_score + 0.55 * milk_score))
    if (
        len(u_milk) == len(p_milk) == 2
        and u_milk.startswith("奶")
        and p_milk.startswith("奶")
    ):
        milk_score = min(1.0, milk_score + 0.12)

    cross_score = max(
        _text_affinity(u_name, p_core),
        _text_affinity(p_name, u_core),
    )

    if u_milk and p_milk:
        total = 0.45 * milk_score + 0.35 * name_score + 0.20 * cross_score
    else:
        total = 0.60 * name_score + 0.40 * max(cross_score, theme_score * 0.5)
    return max(0.0, min(1.0, total))


def choose_relevant_milk_partner(
    user_display_name: str | None,
    user_milk_name: str | None,
    candidates: Sequence[tuple[_CandidateT, str | None, str | None]],
) -> tuple[_CandidateT, int]:
    """按名字和奶名相关度优先挑选搭子，并返回与相关度挂钩的今日默契度。"""
    if not candidates:
        raise ValueError("candidates must not be empty")
    scored = [
        (
            milk_pair_relevance(user_display_name, user_milk_name, display_name, milk_name),
            item,
        )
        for item, display_name, milk_name in candidates
    ]
    scored.sort(key=lambda entry: entry[0], reverse=True)
    top_score = scored[0][0]
    if top_score <= 0.0:
        chosen_score, chosen = secrets.choice(scored)
    else:
        # 仅在相关度靠前的候选中按平方权重抽样，既优先高相关又保留换搭子多样性。
        pool = scored[: min(len(scored), 5)]
        weights = [max(1, int(round((score * 100) ** 2))) for score, _ in pool]
        pick = secrets.randbelow(sum(weights))
        cumulative = 0
        chosen_score, chosen = pool[0]
        for (score, item), weight in zip(pool, weights, strict=True):
            cumulative += weight
            if pick < cumulative:
                chosen_score, chosen = score, item
                break
    # 默契度与名字/奶名相关度正相关，并保留小幅每日浮动。
    base = 52 + round(chosen_score * 46)
    jitter = secrets.randbelow(11) - 3
    compatibility = max(1, min(100, base + jitter))
    return chosen, compatibility


VOICE_COLD_TEMPLATES = (
    "{target}，奶龙看了一眼，决定先吃口鸡腿再理你。",
    "{target}，嗯嗯，呱，奶蛙已经缩回荷叶底下了。",
    "{target}，知道了知道了，你先自己冷静一会儿吧。",
    "{target}，已读，但奶龙今天电量不足，懒得回。",
    "{target}，哦，就这啊，奶蛙都懒得翻白眼。",
    "{target}，收到，你的消息已被奶龙移入鸡腿回收站。",
)
VOICE_COLD_SOLO = (
    "奶龙忙着啃鸡腿，等会儿再说。",
    "奶蛙：嗯嗯，呱。",
    "知道了知道了，奶龙先躺一会儿。",
    "已读不回，奶龙先吃口鸡腿。",
    "奶蛙看了一眼，又缩回荷叶底下了。",
    "收到，但奶龙决定先摆一会儿。",
)
VOICE_PRAISE_TEMPLATES = (
    "{target}也太强了吧，今天的鸡腿必须分你最大那根！",
    "{target}一出手，连西格玛奶蛙都要给你鼓掌呱！",
    "哇塞，{target}简直是全群含奶量最高的崽，太顶了！",
    "{target}今天闪闪发光，奶龙宣布你就是今日最佳奶家人！",
    "夸爆{target}！脑子灵光长得又好看，荷叶C位必须留给你！",
    "{target}太靠谱了，奶龙愿把珍藏的鸡腿全数奉上！",
)
VOICE_CALLOUT_TEMPLATES = (
    "{target}！{target}！别摸鱼了，赶紧{reason}，奶龙等得鸡腿都凉了！",
    "呼叫{target}！全体奶家人都在等你{reason}，速来报到呱！",
    "{target}快出来！再不{reason}，奶蛙就要顺着网线去敲你门了！",
    "紧急播报：{target}请立刻放下手里的鸡腿，火速去{reason}！",
)
VOICE_CALLOUT_NO_REASON_TEMPLATES = (
    "{target}！{target}！快出来冒泡，奶龙喊你呢！",
    "呼叫{target}！别潜水了，快出来跟奶家人报道呱！",
    "{target}在不在？奶蛙已经在荷叶上等你半天了！",
    "全体起立，请{target}立刻闪亮登场！",
)

_DUB_FALLBACK_LINES: dict[str, tuple[str, ...]] = {
    "nailong": (
        "我是奶龙，这张图必须配一根大鸡腿！",
        "看我这表情，是不是已经把你硬控住了！",
        "别拍了别拍了，奶龙的饭碗都要藏不住了！",
        "哼，今天也是含奶量爆表的一天！",
    ),
    "naiwa": (
        "呱，就这？奶蛙已经看透一切了。",
        "笑得我荷叶都在抖，太抽象了呱！",
        "西格玛奶蛙从不回头看爆炸，呱。",
        "别催了，奶蛙正准备缩回池塘摆烂呢。",
    ),
    "other": (
        "这张图有点东西，奶龙先收藏为敬！",
        "好家伙，连奶蛙看了都要愣三秒呱。",
        "这画面信息量太大，奶龙脑子要烧干了！",
    ),
}
_DUB_PREFIX_RE = re.compile(
    r"^(?:这是一张|图中是|图里是|画面中是|画面中|图中|图里|图片里|图片中|表情包里|这张图是|这张表情包是)[，,：:\s]*"
)
_DUB_MOOD_OPENERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("笑", "大笑", "捧腹", "乐", "开心", "高兴", "得意"), "哈哈哈"),
    (("无语", "翻白眼", "冷漠", "鄙视", "嫌弃", "斜眼", "白眼"), "就这？"),
    (("哭", "委屈", "流泪", "伤心", "难过", "破防"), "呜呜呜"),
    (("怒", "生气", "红温", "暴躁", "炸毛", "凶"), "气死我了！"),
    (("吃", "鸡腿", "干饭", "零食", "饿", "馋"), "香迷糊了，"),
    (("睡", "躺", "困", "摆烂", "摸鱼", "懒"), "先躺会儿，"),
    (("惊", "震惊", "呆", "愣", "懵", "吓"), "好家伙！"),
)


def build_voice_cold_line(target: str | None = None) -> str:
    """生成语音冷暴力/阴阳台词。"""
    cleaned = (target or "").strip()
    if not cleaned:
        return secrets.choice(VOICE_COLD_SOLO)
    return secrets.choice(VOICE_COLD_TEMPLATES).format(target=cleaned)


def build_voice_praise_line(target: str | None = None) -> str:
    """生成语音夸夸台词。"""
    cleaned = (target or "").strip() or "你"
    return secrets.choice(VOICE_PRAISE_TEMPLATES).format(target=cleaned)


def build_voice_callout_line(target: str, reason: str | None = None) -> str:
    """生成语音喊人/催人台词。"""
    cleaned_target = target.strip() or "群友"
    cleaned_reason = (reason or "").strip(" ，,。.!！?？：:")
    if cleaned_reason:
        return secrets.choice(VOICE_CALLOUT_TEMPLATES).format(
            target=cleaned_target,
            reason=cleaned_reason,
        )
    return secrets.choice(VOICE_CALLOUT_NO_REASON_TEMPLATES).format(
        target=cleaned_target,
    )


def build_sticker_dub_line(
    *,
    label: str | None,
    description: str | None,
    voice: str,
) -> str:
    """根据图片分类与表情描述生成简短有梗的配音台词。"""
    raw = (description or "").strip()
    if raw:
        first_clause = re.split(r"[。！？!\?\n；;]+", raw)[0].strip(" ，,：:")
        first_clause = _DUB_PREFIX_RE.sub("", first_clause).strip(" ，,：:")
        if len(first_clause) > 22:
            first_clause = first_clause[:22].rstrip("，,、 ")
        if first_clause:
            opener = ""
            for keywords, candidate in _DUB_MOOD_OPENERS:
                if any(word in raw for word in keywords):
                    opener = candidate
                    break
            tail = "呱！" if voice == "naiwa" else "！"
            if first_clause.endswith(("！", "!", "？", "?", "呱")):
                tail = ""
            return f"{opener}{first_clause}{tail}"
    bucket = label if label in _DUB_FALLBACK_LINES else (
        "naiwa" if voice == "naiwa" else "nailong"
    )
    return secrets.choice(_DUB_FALLBACK_LINES[bucket])


def milk_relationship_tier(
    *,
    total_pairs: int,
    mutual_days: int,
    avg_compatibility: float,
    relevance_score: float,
) -> str:
    """根据历史配对次数、双向奔赴天数和名字相关度评定关系等级。"""
    if mutual_days >= 2 or (total_pairs >= 5 and avg_compatibility >= 80):
        return "天选灵魂奶CP"
    if mutual_days >= 1 or total_pairs >= 3:
        return "双向奔赴奶搭子"
    if total_pairs >= 1:
        return "有缘奶搭子"
    if relevance_score >= 0.45:
        return "命中注定（待配对解锁）"
    return "初见奶缘（还没配到过）"
